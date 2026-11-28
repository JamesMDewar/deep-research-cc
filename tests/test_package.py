import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from tools.package_skill import build_archive, FILES, PLUGIN, SKILL


class DistributionTests(unittest.TestCase):
    def test_marketplace_targets_one_skill(self):
        root = PLUGIN.parents[1]
        catalog = json.loads((root / ".agents/plugins/marketplace.json").read_text())
        entry, = catalog["plugins"]
        self.assertEqual((root / entry["source"]["path"]).resolve(), PLUGIN)
        manifest = json.loads((PLUGIN / "plugin.json").read_text())
        self.assertEqual(manifest["name"], entry["name"])
        self.assertEqual(list((PLUGIN / "skills").glob("*/SKILL.md")), [SKILL / "SKILL.md"])
        license_text = (root / "LICENSE").read_text()
        self.assertEqual((SKILL / "LICENSE").read_text(), license_text)

    def test_upload_matches_every_skill_resource_and_is_reproducible(self):
        with tempfile.TemporaryDirectory() as work:
            first = Path(work) / "first.zip"
            second = Path(work) / "second.zip"
            self.assertEqual(build_archive(first), build_archive(second))
            self.assertEqual(hashlib.sha256(first.read_bytes()).digest(),
                             hashlib.sha256(second.read_bytes()).digest())
            expected = {p.relative_to(SKILL).as_posix() for p in SKILL.rglob("*")
                        if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"}
            self.assertEqual(set(FILES), expected)
            with ZipFile(first) as archive:
                self.assertEqual(set(archive.namelist()), {f"deep-research/{p}" for p in expected})
                for relative in expected:
                    self.assertEqual(archive.read(f"deep-research/{relative}"),
                                     (SKILL / relative).read_bytes())
