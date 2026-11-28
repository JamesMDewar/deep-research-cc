"""Validate a version 1 research record and render its cited report offline."""

import argparse
import html
import json
import re
import sys
import unicodedata
from pathlib import Path
from urllib.parse import quote, urlsplit


SCHEMA_FILE = Path(__file__).resolve().parents[1] / "references" / "evidence.schema.json"


class RecordError(ValueError):
    """The record cannot be validated or rendered."""


def read_json(path):
    def reject_duplicates(pairs):
        result = {}
        for name, value in pairs:
            if name in result:
                raise RecordError(f"Duplicate JSON key: {name!r}")
            result[name] = value
        return result

    def reject_constant(value):
        raise RecordError(f"Invalid JSON number: {value}")

    return json.loads(
        path.read_text(encoding="utf-8-sig"),
        object_pairs_hook=reject_duplicates,
        parse_constant=reject_constant,
    )


def check_shape(value, rule, definitions, path):
    """Interpret exactly the JSON Schema keywords used by the bundled schema."""
    known = {
        "$schema", "$defs", "$ref", "title", "type", "const", "enum", "required",
        "properties", "additionalProperties", "items", "minItems", "maxItems",
        "uniqueItems", "minLength", "pattern",
    }
    if set(rule) - known:
        raise RuntimeError(f"Unsupported schema keywords: {set(rule) - known}")
    if "$ref" in rule:
        check_shape(value, definitions[rule["$ref"].removeprefix("#/$defs/")], definitions, path)
        return

    types = {"array": list, "object": dict, "string": str, "integer": int}
    if "type" in rule and type(value) is not types[rule["type"]]:
        raise RecordError(f"{path}: expected {rule['type']}")
    if "enum" in rule and value not in rule["enum"]:
        raise RecordError(f"{path}: expected one of {', '.join(rule['enum'])}")
    if "const" in rule and value != rule["const"]:
        raise RecordError(f"{path}: expected {rule['const']!r}")

    if isinstance(value, dict):
        fields = rule.get("properties", {})
        missing = set(rule.get("required", [])) - value.keys()
        if missing:
            raise RecordError(f"{path}: missing {', '.join(sorted(missing))}")
        unknown = value.keys() - fields.keys()
        if unknown and rule.get("additionalProperties") is False:
            raise RecordError(f"{path}: unknown fields {', '.join(sorted(unknown))}")
        for key in fields.keys() & value.keys():
            check_shape(value[key], fields[key], definitions, f"{path}.{key}")
    elif isinstance(value, list):
        if len(value) < rule.get("minItems", 0) or len(value) > rule.get("maxItems", len(value)):
            raise RecordError(f"{path}: unexpected item count ({len(value)})")
        if rule.get("uniqueItems") and len({json.dumps(item, sort_keys=True) for item in value}) != len(value):
            raise RecordError(f"{path}: duplicate items")
        for idx, item in enumerate(value):
            check_shape(item, rule["items"], definitions, f"{path}[{idx}]")
    elif isinstance(value, str):
        if len(value) < rule.get("minLength", 0) or ("pattern" in rule and not re.search(rule["pattern"], value)):
            raise RecordError(f"{path}: invalid or empty text")
        if any(unicodedata.category(c) in {"Cc", "Cs", "Cf"} and c not in "\n\r\t" for c in value):
            raise RecordError(f"{path}: contains a control or formatting character")


def validate_url(url, path):
    if any(c.isspace() or c in '\\<>"' for c in url):
        raise RecordError(f"{path}: supply an absolute HTTP(S) URL without spaces or delimiters")
    try:
        parsed = urlsplit(url)
        # Accessing port checks its syntax and range, even for an IPv6 host.
        _ = parsed.port
        if (parsed.scheme not in {"https", "http"} or not parsed.hostname
                or parsed.username is not None or parsed.password is not None):
            raise ValueError("expected HTTP(S), a host and no embedded credentials")
    except ValueError as exc:
        raise RecordError(f"{path}: invalid URL ({exc})") from exc


def require_ref(index, key, where):
    if key not in index:
        raise RecordError(f"{where}: unknown reference {key!r}")
    return index[key]


