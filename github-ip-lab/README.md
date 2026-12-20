# GitHub IP Ranges & Rate Limit: Kubernetes Hands-on Lab

```
Browser ──► Ingress (nginx)
              ├─ /              ► frontend           (nginx, static page)
              ├─ /api/rate-limit► ratelimit-service  (Python, stateless, 2 replicas) ─► api.github.com/rate_limit
              └─ /api/*         ► ip-service         (Python + SQLite on PVC)       ─► api.github.com/meta (ETag)
                                        ▲
                         CronJob (every 30 min) POST /api/sync
```

| Component | Role |
|---|---|
| `ip-service` | Calls `/meta` with `If-None-Match: <etag>`. On `304` it does nothing; on `200` it replaces the stored ranges and the new ETag. Data and ETag live in SQLite at `/data/ips.db` (PVC). |
| `ratelimit-service` | On demand, calls `/rate_limit` and returns `code_search`, `core`, `graphql` (limit, remaining, reset in IST). |
| `frontend` | Shows IP counts per category (IPv4/IPv6) and the quota table. "Refresh quota" triggers the call. |

## Run it (kind or minikube)

```bash
# 1. Build images
docker build -t github-ip-lab/ip-service:v1        ip-service/
docker build -t github-ip-lab/ratelimit-service:v1 ratelimit-service/
docker build -t github-ip-lab/frontend:v1          frontend/

# 2. Make images available to the cluster
kind load docker-image github-ip-lab/ip-service:v1 github-ip-lab/ratelimit-service:v1 github-ip-lab/frontend:v1
#   minikube: minikube image load <each image>

# 3. Ingress controller (once)
#   minikube: minikube addons enable ingress
#   kind:     kubectl apply -f https://kind.sigs.k8s.io/examples/ingress/deploy-ingress-nginx.yaml
#             (cluster must be created with ingress port mappings, see kind docs)

# 4. Deploy everything
kubectl apply -f k8s/
kubectl -n github-lab get all,pvc,ingress
kubectl get pods -A --field-selector metadata.namespace!=kube-system

# 5. Open the UI
#   minikube: minikube service -n ingress-nginx ingress-nginx-controller --url   (or minikube tunnel, then http://localhost)
#   no ingress? kubectl -n github-lab port-forward svc/frontend 8080:80  (API calls need the Ingress, so use ingress for full UI)
```

Optional token: `kubectl -n github-lab create secret generic github-token --from-literal=GITHUB_TOKEN=ghp_xxx --dry-run=client -o yaml | kubectl apply -f -`
then `kubectl -n github-lab rollout restart deploy/ratelimit-service`.

## Kubernetes concepts, mapped to files

| File | Kind | What you learn |
|---|---|---|
| 00 | Namespace | Isolating a project |
| 01 | ConfigMap | Non-secret config as env vars (`envFrom`) |
| 02 | Secret | Sensitive values via `secretKeyRef` (base64, not encryption) |
| 03 | PVC | Storage that outlives pods |
| 04 | Deployment + Service | Volume mount, probes, resources, `Recreate` strategy, `fsGroup` |
| 05 | Deployment + Service | Stateless app, replicas, optional Secret |
| 06 | Deployment + Service | Serving static content |
| 07 | Ingress | Path-based routing (longest path wins) |
| 08 | CronJob | Scheduled in-cluster jobs |

## Try these

1. **Persistence:** `kubectl -n github-lab delete pod -l app=ip-service`, then reload the UI. The data and ETag are still there.
2. **ETag:** click *Sync now* twice. Second result is `not_modified`. Check `kubectl -n github-lab logs deploy/ip-service`.
3. **Scaling:** `kubectl -n github-lab scale deploy/ratelimit-service --replicas=3`.
4. **Config change:** edit the ConfigMap, then `kubectl rollout restart deploy/ip-service` (env vars are read at pod start).
5. **CronJob:** `kubectl -n github-lab create job --from=cronjob/ip-sync manual-sync`.
6. **Break it:** set a bad image tag and watch `ImagePullBackOff`, then fix it. Remove the PVC and see `Pending`.

---

# Theory 1: Allowing GitHub workflows through AWS WAF on API Gateway

**Which list?** GitHub-hosted runners (what `runs-on: ubuntu-latest` uses) call out from the **`actions`** ranges in `/meta`. The `hooks` list is for *webhook deliveries* from GitHub, not workflow calls. Allow `actions` for workflows; add `hooks` only if GitHub webhooks hit the same API. (`web`, `api`, `git`, etc. are GitHub's own services and rarely relevant.)

**How the lab helps:** the UI tells you how many IPv4 and IPv6 CIDRs exist per category, which is exactly what you need to size WAF.

**WAF design**
- WAF **IP sets** hold CIDRs. IPv4 and IPv6 need **separate IP sets**.
- An IP set has a quota (default is around 10,000 entries; check current AWS quotas). `actions` has thousands of ranges, so check the count in the UI and split into several IP sets if needed.
- In the Web ACL, add a rule with an **OR statement** over the IP set references (v4 set, v6 set, extra sets) → action **Allow**. Set the Web ACL **default action to Block**, so only listed IPs pass. A rule referencing an IP set costs about 1 WCU regardless of its size.
- Scope: WAF attaches to **API Gateway REST API stages** (regional). It does **not** attach directly to HTTP APIs (v2); for those, put CloudFront or an ALB in front, or use a REST API.
- API Gateway **resource policies** can also filter by IP, but they have a small size limit (about 8 KB), so they cannot hold thousands of CIDRs. WAF is the right tool here.

**Operational points**
- GitHub's ranges **change over time**, so the list must be refreshed. That is why the backend uses ETag (cheap "has it changed?" check) and a CronJob. A real setup would add a job that diffs the DB and updates the WAF IP sets (for example via Lambda, Terraform or the AWS API).
- These runners are **shared by all GitHub customers**. An IP allow-list only proves "this came from *some* GitHub runner", not that it is *your* workflow. Keep real authentication as well (IAM/SigV4, JWT, or GitHub OIDC tokens, and API keys).
- Self-hosted runners are not covered (use your own egress IPs). GitHub *larger runners* can have static IPs you configure.

---

# Theory 2: GitHub API rate limits

- **Primary limits** are counted per hour and tied to *who* calls. Typical values (check the current docs, they change):
  unauthenticated about **60/hour per IP**, authenticated user about **5,000/hour**, GitHub App installations higher, and the workflow `GITHUB_TOKEN` about 1,000/hour per repo.
- **Separate buckets (resources):** `core` (most REST calls), `graphql` (GraphQL points, not request count), `search`, and **`code_search`** (much stricter, per minute). Each has its own `limit`, `remaining`, `used`, and `reset` (epoch seconds, shown here in IST).
- **Response headers** on normal calls: `x-ratelimit-limit`, `x-ratelimit-remaining`, `x-ratelimit-reset`, `x-ratelimit-resource`.
- **`GET /rate_limit` does not consume quota**, which is why the refresh button is safe to click.
- **Secondary limits** (abuse protection): too many concurrent or rapid requests can return 403/429 with `retry-after`, even if primary quota remains.
- **Conditional requests:** sending `If-None-Match` and getting a `304` does not count against the primary limit for authenticated requests. This is why `ip-service` uses ETag.
- **Shared IPs matter for unauthenticated calls.** When this lab was tested from a shared cloud IP, the `core` bucket already showed `remaining: 0`, so `/meta` returned 403 even though nobody was misusing it. Add a token (Secret) to get your own quota.
- This lab deliberately does **not** retry or back off; the UI simply shows the error and the quota table explains why.
