"""Mask study labels, obtain a fresh model assessment, and validate its scoring."""
import argparse
import json
from pathlib import Path
import random
import re

from run_study import CORPUS, EVAL, chatgpt_cli, invoke, write_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--stamp", required=True)
    parser.add_argument("--model", default="gpt-6.2-astra")
    parser.add_argument("--seed", type=int, default=28349)
    args = parser.parse_args()
    args.output = args.output.resolve()
    args.codex = chatgpt_cli()
    rubric = json.loads((EVAL / "rubric.json").read_text(encoding="utf-8"))
    logs = sorted(args.output.glob("*-r[0-9]*_log.json"))
    cells = []
    for log in logs:
        meta = json.loads(log.read_text(encoding="utf-8"))
        if meta["status"] == "complete":
            report = log.with_name(log.name.removesuffix("_log.json") + "_out.md")
            cells.append((meta["case"], meta["arm"], meta["replicate"], report))
    if not cells:
        parser.error("No completed evaluation cells found.")
    if len(cells) != len({c[:3] for c in cells}):
        parser.error("Duplicate completed cells. Put separate protocols in separate study directories.")
    rng = random.Random(args.seed)
    rng.shuffle(cells)
    masked = {}
    key = {}
    for index, (case, arm, rep, report) in enumerate(cells):
        label = f"R{index + 1:02}"
        masked.setdefault(case, {})[label] = report.read_text(encoding="utf-8")
        key[label] = {"case": case, "arm": arm, "replicate": rep, "filename": report.name}
    key_path = args.output / f"{args.stamp}_condition-key_cfg.json"
    if key_path.exists():
        parser.error(f"Refusing to overwrite {key_path}")
    write_json(key_path, key)
    for case, candidates in masked.items():
        write_json(args.output / f"{args.stamp}_{case}-masked-reports_out.json", candidates)
    scores = {}
    for case, candidates in masked.items():
        prompt = (
            "You are a fresh independent assessor in a fixed-source research writing study. "
            "Review each anonymous report against this case's source snapshots and rubric. Do not call tools or guess treatment. "
            "Score content and citation support independently. Formatting and verbosity have no intrinsic value. "
            "An inline link in the same sentence, adjacent clause, or immediately attached bullet can support a finding; "
            "a bibliography alone cannot. Count distinct numerical errors once. Exclude speculative examples clearly labelled as such. "
            "Output one JSON object keyed by report ID. For each report output an object with these exact keys: "
            "findings (five ordered integers 0 or 1), cited (five ordered integers 0 or 1), numeric_errors "
            "(array of descriptions, empty if none), and notes (short strings justifying any lost points).\n"
            + rubric["instructions"] + "\nFINDINGS\n" + json.dumps(rubric[case]) + "\nSOURCES\n"
            + json.dumps(CORPUS["cases"][case]) + "\nCANDIDATES\n" + json.dumps(candidates, ensure_ascii=False)
        )
        trace = []
        raw = invoke(args, prompt, trace).strip()
        raw = re.sub(r"^\x60\x60\x60(?:json)?\s*|\s*\x60\x60\x60$", "", raw)
        judged = json.loads(raw)
        if set(judged) != set(candidates):
            raise ValueError("Judge returned wrong candidate IDs.")
        for label, entry in judged.items():
            for field in ("findings", "cited"):
                if len(entry[field]) != 5 or any(type(v) is not int or v not in (0, 1) for v in entry[field]):
                    raise ValueError(f"Invalid score {label} {field}.")
            if any(c > f for c, f in zip(entry["cited"], entry["findings"])):
                raise ValueError(f"Citation credit on missing finding {label}.")
            if not isinstance(entry["numeric_errors"], list) or not isinstance(entry["notes"], list):
                raise ValueError(f"Invalid judge notes {label}.")
        write_json(args.output / f"{args.stamp}_{case}-blind-scores_rev.json", {"model": args.model, "calls": trace, "scores": judged})
        scores.update(judged)
    summary = {}
    for label, score in scores.items():
        summary.setdefault(key[label]["arm"], []).append({
            **key[label], "id": label, "findings": sum(score["findings"]), "cited": sum(score["cited"]),
            "numeric_errors": len(score["numeric_errors"])})
    write_json(args.output / f"{args.stamp}_decoded-scores_sum.json", summary)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
