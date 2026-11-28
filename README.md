# Deep Research for ChatGPT and Codex

Use the `deep-research` skill to answer questions that require several primary sources, reconciliation of conflicting evidence, or an auditable research report. It returns a two-sentence answer, citations beside the claims they support, and unresolved questions when the evidence runs out. A bundled Python tool can validate the evidence record and render the report offline.

This fork adapts Google Gemini's Apache 2.0 DemoLab research skill. The research plugin contains one skill, shared by ChatGPT and Codex. [Original workflow at the pinned revision](https://github.com/google-gemini/demolab/blob/6a5e364114af46a31afd64f833a41e3d83271da6/skills/deep-research/SKILL.md) · [License](LICENSE)

## Install in Codex

```sh
codex plugin marketplace add https://github.com/JamesMDewar/deep-research-cc
codex plugin add deep-research-cc@deep-research-cc
```

Open a new session and select `deep-research` in the skill picker. For example, ask it to reconcile two primary measurements, report the conditions under which each was made, and identify the observations needed to resolve their disagreement. For a local development install, use the checkout path as the marketplace source. [Codex and ChatGPT skill selection](https://learn.chatgpt.com/docs/build-skills)

## Install in ChatGPT

On a workspace with skill uploads enabled, open **Plugins**, select **Skills**, then choose **Add** and **Upload from your computer**. Upload the standalone skill ZIP. If your workspace distributes plugins through a GitHub marketplace, it can import this repository and expose the same research skill. Start a new chat on each client where you want to use it and select the skill. Workspace settings govern availability. [ChatGPT skill uploads](https://help.openai.com/en/articles/20001066-skills-in-chatgpt) · [Workspace plugin installation](https://learn.chatgpt.com/docs/plugins)

To build the standalone ZIP from a checkout using Python 3.10 or newer, run:

```sh
python tools/package_skill.py dist/deep-research.zip
```

The builder prints the archive SHA256 and verifies every member against the canonical skill folder. The ZIP includes the evidence tools, the optional local reader, their documentation, and the license.

## Validate a record

From the repository root, run:

```sh
cd plugins/deep-research-cc/skills/deep-research
python scripts/evidence.py validate references/example-record.json
python scripts/evidence.py render references/example-record.json
```

Substitute your saved record to inspect it or render its Markdown report. Validation errors identify the offending field or reference and produce a nonzero exit status. The validator runs offline with the Python standard library. A reviewer still needs to open the cited material to determine whether it supports the claim. If your client cannot run Python or write a file, request the complete JSON in the reply. You can save and validate that record locally. [Evidence format](plugins/deep-research-cc/skills/deep-research/references/evidence-format.md)

For a local run with hard retrieval limits, the optional reader accepts preselected public document URLs. It reserves a slot before each request, preserves completed reads in SQLite, and allows one follow-up phase. Only requests made through this reader consume its budget. Host-managed searches and delegation remain subject to the host's controls. [Controlled document reads](plugins/deep-research-cc/skills/deep-research/references/controlled-reads.md)

## Evaluate changes

Run `python -m unittest discover -s tests -v` from the repository root. The tests cover package parity, evidence validation, and report rendering. The fixed-source study compares the upstream skill, the portable skill, and the portable skill with validation on the same research briefs. Run `python evaluation/run_study.py --help` for the available conditions and repetitions. Model evaluation uses the caller's Codex account and quota. [Cases](evaluation/fixed_sources.json) · [Scoring rubric](evaluation/rubric.json)
