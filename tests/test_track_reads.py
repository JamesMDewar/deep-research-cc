"""Closed-network and concurrency checks for the controlled-read pilot."""

import importlib.util
import json
import socket
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "plugins" / "deep-research-cc" / "skills" / "deep-research" / "scripts" / "track_reads.py"
SPEC = importlib.util.spec_from_file_location("track_reads", SCRIPT)
pilot = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pilot)


class Documents(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.received.append(self.path)
        if self.path == "/slow":
            time.sleep(.25)
            self.send_response(204)
            self.end_headers()
            return
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/unlisted")
            self.end_headers()
            return
        if self.path == "/unavailable":
            self.send_error(503)
            return
        if self.path == "/broken":
            self.send_response(200)
            self.send_header("Content-Length", "12")
            self.end_headers()
            self.wfile.write(b"short")
            return
        body = b"A document." if self.path == "/doc" else b"a" * (pilot.MAX_BYTES + 32)
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name) / "run.sqlite"
        self.manifest_path = Path(self.temp.name) / "manifest.json"

    def manifest(self, paths, followup=(), limit=8):
        self.manifest_path.write_text(json.dumps({"tracks": [{"id": "t", "limit": limit,
            "initial": ["https://example.org/" + path for path in paths],
            "followup": ["https://example.org/" + path for path in followup]}]}), encoding="utf-8")
        return pilot.load_manifest(self.manifest_path)

    def test_local_transport_success_failure_redirect_timeout_and_truncation(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), Documents) as server:
            server.received = []
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            try:
                addr = server.server_address
                pinned = (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", addr)
                base = f"http://fixture.example:{addr[1]}"
                with patch.object(pilot, "resolve_public", return_value=pinned):
                    success = pilot.fetch_document(base + "/doc", time.time() + 2)
                    self.assertEqual(bytes.fromhex(success["body_hex"]), b"A document.")
                    self.assertEqual(pilot.fetch_document(base + "/unavailable", time.time() + 2)["http"], 503)
                    broken = pilot.fetch_document(base + "/broken", time.time() + 2)
                    self.assertEqual(broken["status"], "failed")
                    self.assertEqual(bytes.fromhex(broken["body_hex"]), b"short")
                    self.assertTrue(broken["truncated"])
                    self.assertEqual(pilot.fetch_document(base + "/redirect", time.time() + 2)["status"], "failed")
                    large = pilot.fetch_document(base + "/large", time.time() + 2)
                    self.assertTrue(large["truncated"])
                    self.assertEqual(len(bytes.fromhex(large["body_hex"])), pilot.MAX_BYTES)
                    with self.assertRaises(TimeoutError):
                        pilot.fetch_document(base + "/slow", time.time() + .05)
                self.assertNotIn("/unlisted", server.received)
            finally:
                server.shutdown()
                worker.join()

    def test_retries_and_followup_are_explicit_and_replay_is_idempotent(self):
        manifest = self.manifest(["a", "b"], ["c"])
        calls = []
        def fetch(url, deadline):
            calls.append(url)
            return {"status": "failed", "http": 503} if len(calls) == 1 else {"status": "ok", "body_hex": "61"}
        with closing(pilot.open_state(self.state, manifest)) as db:
            with self.assertRaisesRegex(ValueError, "pending"):
                pilot.run(db, manifest, "followup", 1, 1, fetch)
            pilot.run(db, manifest, "initial", 1, 1, fetch)
            pilot.run(db, manifest, "initial", 1, 1, fetch)
            self.assertEqual(len(calls), 2)
            pilot.run(db, manifest, "initial", 2, 1, fetch)
            pilot.run(db, manifest, "initial", 2, 1, fetch)
            pilot.run(db, manifest, "followup", 1, 1, fetch)
            pilot.run(db, manifest, "followup", 1, 1, fetch)
            self.assertEqual([u.rsplit("/", 1)[1] for u in calls], ["a", "b", "a", "c"])
            self.assertEqual(pilot.report(db, manifest)["tracks"][0]["reserved_slots"], 4)
            with self.assertRaisesRegex(ValueError, "closed"):
                pilot.run(db, manifest, "initial", 1, 1, fetch)
        changed = self.manifest(["a", "b"], ["c", "d"])
        with self.assertRaisesRegex(ValueError, "different manifest"):
            pilot.open_state(self.state, changed)

    def test_competing_runners_reserve_only_the_last_slot(self):
        manifest = self.manifest([str(i) for i in range(9)])
        track = manifest["tracks"][0]
        with closing(pilot.open_state(self.state, manifest)) as db:
            for url in track["initial"][:7]:
                self.assertIsNotNone(pilot.reserve(db, track, "initial", url, 1, 2))
        # Force both unchecked workers to read the same count before either dispatches.
        unchecked = list(track["initial"][:7])
        stale = threading.Barrier(2)
        def dispatch_unchecked(url):
            occupied = len(unchecked)
            stale.wait(timeout=5)
            if occupied < track["limit"]:
                unchecked.append(url)
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(dispatch_unchecked, track["initial"][7:]))
        self.assertEqual(len(unchecked), 9)
        barrier = threading.Barrier(2)
        def compete(url):
            with closing(pilot.open_state(self.state, manifest)) as db:
                barrier.wait(timeout=5)
                return pilot.reserve(db, track, "initial", url, 1, 2) is not None
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(compete, track["initial"][7:])), 1)
        with closing(pilot.open_state(self.state, manifest)) as db:
            status = pilot.report(db, manifest)["tracks"][0]
            self.assertEqual(status["reserved_slots"], 8)
            self.assertEqual(len(status["unattempted"]["initial"]), 1)

    def test_interruption_retains_completed_document_and_uncertain_charge(self):
        manifest = self.manifest(["completed", "interrupted"])
        track = manifest["tracks"][0]
        def interrupted_fetch(url, deadline):
            if url.endswith("/interrupted"):
                raise KeyboardInterrupt
            return {"status": "ok", "body_hex": b"saved".hex()}
        with closing(pilot.open_state(self.state, manifest)) as db:
            with self.assertRaises(KeyboardInterrupt):
                pilot.run(db, manifest, "initial", 1, 1, interrupted_fetch)
        with closing(pilot.open_state(self.state, manifest)) as db:
            with patch.object(pilot.time, "time", return_value=time.time() + 10):
                status = pilot.report(db, manifest)["tracks"][0]
                self.assertEqual([row["status"] for row in status["reads"]], ["ok", "interrupted"])
                self.assertIsNone(pilot.reserve(db, track, "initial", track["initial"][1], 1, 2))
                self.assertIsNotNone(pilot.reserve(db, track, "initial", track["initial"][1], 2, 2))
                self.assertEqual(db.execute("SELECT body FROM reads WHERE status='ok'").fetchone()[0], b"saved")
                self.assertEqual(pilot.report(db, manifest)["tracks"][0]["reserved_slots"], 3)

    def test_child_process_enforces_public_destination_and_wall_time(self):
        result = pilot.bounded_read("http://127.0.0.1/dont-connect", time.time() + 3)
        self.assertEqual(result["status"], "failed")
        self.assertIn("public", result["detail"])
        import subprocess
        with patch.object(pilot.subprocess, "run", side_effect=subprocess.TimeoutExpired("child", 1)):
            self.assertEqual(pilot.bounded_read("https://example.org/slow", time.time() + 1)["status"], "timeout")

    def test_manifest_limits_and_address_validation(self):
        for value in [7, 13, True]:
            with self.subTest(limit=value), self.assertRaisesRegex(ValueError, "limit"):
                self.manifest(["a"], limit=value)
        with self.assertRaisesRegex(ValueError, "only once"):
            self.manifest(["a", "a"])
        for url in ("file:///tmp/a", "https://user@host.cc/a", "https://example.org/a#fragment"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                pilot.check_url(url)
        mixed = [("", "", "", "", ("8.8.8.8", 80)), ("", "", "", "", ("10.0.0.1", 80))]
        with patch.object(pilot.socket, "getaddrinfo", return_value=mixed), self.assertRaisesRegex(ValueError, "public"):
            pilot.resolve_public("fixture.example", 80)

    def test_same_document_can_be_rechecked_across_tracks_and_phases(self):
        first = self.manifest(["same"], ["same"])["tracks"][0]
        second = dict(first, id="verification", followup=[])
        self.manifest_path.write_text(json.dumps({"tracks": [first, second]}), encoding="utf-8")
        manifest = pilot.load_manifest(self.manifest_path)
        fetch = lambda url, deadline: {"status": "ok", "body_hex": "61"}
        with closing(pilot.open_state(self.state, manifest)) as db:
            pilot.run(db, manifest, "initial", 1, 2, fetch)
            tracks = pilot.report(db, manifest)["tracks"]
            self.assertEqual([t["reserved_slots"] for t in tracks], [1, 1])
            self.assertEqual(tracks[0]["unattempted"]["followup"], first["followup"])
            pilot.run(db, manifest, "followup", 1, 2, fetch)
            self.assertEqual([t["reserved_slots"] for t in pilot.report(db, manifest)["tracks"]], [2, 1])


if __name__ == "__main__":
    unittest.main()
