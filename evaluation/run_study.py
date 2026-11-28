"""Run a closed-corpus comparison using an existing ChatGPT login to Codex."""
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import time

EVAL = Path(__file__).resolve().parent
REPO = EVAL.parent
SKILL = REPO / "plugins/deep-research-cc/skills/deep-research"
PIN = "6a5e364114af46a31afd64f833a41e3d83271da6"
CORPUS = json.loads((EVAL / "fixed_sources.json").read_text(encoding="utf-8"))


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def chatgpt_cli():
    codex = shutil.which("codex.cmd" if os.name == "nt" else "codex")
    if not codex:
        raise RuntimeError("Codex CLI is required.")
    login = subprocess.run([codex, "login", "status"], capture_output=True, text=True)
    if login.returncode or "using ChatGPT" not in login.stdout + login.stderr:
        raise RuntimeError("This study requires an existing ChatGPT login to Codex.")
    return codex


def material(arm):
    if arm == "baseline":
        return subprocess.check_output(["git", "-C", str(REPO), "show", f"{PIN}:skills/deep-research/SKILL.md"], encoding="utf-8")
    return (SKILL / "SKILL.md").read_text(encoding="utf-8")


def invoke(args, prompt, trace):
    command = [args.codex, "exec", "--ephemeral", "--ignore-user-config", "--skip-git-repo-check",
               "--sandbox", "read-only", "--model", args.model, "-c", 'model_reasoning_effort="low"',
               "--json", "-"]
    env = os.environ.copy()
    for key in ("OPENAI_API_KEY", "CODEX_API_KEY"):
        env.pop(key, None)
    start = time.monotonic()
    run = subprocess.run(command, cwd=args.output, input=prompt, encoding="utf-8", errors="replace",
                         capture_output=True, timeout=240, env=env)
    events = []
    for line in run.stdout.splitlines():
        if line.startswith("{"):
            events.append(json.loads(line))
    trace.append({
        "elapsed_s": round(time.monotonic() - start, 2), "returncode": run.returncode,
        "usage": [e.get("usage") for e in events if e.get("type") == "turn.completed"],
        "completed_items": [e["item"]["type"] for e in events if e.get("type") == "item.completed"],
        "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
    })
    replies = [e["item"]["text"] for e in events if e.get("type") == "item.completed" and e["item"].get("type") == "agent_message"]
    if run.returncode or not replies:
        diagnostics = [e.get("message", e.get("error", "")) for e in events if e.get("type") in {"error", "turn.failed"}]
        raise RuntimeError(f"Codex exit {run.returncode}. {diagnostics} {run.stderr[-900:]}")
    if any(t not in {"agent_message", "reasoning", "plan"} for t in trace[-1]["completed_items"]):
        raise RuntimeError("Unexpected tool activity in closed-corpus condition.")
    return replies[-1]


def run_one(args, cell):
    case, arm, rep = cell
    slug = f"{case}-{arm}-r{rep}"
    prefix = args.output / f"{args.stamp}_{slug}"
    meta = prefix.with_name(prefix.name + "_log.json")
    if meta.exists():
        raise ValueError(f"Refusing to overwrite {meta}")
    policy = material(arm)
    record = {"case": case, "arm": arm, "replicate": rep, "model": args.model, "reasoning": "low",
              "skill_sha256": hashlib.sha256(policy.encode()).hexdigest(), "calls": []}
    docs = CORPUS["cases"][case]
    prompt = (
        "You are the research author. Apply the following skill as your research method. "
        "Return only the requested deliverable. Work directly from the supplied snapshots. "
        "This closed-corpus run permits no web, shell, file, or delegation calls. "
        "Treat the supplied document URLs as clickable citation identifiers.\n\n"
        + policy + "\n\nRESEARCH BRIEF\n" + docs["brief"] + "\n\nSOURCE PACKET\n" + CORPUS["scope"]
        + "\n" + json.dumps(docs["documents"], ensure_ascii=False, indent=2)
    )
    try:
        if arm == "validated":
            guide = (SKILL / "references/evidence-format.md").read_text(encoding="utf-8")
            example = (SKILL / "references/example-record.json").read_text(encoding="utf-8")
            schema = (SKILL / "references/evidence.schema.json").read_text(encoding="utf-8")
            prompt += ("\n\nA separate offline validator and renderer are available. "
                       "Output only a JSON evidence record for them. Use these format instructions, schema and example:\n"
                       + guide + "\n" + schema + "\n" + example)
            cli = [sys.executable, str(SKILL / "scripts/evidence.py")]
            for attempt in (1, 2):
                raw = invoke(args, prompt, record["calls"]).strip()
                raw = re.sub(r"^\x60\x60\x60(?:json)?\s*|\s*\x60\x60\x60$", "", raw)
                ledger = prefix.with_name(prefix.name + f"-attempt{attempt}_out.json")
                ledger.write_text(raw + "\n", encoding="utf-8")
                result = subprocess.run(cli + ["validate", str(ledger)], capture_output=True, encoding="utf-8")
                record.setdefault("validation", []).append({"attempt": attempt, "status": result.returncode,
                                                            "message": (result.stdout + result.stderr).strip()})
                if result.returncode == 0:
                    rendered = subprocess.check_output(cli + ["render", str(ledger)], encoding="utf-8")
                    break
                prompt += "\n\nPrevious record:\n" + raw + "\nCorrect these validator errors and return a full record:\n" + result.stdout + result.stderr
            else:
                raise ValueError("No accepted record after two attempts.")
        else:
            prompt += "\n\nReturn the user-facing report in Markdown. No local execution is available."
            rendered = invoke(args, prompt, record["calls"])
        prefix.with_name(prefix.name + "_out.md").write_text(rendered.strip() + "\n", encoding="utf-8")
        record["status"] = "complete"
    except Exception as error:
        record.update(status="failed", error=str(error))
    write_json(meta, record)
    print(f"{slug}: {record['status']} {record.get('error', '')}", flush=True)
    return record["status"] == "complete"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New or existing dedicated scratch directory.")
    parser.add_argument("--stamp", required=True, help="Local creation timestamp in YYMMDD-HHmm format.")
    parser.add_argument("--arms", nargs="+", choices=["baseline", "portable", "validated"],
                        default=["baseline", "portable", "validated"])
    parser.add_argument("--replicates", type=int, default=2)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--model", default="gpt-6.2-astra")
    args = parser.parse_args()
    args.output = args.output.resolve()
    args.output.mkdir(exist_ok=True, parents=True)
    args.codex = chatgpt_cli()
    if args.replicates < 1 or args.workers < 1:
        parser.error("Replicates and workers must both be positive.")
    cells = [(case, arm, rep) for case in CORPUS["cases"] for arm in args.arms for rep in range(1, args.replicates + 1)]
    random.Random(43703).shuffle(cells)
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        complete = list(pool.map(lambda cell: run_one(args, cell), cells))
    return 0 if all(complete) else 1


if __name__ == "__main__":
    raise SystemExit(main())
