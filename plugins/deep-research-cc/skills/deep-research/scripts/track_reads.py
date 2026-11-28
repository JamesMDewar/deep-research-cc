"""Pilot: budgeted reads of a fixed manifest of public HTTP(S) documents."""

import argparse
import hashlib
import http.client
import ipaddress
import json
import os
import re
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit


MAX_BYTES = 65536
PHASES = ("initial", "followup")


def check_url(url):
    if not isinstance(url, str) or len(url) > 2048 or not url.isascii() or any(
        ord(c) <= 32 or ord(c) == 127 or c in '\\<>"' for c in url
    ):
        raise ValueError("supply an ASCII HTTP(S) URL with percent-encoded spaces")
    p = urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname or p.username is not None or "#" in url:
        raise ValueError("use an absolute HTTP(S) URL without credentials or a fragment")
    if "%" in p.hostname or p.port == 0:
        raise ValueError("invalid host or port")
    return p


def load_manifest(path):
    if path.stat().st_size > 256 * 1024:
        raise ValueError("manifest exceeds 256 KiB")
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(doc, dict) or set(doc) != {"tracks"} or not isinstance(doc["tracks"], list):
        raise ValueError("expected a manifest with a tracks array")
    if not 1 <= len(doc["tracks"]) <= 5:
        raise ValueError("a manifest needs 1 to 5 tracks")
    ids = set()
    for t in doc["tracks"]:
        if not isinstance(t, dict) or not {"id", "limit", "initial"} <= t.keys() <= {"id", "limit", *PHASES}:
            raise ValueError("each track requires id, limit and initial, with optional followup")
        if not isinstance(t["id"], str) or not re.fullmatch(r"[A-Za-z][\w-]{0,63}", t["id"], re.ASCII) or t["id"] in ids:
            raise ValueError("track IDs must be unique ASCII identifiers")
        ids.add(t["id"])
        if type(t["limit"]) is not int or not 8 <= t["limit"] <= 12:
            raise ValueError("each limit must be an integer between 8 and 12")
        t.setdefault("followup", [])
        for phase in PHASES:
            urls = set()
            if not isinstance(t[phase], list) or len(t[phase]) > 12 or (phase == "initial" and not t[phase]):
                raise ValueError(f"{phase}: expected up to 12 URLs and at least one initial URL")
            for url in t[phase]:
                p = check_url(url)
                key = (p.scheme, p.hostname, p.port or (443 if p.scheme == "https" else 80), p.path or "/", p.query)
                if key in urls:
                    raise ValueError("each URL must appear only once within a track and phase")
                urls.add(key)
    return doc


def resolve_public(host, port):
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not addresses:
        raise ValueError("no address for host")
    for _, _, _, _, addr in addresses:
        ip = ipaddress.ip_address(addr[0])
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local:
            raise ValueError("host does not resolve exclusively to public unicast addresses")
    return addresses[0]


def fetch_document(url, deadline):
    """One GET, one checked address, no redirects, cookies, credentials or proxies."""
    p = check_url(url)
    port = p.port or (443 if p.scheme == "https" else 80)
    family, socktype, proto, _, address = resolve_public(p.hostname, port)
    with socket.socket(family, socktype, proto) as raw:
        left = deadline - time.time()
        if left <= 0:
            raise TimeoutError("read deadline elapsed")
        raw.settimeout(left)
        raw.connect(address)
        cls = http.client.HTTPSConnection if p.scheme == "https" else http.client.HTTPConnection
        with closing(cls(p.hostname, port)) as conn:
            conn.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=p.hostname) if p.scheme == "https" else raw
            if time.time() >= deadline:
                raise TimeoutError("read deadline elapsed before dispatch")
            target = (p.path or "/") + ("?" + p.query if p.query else "")
            conn.request("GET", target, headers={"Accept-Encoding": "identity", "User-Agent": "deep-research-cc-pilot/1"})
            with conn.getresponse() as response:
                if not 200 <= response.status < 300:
                    return {"status": "failed", "detail": f"HTTP {response.status} (redirects disabled)" if 300 <= response.status < 400
                            else f"HTTP {response.status}", "http": response.status}
                declared_length = response.length
                data = response.read(MAX_BYTES + 1)
                result = {"status": "ok", "http": response.status, "media": response.headers.get_content_type()[:255],
                          "body_hex": data[:MAX_BYTES].hex(), "truncated": len(data) > MAX_BYTES}
                if declared_length is not None and len(data) < min(declared_length, MAX_BYTES + 1):
                    result.update(status="failed", detail="response ended before declared length", truncated=True)
                return result


def read_child():
    request = json.load(sys.stdin)
    # Bound an orphaned transport even if its controlling process dies mid-read.
    watchdog = threading.Timer(max(0, request["deadline"] - time.time()), os._exit, args=(124,))
    watchdog.daemon = True
    watchdog.start()
    try:
        result = fetch_document(request["url"], request["deadline"])
    except TimeoutError as error:
        result = {"status": "timeout", "detail": str(error)[:300]}
    except (OSError, ValueError, http.client.HTTPException) as error:
        result = {"status": "failed", "detail": str(error)[:300]}
    finally:
        watchdog.cancel()
    print(json.dumps(result))


def bounded_read(url, deadline):
    """Isolate the transport so DNS and slowly streaming responses have a wall-time bound."""
    timeout = deadline - time.time()
    if timeout <= 0:
        return {"status": "timeout", "detail": "reservation deadline elapsed before dispatch"}
    cmd = [sys.executable, "-I", "-B", "-c",
           "import runpy, sys; runpy.run_path(sys.argv[1])['read_child']()", str(Path(__file__).resolve())]
    try:
        proc = subprocess.run(cmd, input=json.dumps({"url": url, "deadline": deadline}),
                              capture_output=True, text=True, encoding="utf-8", timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "detail": "wall-time deadline elapsed"}
    if proc.returncode == 124:
        return {"status": "timeout", "detail": "transport deadline elapsed"}
    if proc.returncode:
        return {"status": "failed", "detail": f"transport process exited {proc.returncode}"}
    return json.loads(proc.stdout)


