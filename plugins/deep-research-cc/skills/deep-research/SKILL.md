---
name: deep-research
description: Investigate broad questions, reconcile conflicting findings, and compare evidence across primary sources. Use for research syntheses with traceable citations. Answer simple factual lookups directly.
license: Apache-2.0
metadata:
  upstream-author: Google Gemini
  upstream-commit: 6a5e364114af46a31afd64f833a41e3d83271da6
  version: "1.2.0"
---

# Deep research

Adapted from Google Gemini's DemoLab deep research skill. This fork adds portable execution instructions and an offline evidence check.

## Investigate

1. Define the question and the comparison that would answer it. Clarify only ambiguities that would materially change the search. For a broad investigation, choose 3 to 5 distinct questions, or 2 to 3 when time or model latency limits coverage. Use a brief orientation search for unfamiliar topics.
2. Give each track a question, source scope, and explicit ceiling of 8 to 12 retrieval operations. A search or document read counts as one operation per underlying request, including retries. Use parallel workers if available. Otherwise work through the tracks directly. For a supplied source packet, examine it first and honor any limit on external retrieval.
3. Open the primary source for each consequential finding. Record its URL, a locator within the document, a short passage or raw result, and how it supports the claim. For numbers preserve units, denominator, conditions, and date where relevant. Identify summaries of the same underlying observation and distinguish inference from direct observation. Record an access gap if the full evidence is unavailable.
4. Preserve verified findings as they arrive. If most tracks finish and a worker stalls, end that track where the host permits and retain its open question. Use at most one targeted follow-up pass for material gaps. For high-stakes or data-heavy findings, seek an independent check with the resources available. State what the check covered. Report any limits on observing tool use or cancelling workers.

## Deliver

Open with two concise sentences answering the question. Put clickable citations beside the claims they support. Explain conflicting findings in terms of the conditions or evidence that differ. Include an Unresolved section when gaps affect interpretation. Save the report to the requested or available artifact destination, or return it in chat.

For an auditable synthesis, build the record using [the evidence format](references/evidence-format.md) and [the example](references/example-record.json). Use this mode by default for multi-source reports when file and Python execution are available, or whenever the user requests a verifiable record. From the skill directory, run:

```sh
python scripts/evidence.py validate record.json
python scripts/evidence.py render record.json
```

Keep runtime status out of evidence fields. The renderer adds the result of its own structural check. Resolve validation errors against the sources, deliver the report, and retain the record with it. Assess factual support by inspecting the cited material.

If file output fails after a record was requested, return the complete JSON in chat. When another process will validate it, return the record alone if requested. If the host offers neither Python nor an external validator, disclose that execution status beside the deliverable.

For local runs that require a hard ceiling on reads of preselected URLs, use the [controlled reads pilot](references/controlled-reads.md). Its counts cover requests it mediates. Other host tools retain their own execution policies.
