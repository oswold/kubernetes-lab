# Kubernetes Notes: Troubleshooting, Storage, and Pod Security

A consolidated reference from our discussion, covering Pending Pods, PersistentVolumeClaims, StorageClasses, access modes, security contexts, seccomp, capabilities, EBS vs EFS, and ephemeral storage.

---

## Table of Contents

1. [Troubleshooting a Pod in Pending State](#1-troubleshooting-a-pod-in-pending-state)
2. [Unbound Immediate PersistentVolumeClaims](#2-unbound-immediate-persistentvolumeclaims)
3. [PVC, PV, and Dynamic Provisioning](#3-pvc-pv-and-dynamic-provisioning)
4. [Access Modes](#4-access-modes)
5. [StorageClasses](#5-storageclasses)
6. [Volume Binding Mode](#6-volume-binding-mode)
7. [securityContext](#7-securitycontext)
8. [seccompProfile](#8-seccompprofile)
9. [Linux Capabilities](#9-linux-capabilities)
10. [RWX Support by Storage Provider](#10-rwx-support-by-storage-provider)
11. [Amazon EBS vs Amazon EFS](#11-amazon-ebs-vs-amazon-efs)
12. [emptyDir Volumes](#12-emptydir-volumes)
13. [Stopping Pods and Deleting Resources](#13-stopping-pods-and-deleting-resources)
14. [Quick Command Reference](#14-quick-command-reference)

---

## 1. Troubleshooting a Pod in Pending State

A Pod in `Pending` has not been scheduled onto a node. It may also be scheduled but waiting for an image or volume, so always inspect the events before assuming the cause.

### Reproduce Pending with an impossible CPU request

Save this as `pending-demo.yaml`:

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: pending-demo
spec:
  containers:
    - name: web
      image: nginx:alpine
      resources:
        requests:
          cpu: "64"
          memory: "128Mi"
```

Apply it:

```bash
kubectl apply -f pending-demo.yaml
kubectl get pod pending-demo
```

Expected output:

```text
NAME           READY   STATUS    RESTARTS   AGE
pending-demo   0/1     Pending   0          10s
```

### Read the scheduler's reason

```bash
kubectl describe pod pending-demo
```

Look at the Events section:

```text
Events:
  Type     Reason            Age   From               Message
  ----     ------            ----  ----               -------
  Warning  FailedScheduling  12s   default-scheduler  0/1 nodes are available:
           1 Insufficient cpu. Preemption: 0/1 nodes are available:
           1 No preemption victims found for incoming pod.
```

`1 Insufficient cpu` means the node cannot fit the Pod's request. The `0/1` means zero out of one node is usable for this Pod.

### Confirm node capacity

```bash
kubectl describe node <your-node-name>
```

Look at these sections:

```text
Capacity:
  cpu:                4
  memory:             8123456Ki
  pods:               110

Allocatable:
  cpu:                4
  memory:             7800000Ki
  pods:               110

Allocated resources:
  Resource           Requests
  --------           --------
  cpu                500m
  memory             200Mi
```

The local node has only a few CPU cores, and some are already requested by system Pods. A 64-CPU request can never fit.

### Fix the Pod

Delete the broken Pod:

```bash
kubectl delete pod pending-demo
```

Reduce the request to something realistic:

```yaml
resources:
  requests:
    cpu: "100m"
    memory: "128Mi"
```

Apply it again:

```bash
kubectl apply -f pending-demo.yaml
kubectl get pod pending-demo -w
```

The Pod should move from `Pending` to `ContainerCreating` and then `Running`:

```text
NAME           READY   STATUS    RESTARTS   AGE
pending-demo   1/1     Running   0          8s
```

Press `Ctrl+C` to stop watching.

### Clean up

```bash
kubectl delete pod pending-demo
```

### Common causes of Pending

| Event message | Likely cause | Fix |
|---|---|---|
| `Insufficient cpu` | Node has no spare CPU | Lower requests or add capacity |
| `Insufficient memory` | Node has no spare memory | Lower requests or free memory |
| `node(s) didn't match Pod's node affinity/selector` | `nodeSelector` or affinity matches no node | Label a node or correct the selector |
| `node(s) had untolerated taint` | Node is tainted and the Pod has no toleration | Add a toleration or use a different node |
| `pod has unbound immediate PersistentVolumeClaims` | PVC is not bound | Check the StorageClass and PVC events |
| `no nodes available to schedule pods` | No Ready nodes | Start or fix the node |

### Demonstrating a node selector failure

Add this to the Pod spec:

```yaml
nodeSelector:
  disktype: ssd
```

If no node has the label `disktype=ssd`, the event will say the node did not match the selector. Confirm labels with:

```bash
kubectl get nodes --show-labels
```

### Repeatable triage sequence

```bash
kubectl get pod <pod-name> -o wide
kubectl describe pod <pod-name>
kubectl get events --sort-by=.lastTimestamp
kubectl describe node <node-name>
kubectl get pvc -A
```

The `describe pod` events usually answer the question directly. If the event mentions resources, inspect the node. If it mentions selectors or taints, inspect node labels and taints. If it mentions volumes, inspect PVCs and the StorageClass.

---

## 2. Unbound Immediate PersistentVolumeClaims

The error:

```text
Warning  FailedScheduling  0/1 nodes are available:
1 pod has unbound immediate PersistentVolumeClaims.
```

This means the Pod references a PVC that has not been bound to a PersistentVolume. With a StorageClass using `volumeBindingMode: Immediate`, Kubernetes tries to bind the claim as soon as the PVC is created. Until that succeeds, the scheduler refuses to place the Pod.

The problem is in the storage layer, not the Pod itself.

### Diagnose in order

```bash
kubectl get pod <pod-name> -n <namespace>
kubectl describe pod <pod-name> -n <namespace>
kubectl get pvc -n <namespace>
kubectl describe pvc <pvc-name> -n <namespace>
kubectl get storageclass
kubectl get pv
```

If the StorageClass uses a CSI provisioner, confirm its controller Pods are running:

```bash
kubectl get pods -n kube-system
```

### Common causes and fixes

| Cause | What you see | Fix |
|---|---|---|
| StorageClass does not exist | `storageclass.storage.k8s.io "fast-storage" not found` | Correct the PVC's `storageClassName` or create the class |
| No default StorageClass | PVC has an empty `STORAGECLASS`, no class marked `(default)` | Install or mark a default class |
| No matching PV | `no persistent volumes available for this claim` | Create a PV with matching capacity, access mode, and class |
| PV too small | Capacity mismatch | Make the PV at least as large as the PVC request |
| Access mode mismatch | `ReadWriteOnce` requested but PV only supports `ReadOnlyMany` | Align the PVC and PV access modes |
| Provisioner not running | PVC stays Pending with no useful event | Fix or restart the CSI/provisioner Pods |
| `WaitForFirstConsumer` mode | PVC Pending until a Pod is scheduled | This is normal; check Pod scheduling instead |

A PVC and PV must agree on storage class, access mode, and capacity. The PV capacity must be equal to or larger than the claim's request.

### Minimal static PV for a local cluster

This uses `hostPath`, which is suitable for local learning but not production:

```yaml
apiVersion: v1
kind: PersistentVolume
metadata:
  name: demo-pv
spec:
  capacity:
    storage: 1Gi
  accessModes:
    - ReadWriteOnce
  persistentVolumeReclaimPolicy: Retain
  storageClassName: manual
  hostPath:
    path: /tmp/demo-data
    type: DirectoryOrCreate
---
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: demo-pvc
spec:
  accessModes:
    - ReadWriteOnce
  storageClassName: manual
  resources:
    requests:
      storage: 1Gi
```

Apply and check binding:

```bash
kubectl apply -f storage.yaml
kubectl get pv,pvc
```

On Minikube, the easier route is usually to use the built-in `standard` StorageClass and let dynamic provisioning create the volume.

---

## 3. PVC, PV, and Dynamic Provisioning

A PVC is a request for storage. A PV is the actual storage. When a PVC names a StorageClass, the class's provisioner can create the PV automatically. This is dynamic provisioning.

A Deployment references the PVC:

```yaml
volumes:
  - name: data
    persistentVolumeClaim:
      claimName: my-pvc
```

The chain is:

```text
Deployment -> PVC -> StorageClass -> dynamically created PV
```

You do not need to create the PV yourself. After the PVC binds, the generated PV is visible:

```bash
kubectl get pvc
kubectl get pv
```

The PVC's `VOLUME` column shows something like `pvc-3f7a1c2e-...`, and the same name appears in `kubectl get pv`. The PV is real; it was created on your behalf.

If the PVC stays `Pending`, check whether a StorageClass exists, whether one is marked default, and whether the provisioner is running:

```bash
kubectl get storageclass
kubectl describe pvc my-pvc
```

A default class is marked with `(default)`:

```text
NAME                 PROVISIONER                RECLAIMPOLICY   VOLUMEBINDINGMODE
standard (default)   k8s.io/minikube-hostpath   Delete          Immediate
```

---

## 4. Access Modes

Access modes describe how many nodes can mount a volume and whether they can write to it.

| Mode | Short name | Meaning |
|---|---|---|
| `ReadWriteOnce` | RWO | Read-write by a single node |
| `ReadOnlyMany` | ROX | Read-only by many nodes |
| `ReadWriteMany` | RWX | Read-write by many nodes |
| `ReadWriteOncePod` | RWOP | Read-write by a single Pod |

RWO is per node, not per Pod. Multiple Pods on the same node can use the same RWO volume, but Pods on different nodes cannot.

RWX is not supported by every storage provider. Local-path provisioners, `hostPath`, and many block-storage drivers support only RWO. If you request RWX on a provisioner that cannot provide it, the PVC remains Pending.

Example PVC:

```yaml
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: my-pvc
spec:
  accessModes:
    - ReadWriteOnce
  resources:
    requests:
      storage: 1Gi
```

Because no `storageClassName` is specified, Kubernetes uses the default StorageClass.

---

## 5. StorageClasses

A StorageClass is a template for creating storage. It tells Kubernetes which provisioner to use and what kind of volume to create.

Important fields:

| Field | Purpose |
|---|---|
| `provisioner` | The driver that creates the volume, such as `ebs.csi.aws.com` or `k8s.io/minikube-hostpath` |
| `parameters` | Driver-specific settings such as disk type, IOPS, or filesystem |
| `reclaimPolicy` | What happens to the PV when the PVC is deleted: `Delete` or `Retain` |
| `volumeBindingMode` | When the volume is created and bound: `Immediate` or `WaitForFirstConsumer` |
| `allowVolumeExpansion` | Whether the PVC size can be increased later |

Example:

```yaml
apiVersion: storage.k8s.io/v1
kind: StorageClass
metadata:
  name: fast-storage
provisioner: ebs.csi.aws.com
parameters:
  type: gp3
reclaimPolicy: Delete
volumeBindingMode: WaitForFirstConsumer
allowVolumeExpansion: true
```

Managed clusters normally provide default classes. Minikube, kind, k3s, and Docker Desktop usually install a default local-path class automatically.

---

## 6. Volume Binding Mode

This field controls when the PVC is bound and the PV is created.

### Immediate

The default. Kubernetes provisions and binds the volume as soon as the PVC is created, without waiting for a Pod. This is simple, but it can cause scheduling problems in multi-zone clouds because the volume may be created in a zone where the Pod cannot run.

### WaitForFirstConsumer

Kubernetes waits until a Pod using the PVC is scheduled, then provisions the volume close to that Pod. This is common for local disks and zonal cloud disks.

With `WaitForFirstConsumer`, a PVC showing `Pending` before any Pod exists is expected. The event usually says:

```text
Waiting for first consumer to be created before binding
```

Create the Pod, and the PVC should bind.

---

## 7. securityContext

`securityContext` controls the Linux identity and privileges of a Pod or container. It is separate from storage, but it matters when an application writes to a PVC.

Common fields:

| Field | Effect |
|---|---|
| `runAsUser` | UID the process runs as |
| `runAsGroup` | Primary GID of the process |
| `runAsNonRoot` | Refuses to start if the image would run as root |
| `fsGroup` | Group ownership applied to mounted volumes |
| `fsGroupChangePolicy` | When volume permissions are adjusted |
| `readOnlyRootFilesystem` | Makes the container filesystem read-only |
| `allowPrivilegeEscalation` | Prevents gaining extra privileges |
| `capabilities` | Adds or drops Linux capabilities |
| `seccompProfile` | Applies a system-call security profile |

Example Deployment combining a PVC and a security context:

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: demo-app
spec:
  replicas: 1
  selector:
    matchLabels:
      app: demo-app
  template:
    metadata:
      labels:
        app: demo-app
    spec:
      securityContext:
        runAsUser: 1000
        runAsGroup: 1000
        fsGroup: 1000
        seccompProfile:
          type: RuntimeDefault
      containers:
        - name: app
          image: nginx:alpine
          securityContext:
            allowPrivilegeEscalation: false
            readOnlyRootFilesystem: true
            capabilities:
              drop:
                - ALL
          volumeMounts:
            - name: data
              mountPath: /data
      volumes:
        - name: data
          persistentVolumeClaim:
            claimName: my-pvc
```

The Pod-level `securityContext` applies defaults to all containers. The container-level one applies to that specific container and can override some settings.

`fsGroup` is the field most relevant to PVCs. Many volume plugins change the group ownership of the mounted directory to the `fsGroup` value and make it group-writable. If the container runs as UID 1000 and gets `Permission denied` when writing to `/data`, setting `fsGroup: 1000` often fixes it.

Be careful with `readOnlyRootFilesystem: true`. Applications that write to `/var/cache`, `/tmp`, or their own installation directory will fail unless you mount writable `emptyDir` volumes for those paths.

---

## 8. seccompProfile

Seccomp is a Linux kernel feature that limits which system calls a process can make. System calls are how a program asks the kernel to open files, create sockets, change users, or allocate memory. If a process tries a blocked call, the kernel rejects or kills it.

`seccompProfile` tells Kubernetes which filter to apply:

| Value | Meaning |
|---|---|
| `RuntimeDefault` | Use the container runtime's built-in, reasonably restrictive profile |
| `Unconfined` | No seccomp filtering; the container can make any system call |
| `Localhost` | Use a custom profile file installed on the node |

`RuntimeDefault` is the practical choice for most workloads. It blocks dangerous and rarely used system calls while allowing normal application behaviour.

```yaml
securityContext:
  seccompProfile:
    type: RuntimeDefault
```

Set it at Pod level to cover every container, or at container level for a specific container. The container-level setting takes precedence.

`Unconfined` is occasionally needed for legacy applications, privileged tools, or unusual runtime behaviour. It weakens isolation.

A custom `Localhost` profile:

```yaml
securityContext:
  seccompProfile:
    type: Localhost
    localhostProfile: profiles/my-app.json
```

The profile file must already exist on the node under the kubelet's seccomp profile directory. That makes `Localhost` harder to use in managed clusters.

---

## 9. Linux Capabilities

Linux splits root's power into individual capabilities. Instead of giving a process full root, you can grant only the specific powers it needs.

| Capability | Allows |
|---|---|
| `NET_BIND_SERVICE` | Bind to ports below 1024, such as port 80 |
| `NET_RAW` | Use raw sockets, needed by `ping` and some network tools |
| `CHOWN` | Change file ownership |
| `SETUID` / `SETGID` | Change user or group IDs |
| `SYS_ADMIN` | A very broad set of administrative operations |
| `SYS_PTRACE` | Trace other processes, useful for debugging but risky |

A common hardened pattern:

```yaml
securityContext:
  allowPrivilegeEscalation: false
  capabilities:
    drop:
      - ALL
    add:
      - NET_BIND_SERVICE
```

This matches the Kubernetes restricted Pod Security Standard: drop all capabilities, with `NET_BIND_SERVICE` as the only commonly permitted addition.

Dropping `ALL` can break some applications:

- A web server binding to port 80 needs `NET_BIND_SERVICE`.
- A container that runs `ping` needs `NET_RAW`.
- A process that changes file ownership needs `CHOWN`.

Add back only the specific capability that fails.

---

## 10. RWX Support by Storage Provider

RWX is normally a feature of file storage, not block storage. Block devices such as virtual disks are attached to one node at a time, so they usually support only RWO.

### Storage types without general RWX support

| Storage | Usual access mode |
|---|---|
| AWS EBS | RWO |
| Azure Disk | RWO |
| Google Persistent Disk | RWO |
| DigitalOcean Block Storage | RWO |
| Linode Block Storage | RWO |
| Hetzner Cloud Volumes | RWO |
| Oracle Block Volume | RWO |
| VMware vSphere block volumes | RWO |
| Ceph RBD | RWO |
| iSCSI, Fibre Channel, and local NVMe volumes | RWO |
| `local-path` and `hostPath` provisioners | RWO |

### Storage types that typically support RWX

| Storage | Why it supports RWX |
|---|---|
| AWS EFS | NFS file system shared across nodes |
| Azure Files | SMB/NFS file share |
| Google Filestore | NFS file system |
| NFS servers | Network file system |
| CephFS | Shared POSIX file system |
| GlusterFS | Distributed file system |
| SMB/CIFS shares | Network file sharing |

These are general patterns, not universal rules. A CSI driver may add shared access through a network layer. For example, some block-based systems offer RWX by exposing an NFS gateway on top of the block device. Always check the specific CSI driver's documentation.

If you request RWX from a provisioner that only supports RWO, the PVC stays `Pending`. The access mode is a request, not a command that forces the driver to support it.

---

## 11. Amazon EBS vs Amazon EFS

The short version: EBS is a virtual disk attached to one instance, while EFS is a shared network file system accessible from many instances.

| Feature | Amazon EBS | Amazon EFS |
|---|---|---|
| Storage type | Block storage | File storage, NFS |
| Attached to | Normally one EC2 instance | Many instances concurrently |
| Availability Zone | Tied to one AZ | Multi-AZ within a region |
| Kubernetes access mode | RWO | RWX |
| Latency | Very low | Higher than local block storage |
| Scaling | Provisioned size, can expand | Elastic, grows and shrinks automatically |
| Best for | Databases, boot volumes, single-writer apps | Shared content, web serving, home directories, ML datasets |
| Kubernetes CSI driver | `ebs.csi.aws.com` | `efs.csi.aws.com` |

EBS behaves like a disk you plug into a computer. You format it with a file system, and the operating system sees it as a block device. It is fast and predictable, which makes it suitable for databases and applications that need low-latency disk access.

EFS behaves like a shared network drive. Multiple Pods on multiple nodes can mount it at the same time and read or write the same files. That makes it the natural choice for RWX claims, content management systems, shared uploads, and machine-learning datasets.

The trade-offs:

- Choose EBS for performance and single-writer workloads such as PostgreSQL, MySQL, or a stateful application that needs a dedicated disk.
- Choose EFS when several Pods must see the same files, or when Pods may move between nodes and need storage that follows them across Availability Zones.

EBS also cannot be mounted across Availability Zones. A Pod scheduled in a different AZ from its EBS volume will fail to attach it. EFS avoids that problem because it is a regional file system.

---

## 12. emptyDir Volumes

An `emptyDir` is a temporary writable directory that Kubernetes creates when a Pod is assigned to a node. It is initially empty, exists for the lifetime of the Pod, and is deleted permanently when the Pod is removed.

It solves a specific problem: when you set `readOnlyRootFilesystem: true`, the container cannot write anywhere in its normal filesystem. Many applications still need to write somewhere, such as:

- Nginx writing cache files to `/var/cache/nginx`
- An app writing temporary uploads to `/tmp`
- A process creating a Unix socket in `/var/run`
- A job writing intermediate results to a scratch directory

Mounting an `emptyDir` at that path gives the application a writable location without making the entire root filesystem writable.

```yaml
spec:
  containers:
    - name: app
      image: nginx:alpine
      securityContext:
        readOnlyRootFilesystem: true
      volumeMounts:
        - name: tmp
          mountPath: /tmp
        - name: cache
          mountPath: /var/cache/nginx
  volumes:
    - name: tmp
      emptyDir:
        sizeLimit: 64Mi
    - name: cache
      emptyDir: {}
```

Here the root filesystem stays read-only, but `/tmp` and `/var/cache/nginx` are backed by separate writable volumes.

Lifecycle:

- The directory is created when the Pod starts on a node.
- Its contents survive a container restart within the same Pod.
- Its contents are lost when the Pod is deleted, evicted, or rescheduled to another node.
- It is not shared between different Pods.

That makes `emptyDir` suitable for scratch data and caches, but not for databases or anything you need to keep.

By default, `emptyDir` uses the node's disk. To make it faster but volatile, use memory:

```yaml
volumes:
  - name: tmp
    emptyDir:
      medium: Memory
      sizeLimit: 64Mi
```

With `medium: Memory`, Kubernetes mounts a RAM-backed `tmpfs` filesystem. It is very fast, but it consumes node memory and disappears on Pod restart or deletion.

`sizeLimit` caps how much space the volume can use. Without it, an application that writes too much to `/tmp` can fill the node's disk and affect other Pods.

A practical rule: mount `emptyDir` only for paths the application genuinely needs to write, keep the root filesystem read-only, and set a `sizeLimit` so a runaway process cannot fill the node.

---

## 13. Stopping Pods and Deleting Resources

The right command depends on what owns the Pod.

### Stop a single Pod

```bash
kubectl delete pod <pod-name> -n <namespace>
```

Kubernetes sends SIGTERM and waits for the default grace period, usually 30 seconds, before force-killing the container.

If a Pod is stuck terminating:

```bash
kubectl delete pod <pod-name> --grace-period=0 --force
```

Use force deletion carefully. It can leave containers running on the node and is risky for StatefulSets and databases.

### Stop a Deployment temporarily

```bash
kubectl scale deployment <deployment-name> --replicas=0 -n <namespace>
```

This removes all Pods but keeps the Deployment, its configuration, and its history.

Start it again:

```bash
kubectl scale deployment <deployment-name> --replicas=3 -n <namespace>
```

### Delete a Deployment and its Pods

```bash
kubectl delete deployment <deployment-name> -n <namespace>
```

This deletes the Deployment, ReplicaSet, and Pods together.

### Stop a StatefulSet

```bash
kubectl scale statefulset <statefulset-name> --replicas=0 -n <namespace>
```

The Pods stop, but the PVCs usually remain. That preserves data for the next start.

### Suspend a CronJob

```bash
kubectl patch cronjob <cronjob-name> -n <namespace> \
  -p '{"spec":{"suspend":true}}'
```

No new Jobs are created while suspended, but a Job already running continues to completion.

Resume:

```bash
kubectl patch cronjob <cronjob-name> -n <namespace> \
  -p '{"spec":{"suspend":false}}'
```

### Delete everything from a manifest

```bash
kubectl delete -f app.yaml
```

### Delete a namespace

```bash
kubectl delete namespace <namespace>
```

This deletes every namespaced resource inside it. It is fast and dangerous. Use it only for disposable environments.

### Delete common workload resources in a namespace

```bash
kubectl delete all --all -n <namespace>
```

`all` covers Pods, Services, Deployments, ReplicaSets, StatefulSets, DaemonSets, Jobs, and CronJobs. It does not delete PVCs, Secrets, ConfigMaps, or Ingress resources.

### Delete a PVC

```bash
kubectl delete pvc <pvc-name> -n <namespace>
```

Delete the Pod using the claim first. Depending on the reclaim policy, deleting the PVC may also delete the underlying volume and its data. Check:

```bash
kubectl get pv <pv-name>
```

`Retain` keeps the volume; `Delete` removes it.

### Stop workloads on a node

For maintenance:

```bash
kubectl cordon <node-name>
kubectl drain <node-name> --ignore-daemonsets --delete-emptydir-data
```

`cordon` marks the node unschedulable. `drain` evicts normal Pods while leaving DaemonSet Pods in place when `--ignore-daemonsets` is used.

When maintenance is finished:

```bash
kubectl uncordon <node-name>
```

### Safety checks before deleting

Dry run:

```bash
kubectl delete -f app.yaml --dry-run=client
```

Check what owns a Pod:

```bash
kubectl get pod <pod-name> -o yaml | grep -A5 ownerReferences
```

If a Deployment or ReplicaSet owns the Pod, deleting the Pod alone only causes it to be recreated. Scale the owner to zero or delete the owner instead.

---

## 14. Quick Command Reference

### Pod troubleshooting

```bash
kubectl get pod <pod-name> -o wide
kubectl describe pod <pod-name>
kubectl get events --sort-by=.lastTimestamp
kubectl logs <pod-name>
kubectl describe node <node-name>
```

### Storage troubleshooting

```bash
kubectl get pvc
kubectl describe pvc <pvc-name>
kubectl get pv
kubectl get storageclass
kubectl get pods -n kube-system
```

### Scaling and stopping

```bash
kubectl scale deployment <name> --replicas=0
kubectl scale statefulset <name> --replicas=0
kubectl patch cronjob <name> -p '{"spec":{"suspend":true}}'
kubectl delete pod <name>
kubectl delete deployment <name>
kubectl delete -f app.yaml
```

### Node maintenance

```bash
kubectl cordon <node-name>
kubectl drain <node-name> --ignore-daemonsets --delete-emptydir-data
kubectl uncordon <node-name>
```

### Security checks

```bash
kubectl get pod <pod-name> -o yaml
kubectl auth can-i --list
```

---

## Key Takeaways

- A Pending Pod is usually a scheduling problem. `kubectl describe pod` events name the exact reason.
- A PVC is a request; a PV is the storage. Dynamic provisioning creates the PV automatically through a StorageClass.
- `Immediate` binding provisions storage as soon as the PVC exists. `WaitForFirstConsumer` waits for the Pod.
- RWO is per node, not per Pod. RWX requires file storage such as EFS, Azure Files, NFS, or CephFS.
- EBS is fast block storage for one node. EFS is shared file storage across nodes and Availability Zones.
- `securityContext` controls the container's Linux identity and privileges. `fsGroup` often fixes PVC permission problems.
- `seccompProfile: RuntimeDefault` restricts dangerous system calls.
- Drop all Linux capabilities and add back only the specific one an application needs.
- `emptyDir` provides writable scratch space for a Pod, but its data disappears when the Pod is deleted.