def open_state(path, manifest):
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    digest = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS config (id INTEGER PRIMARY KEY CHECK(id=1), digest TEXT, phase TEXT)")
            db.execute("INSERT OR IGNORE INTO config VALUES (1, ?, 'initial')", (digest,))
            if db.execute("SELECT digest FROM config").fetchone()[0] != digest:
                raise ValueError("state belongs to a different manifest")
            db.execute("""CREATE TABLE IF NOT EXISTS reads (
                track TEXT, phase TEXT, url TEXT, attempt INTEGER, status TEXT, expires REAL,
                detail TEXT, http INTEGER, media TEXT, body BLOB, truncated INTEGER,
                PRIMARY KEY (track, phase, url, attempt))""")
        return db
    except BaseException:
        db.close()
        raise


def expire(db):
    db.execute("""UPDATE reads SET status='interrupted', detail='reservation expired without a saved result'
                  WHERE status='reserved' AND expires <= ?""", (time.time(),))


def set_phase(db, manifest, phase):
    with db:
        db.execute("BEGIN IMMEDIATE")
        expire(db)
        current = db.execute("SELECT phase FROM config").fetchone()[0]
        if current == phase:
            return
        if phase != "followup":
            raise ValueError("the initial phase has closed")
        if db.execute("SELECT 1 FROM reads WHERE status='reserved'").fetchone():
            raise ValueError("initial reads are still running")
        for t in manifest["tracks"]:
            n, requested = db.execute("SELECT COUNT(*), COUNT(DISTINCT url) FROM reads WHERE track=?", (t["id"],)).fetchone()
            if n < t["limit"] and requested < len(t["initial"]):
                raise ValueError(f"{t['id']}: initial reads are still pending")
        db.execute("UPDATE config SET phase='followup'")


def reserve(db, track, phase, url, attempt, timeout):
    with db:
        db.execute("BEGIN IMMEDIATE")
        expire(db)
        if db.execute("SELECT phase FROM config").fetchone()[0] != phase:
            raise ValueError("this phase has closed")
        previous = db.execute("""SELECT attempt, status FROM reads WHERE track=? AND phase=? AND url=?
                                 ORDER BY attempt DESC LIMIT 1""", (track["id"], phase, url)).fetchone()
        if previous:
            if previous["status"] in ("ok", "reserved") or previous["attempt"] + 1 != attempt:
                return None
        elif attempt != 1:
            return None
        count = db.execute("SELECT COUNT(*) FROM reads WHERE track=?", (track["id"],)).fetchone()[0]
        if count >= track["limit"]:
            return None
        deadline = time.time() + timeout
        # The short grace period allows the owner to persist a deadline result before recovery.
        db.execute("INSERT INTO reads(track,phase,url,attempt,status,expires) VALUES(?,?,?,?,'reserved',?)",
                   (track["id"], phase, url, attempt, deadline + 3))
        return deadline


def run(db, manifest, phase, attempt, timeout, reader=bounded_read):
    set_phase(db, manifest, phase)
    for track in manifest["tracks"]:
        for url in track[phase]:
            deadline = reserve(db, track, phase, url, attempt, timeout)
            if deadline is None:
                continue
            try:
                result = reader(url, deadline)
            except (OSError, ValueError) as error:
                result = {"status": "failed", "detail": str(error)[:300]}
            with db:
                db.execute("BEGIN IMMEDIATE")
                expire(db)
                db.execute("""UPDATE reads SET status=?, detail=?, http=?, media=?, body=?, truncated=?
                              WHERE track=? AND phase=? AND url=? AND attempt=? AND status='reserved'""",
                           (result["status"], result.get("detail"), result.get("http"), result.get("media"),
                            bytes.fromhex(result["body_hex"]) if "body_hex" in result else None,
                            int(result.get("truncated", False)), track["id"], phase, url, attempt))


def report(db, manifest):
    with db:
        db.execute("BEGIN IMMEDIATE")
        expire(db)
        phase = db.execute("SELECT phase FROM config").fetchone()[0]
        tracks = []
        for track in manifest["tracks"]:
            rows = [dict(row) for row in db.execute("""SELECT phase,url,attempt,status,detail,http,media,
                      length(body) AS retained_bytes,truncated FROM reads WHERE track=? ORDER BY rowid""", (track["id"],))]
            seen = {(row["phase"], row["url"]) for row in rows}
            tracks.append({"id": track["id"], "limit": track["limit"], "reserved_slots": len(rows),
                           "reads": rows, "unattempted": {p: [url for url in track[p] if (p, url) not in seen] for p in PHASES}})
    return {"scope": "controller reservations for declared document reads only", "phase": phase, "tracks": tracks}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("state", type=Path)
    parser.add_argument("--phase", choices=PHASES, default="initial")
    parser.add_argument("--attempt", type=int, choices=range(1, 13), default=1)
    parser.add_argument("--timeout", type=int, choices=range(1, 31), default=10, metavar="SECONDS")
    args = parser.parse_args()
    try:
        manifest = load_manifest(args.manifest)
        with closing(open_state(args.state, manifest)) as db:
            run(db, manifest, args.phase, args.attempt, args.timeout)
            print(json.dumps(report(db, manifest), indent=2))
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"controlled read failed: {error}\n")


if __name__ == "__main__":
    main()
