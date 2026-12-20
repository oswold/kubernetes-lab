"""Rate-limit service: calls GitHub /rate_limit on demand and returns selected buckets (reset in IST)."""
import os
from datetime import datetime, timedelta, timezone

import requests
from flask import Flask, jsonify

RATE_LIMIT_URL = os.getenv("GITHUB_RATE_LIMIT_URL", "https://api.github.com/rate_limit")
USER_AGENT = os.getenv("USER_AGENT", "github-ip-lab")
TOKEN = os.getenv("GITHUB_TOKEN", "").strip()          # optional, comes from a Secret

IST = timezone(timedelta(hours=5, minutes=30), "IST")  # India has no DST, fixed offset is fine
BUCKETS = {"codesearch": "code_search", "core": "core", "graphql": "graphql"}  # label -> GitHub key

app = Flask(__name__)


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/api/rate-limit")
def rate_limit():
    headers = {"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT}
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
    try:
        r = requests.get(RATE_LIMIT_URL, headers=headers, timeout=15)
        r.raise_for_status()
    except requests.RequestException as e:
        return jsonify({"error": str(e)}), 502

    resources = r.json().get("resources", {})
    now = datetime.now(IST)
    buckets = {}
    for label, key in BUCKETS.items():
        b = resources.get(key)
        if not b:
            buckets[label] = None
            continue
        reset = datetime.fromtimestamp(b["reset"], IST)
        buckets[label] = {
            "limit": b["limit"],
            "remaining": b["remaining"],
            "used": b.get("used", b["limit"] - b["remaining"]),
            "reset_ist": reset.strftime("%d %b %Y, %I:%M:%S %p IST"),
            "reset_in_seconds": max(0, int((reset - now).total_seconds())),
        }
    return jsonify({"authenticated": bool(TOKEN),
                    "fetched_at_ist": now.strftime("%d %b %Y, %I:%M:%S %p IST"),
                    "buckets": buckets})
