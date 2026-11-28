"""Build a standalone skill upload from the same files the marketplace installs."""
import argparse
import hashlib
import os
from pathlib import Path
import tempfile
from zipfile import ZipFile, ZipInfo


PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "deep-research-cc"
SKILL = PLUGIN / "skills" / "deep-research"
FILES = (
    "LICENSE",
    "SKILL.md",
    "references/controlled-reads.md",
    "references/evidence-format.md",
    "references/evidence.schema.json",
    "references/example-record.json",
    "scripts/evidence.py",
    "scripts/track_reads.py",
)


def build_archive(destination):
    destination = destination.resolve()
    if destination.suffix.lower() != ".zip" or destination.is_relative_to(PLUGIN):
        raise ValueError("Choose a .zip destination outside the plugin directory.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as staging:
        temporary = Path(staging.name)
    try:
        with ZipFile(temporary, "w") as archive:
            for relative in FILES:
                entry = ZipInfo(f"{SKILL.name}/{relative}")
                entry.create_system = 3
                entry.external_attr = 0o100644 << 16
                archive.writestr(entry, (SKILL / relative).read_bytes())
        with ZipFile(temporary) as archive:
            for relative in FILES:
                if archive.read(f"{SKILL.name}/{relative}") != (SKILL / relative).read_bytes():
                    raise ValueError(f"Archive content differs from {relative}")
        digest = hashlib.sha256(temporary.read_bytes()).hexdigest()
        os.replace(temporary, destination)
        return digest
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        digest = build_archive(args.destination)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(f"SHA256 {digest}  {args.destination}")