def validate(record):
    schema = read_json(SCHEMA_FILE)
    check_shape(record, schema, schema["$defs"], "$")

    groups = {}
    used = set()
    for group in ("tracks", "sources", "evidence", "claims", "gaps"):
        index = {}
        for item in record[group]:
            key = item["id"]
            if key in used or key.strip() != key:
                raise RecordError(f"{group}: duplicate or invalid ID {key!r}")
            index[key] = item
            used.add(key)
        groups[group] = index

    for source in record["sources"]:
        validate_url(source["url"], f"{source['id']}.url")

    for entry in record["evidence"]:
        source = require_ref(groups["sources"], entry["source_id"], entry["id"])
        if source["access"] in {"snippet", "unavailable"}:
            raise RecordError(f"{entry['id']}: {source['access']} access cannot supply evidence")

    covered_tracks = set()
    for claim in record["claims"]:
        require_ref(groups["tracks"], claim["track_id"], claim["id"])
        if re.search(r"(?<!\w)\d", claim["statement"]) and "quantity" not in claim:
            raise RecordError(f"{claim['id']}: supply quantity context for a numeric statement")
        linked_evidence = set()
        for support in claim["support"]:
            key = support["evidence_id"]
            require_ref(groups["evidence"], key, claim["id"])
            if key in linked_evidence:
                raise RecordError(f"{claim['id']}: duplicate supporting evidence {key!r}")
            linked_evidence.add(key)
        covered_tracks.add(claim["track_id"])

    gap_tracks = set()
    for gap in record["gaps"]:
        require_ref(groups["tracks"], gap["track_id"], gap["id"])
        for key in gap["claim_ids"]:
            require_ref(groups["claims"], key, gap["id"])
        for key in gap.get("source_ids", []):
            require_ref(groups["sources"], key, gap["id"])
        if gap["kind"] == "conflict" and len(gap["claim_ids"]) < 2:
            raise RecordError(f"{gap['id']}: a conflict must identify at least two distinct claims")
        gap_tracks.add(gap["track_id"])

    for track in record["tracks"]:
        key = track["id"]
        if track["status"] != "complete" and key not in gap_tracks:
            raise RecordError(f"{key}: {track['status']} track requires an explicit gap")
        if key not in covered_tracks and key not in gap_tracks:
            raise RecordError(f"{key}: track requires at least one finding or gap")

    report_items = groups["claims"] | groups["gaps"]
    for key in record["summary"]:
        require_ref(report_items | groups["tracks"], key, "summary")
    if not any(key in report_items for key in record["summary"]):
        raise RecordError("summary: include at least one finding or unresolved gap")
    return groups


def literal(value):
    """Render record prose as inline text, including punctuation in quotes or IDs."""
    value = html.escape(" ".join(value.split()), quote=False)
    return re.sub(r"([\\\[\]\x60*_!#|~])", r"\\\1", value)


def source_link(source, label):
    # Use an angle-delimited Markdown destination; encode all destination delimiters.
    url = quote(source["url"], safe=":/?#[]@!$&'()*+,;=%-._~")
    return f"[{literal(label)}](<{url}>)"


def finding(claim, groups):
    links = []
    for support in claim["support"]:
        entry = groups["evidence"][support["evidence_id"]]
        source = groups["sources"][entry["source_id"]]
        links.append(source_link(source, f"{source['title']}, {entry['locator']}"))
    prefix = "Inference: " if claim["status"] == "inference" else ""
    return f"{prefix}{literal(claim['statement'])} {' '.join(links)}"


def render(record):
    groups = validate(record)

    def item_text(key):
        if key in groups["claims"]:
            return finding(groups["claims"][key], groups)
        if key in groups["gaps"]:
            return "Unresolved question: " + literal(groups["gaps"][key]["question"])
        track = groups["tracks"][key]
        return f"Track {literal(track['id'])} has reported status {track['status']}."

    lines = [f"# {literal(record['question'])}", "", "## Summary", ""]
    lines.extend(f"- {item_text(key)}" for key in record["summary"])
    if record["claims"]:
        lines.extend(["", "## Findings", ""])
        for claim in record["claims"]:
            lines.append(f"- **{literal(claim['id'])}** {finding(claim, groups)}")
            if "quantity" in claim:
                ctx = claim["quantity"]
                context = []
                for label, key in (("Units", "units"), ("Population or denominator", "population_or_denominator"),
                                   ("Conditions", "conditions")):
                    value = literal(ctx[key])
                    ending = "" if value.endswith((".", "?", "!")) else "."
                    context.append(f"{label}: {value}{ending}")
                lines.append("  - " + " ".join(context))
            for support in claim["support"]:
                lines.append(f"  - {literal(support['evidence_id'])}: {literal(support['reason'])}")
    if record["gaps"]:
        lines.extend(["", "## Unresolved", ""])
        for gap in record["gaps"]:
            links = [source_link(groups["sources"][key], key) for key in gap.get("source_ids", [])]
            claims = ", ".join(map(literal, gap["claim_ids"]))
            lines.append(f"- **{literal(gap['id'])}** {literal(gap['question'])} {literal(gap['reason'])}"
                         + (f" Related claims: {claims}." if claims else "")
                         + (" " + " ".join(links) if links else ""))
    lines.extend(["", "## Track status", ""])
    for track in record["tracks"]:
        lines.append(f"- **{literal(track['id'])}** ({track['status']}) {literal(track['question'])}")
    if record["evidence"]:
        lines.extend(["", "## Evidence", ""])
        for entry in record["evidence"]:
            source = groups["sources"][entry["source_id"]]
            link = source_link(source, f"{source['title']}, {entry['locator']}")
            metadata = ", ".join(literal(source[key]) for key in ("document_type", "access", "origin"))
            lines.append(f"- **{literal(entry['id'])}** {link} ({metadata}). {literal(entry['content'])}")
    lines.extend(["", "The evidence record passed structural validation (version 1)."])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("validate", "render"))
    parser.add_argument("record", type=Path)
    args = parser.parse_args()
    try:
        record = read_json(args.record)
        if args.action == "render":
            sys.stdout.write(render(record))
        else:
            validate(record)
            print("Valid evidence record (version 1).")
    except (OSError, ValueError, RecursionError) as exc:
        print(f"{args.record}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
