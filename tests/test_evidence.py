"""Regression tests for the public evidence CLI and its offline validation rules."""

import copy
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "plugins" / "deep-research-cc" / "skills" / "deep-research"
SCRIPT = SKILL / "scripts" / "evidence.py"
EXAMPLE = SKILL / "references" / "example-record.json"
SPEC = importlib.util.spec_from_file_location("research_evidence", SCRIPT)
evidence = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(evidence)


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.record = evidence.read_json(EXAMPLE)

    def test_public_commands_accept_the_distributed_example(self):
        for action in ("validate", "render"):
            with self.subTest(action=action):
                result = subprocess.run([sys.executable, str(SCRIPT), action, str(EXAMPLE)],
                                        capture_output=True, encoding="utf-8", check=False)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
                if action == "render":
                    self.assertIn("4 U/mg", result.stdout)
                    self.assertIn("7 U/mg", result.stdout)
                    self.assertIn("https://example.org/fixture/a", result.stdout)
                    self.assertIn("## Unresolved", result.stdout)
                    self.assertIn("25 °C", result.stdout)
                    self.assertIn("Related claims: cA, cB", result.stdout)
                    self.assertIn("passed structural validation", result.stdout)
                    self.assertNotIn(".. Conditions:", result.stdout)

    def test_cannot_render_dangling_citations_or_free_text_summary(self):
        paths = [("evidence", 0, "source_id"), ("claims", 0, "support", 0, "evidence_id"),
                 ("claims", 0, "track_id"), ("gaps", 0, "claim_ids", 1),
                 ("gaps", 0, "source_ids", 0), ("summary", 1)]
        for path in paths:
            with self.subTest(path=path):
                record = copy.deepcopy(self.record)
                node = record
                for step in path[:-1]:
                    node = node[step]
                node[path[-1]] = "unknown"
                with self.assertRaisesRegex(evidence.RecordError, "unknown reference"):
                    evidence.render(record)

    def test_summary_requires_two_distinct_items_including_a_finding_or_gap(self):
        for summary in (["cA"], ["cA", "cB", "tA"], ["cA", "cA"], ["tA", "tB"], ["sA", "cA"]):
            with self.subTest(summary=summary), self.assertRaises(evidence.RecordError):
                evidence.validate(dict(self.record, summary=summary))

    def test_prevents_unsupported_assertions_and_empty_extracts(self):
        for collection, name, value in (("evidence", "locator", "  "), ("evidence", "content", ""),
                                        ("claims", "support", [])):
            with self.subTest(name=name):
                record = copy.deepcopy(self.record)
                record[collection][0][name] = value
                with self.assertRaises(evidence.RecordError):
                    evidence.validate(record)
        self.record["claims"][0]["support"][0]["reason"] = " "
        with self.assertRaises(evidence.RecordError):
            evidence.validate(self.record)

    def test_quantitative_context_and_conflict_pair_are_required(self):
        for name in ("units", "population_or_denominator", "conditions"):
            with self.subTest(name=name):
                record = copy.deepcopy(self.record)
                del record["claims"][0]["quantity"][name]
                with self.assertRaisesRegex(evidence.RecordError, name):
                    evidence.validate(record)
        record = copy.deepcopy(self.record)
        del record["claims"][0]["quantity"]
        with self.assertRaisesRegex(evidence.RecordError, "quantity"):
            evidence.validate(record)
        self.record["gaps"][0]["claim_ids"] = ["cA"]
        with self.assertRaisesRegex(evidence.RecordError, "two distinct claims"):
            evidence.validate(self.record)

    def test_inference_cannot_use_snippet_or_unavailable_source(self):
        self.record["claims"][0]["status"] = "inference"
        self.assertIn("Inference: ", evidence.render(self.record))
        for access in ("snippet", "unavailable"):
            with self.subTest(access=access):
                self.record["sources"][0]["access"] = access
                with self.assertRaisesRegex(evidence.RecordError, access):
                    evidence.validate(self.record)

    def test_incomplete_tracks_need_gaps_and_can_retain_partial_evidence(self):
        for status in ("blocked", "cancelled", "partial"):
            with self.subTest(status=status):
                record = copy.deepcopy(self.record)
                record["tracks"][1]["status"] = status
                self.assertIn("7 U/mg", evidence.render(record))
                record["gaps"] = []
                with self.assertRaisesRegex(evidence.RecordError, "explicit gap"):
                    evidence.validate(record)

    def test_fully_blocked_run_can_report_a_single_real_gap(self):
        record = dict(self.record, tracks=[{"id": "tA", "question": "What did the primary paper say?", "status": "blocked"}],
                      summary=["gAccess", "tA"], claims=[], evidence=[],
                      gaps=[{"id": "gAccess", "track_id": "tA", "kind": "inaccessible",
                             "question": "What did the paper report?", "reason": "Full text unavailable.",
                             "claim_ids": [], "source_ids": ["sA"]}])
        record["sources"][0]["access"] = "unavailable"
        report = evidence.render(record)
        self.assertIn("Unresolved question:", report)
        self.assertIn("reported status blocked", report)
        self.assertNotIn("## Findings", report)

    def test_rejects_unsafe_links_and_keeps_untrusted_text_literal(self):
        for url in ("javascript:alert(1)", "//example.org/a", "file:///tmp/a", "https://a\\b/c",
                    "https://a.org/>", "https://user:password@example.org/secret", "https://bad url/"):
            with self.subTest(url=url):
                self.record["sources"][0]["url"] = url
                with self.assertRaisesRegex(evidence.RecordError, "URL"):
                    evidence.render(self.record)
        self.record["sources"][0]["url"] = "https://example.org/(a)"
        self.record["claims"][0]["statement"] = "[bad](javascript:bad) <script>.\n## impostor"
        report = evidence.render(self.record)
        self.assertIn(r"\[bad\]", report)
        self.assertIn("&lt;script&gt;", report)
        self.assertNotIn("\n## impostor", report)

    def test_cli_refuses_bad_files_without_partial_output(self):
        for invalid in ('{"version": 1, "version": 1}', '{"version": NaN}', '{"version": '):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as temp:
                path = Path(temp) / "bad.json"
                path.write_text(invalid, encoding="utf-8")
                result = subprocess.run([sys.executable, str(SCRIPT), "render", str(path)],
                                        capture_output=True, encoding="utf-8", check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertTrue(result.stderr.strip())

    def test_namespace_shape_and_exact_version(self):
        self.record["sources"][0]["id"] = "tA"
        with self.assertRaisesRegex(evidence.RecordError, "duplicate"):
            evidence.validate(self.record)
        for version in (2, True, "1"):
            with self.subTest(version=version), self.assertRaises(evidence.RecordError):
                evidence.validate(dict(self.record, version=version))
        with self.assertRaisesRegex(evidence.RecordError, "unknown fields"):
            evidence.validate(dict(self.record, unsupported="arbitrary"))


if __name__ == "__main__":
    unittest.main()
