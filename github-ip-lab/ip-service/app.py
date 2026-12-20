"""IP service: syncs GitHub's published IP ranges (/meta) into SQLite using ETag."""
import ipaddress
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

import requests
from flask import Flask, jsonify

DB_PATH = os.getenv("DB_PATH", "/data/ips.db")            # lives on the PersistentVolume
META_URL = os.getenv("GITHUB_META_URL", "https://api.github.com/meta")
USER_AGENT = os.getenv("USER_AGENT", "github-ip-lab")
SYNC_ON_START = os.getenv("SYNC_ON_START", "true").lower() == "true"

LOCK = threading.Lock()
app = Flask(__name__)


@contextmanager
def conn():
    """Open the DB, commit on success, roll back on error, always close."""
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def init_db():
    with conn() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS ranges (
                       category TEXT NOT NULL, cidr TEXT NOT NULL, version INTEGER NOT NULL,
                       PRIMARY KEY (category, cidr))""")
        c.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")


def get_meta(c, key):
    row = c.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(c, key, value):
    c.execute("INSERT INTO meta(key,value) VALUES(?,?) "
              "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def extract_ranges(data):
    """Keep only keys whose value is a list of valid CIDRs (skips ssh_keys, domains, etc.)."""
    out = {}
    for category, values in data.items():
        if not isinstance(values, list):
            continue
        items = []
        for v in values:
            try:
                net = ipaddress.ip_network(v, strict=False)
            except (ValueError, TypeError):
                items = []
                break
            items.append((category, str(net), net.version))
        if items:
            out[category] = items
    return out


def sync_from_github():
    with LOCK, conn() as c:
        etag = get_meta(c, "etag")
        headers = {"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT}
        if etag:
            headers["If-None-Match"] = etag          # ask GitHub: only send if changed

        r = requests.get(META_URL, headers=headers, timeout=20)
        set_meta(c, "last_checked", now())

        if r.status_code == 304:                     # ETag matched -> nothing to do
            return {"status": "not_modified", "etag": etag}

        r.raise_for_status()
        ranges = extract_ranges(r.json())
        c.execute("DELETE FROM ranges")
        for items in ranges.values():
            c.executemany("INSERT OR IGNORE INTO ranges VALUES (?,?,?)", items)
        new_etag = r.headers.get("ETag")
        set_meta(c, "etag", new_etag)
        set_meta(c, "last_changed", now())
        return {"status": "updated", "etag": new_etag,
                "total": sum(len(v) for v in ranges.values())}


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.post("/api/sync")
def api_sync():
    try:
        print("sync done by:", USER_AGENT)
        return jsonify(sync_from_github())
    except requests.RequestException as e:
        return jsonify({"status": "error", "detail": str(e)}), 502


@app.get("/api/ips")
def api_ips():
    with conn() as c:
        rows = c.execute("SELECT category, cidr, version FROM ranges ORDER BY category, cidr").fetchall()
        info = {k: get_meta(c, k) for k in ("etag", "last_checked", "last_changed")}
    cats = {}
    for r in rows:
        cat = cats.setdefault(r["category"], {"count": 0, "ipv4": 0, "ipv6": 0, "ranges": []})
        cat["count"] += 1
        cat["ipv4" if r["version"] == 4 else "ipv6"] += 1
        cat["ranges"].append(r["cidr"])
    return jsonify({**info, "total": len(rows), "categories": cats})


def _initial_sync():
    try:
        print("initial sync:", sync_from_github(), flush=True)
    except Exception as e:  # keep the pod alive; the CronJob/UI can retry
        print("initial sync failed:", e, flush=True)


init_db()
if SYNC_ON_START:
    threading.Thread(target=_initial_sync, daemon=True).start()
