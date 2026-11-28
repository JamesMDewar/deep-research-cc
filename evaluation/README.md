# Fixed-source research skill study

The study compares synthesis from identical evidence. One case requires correcting detector counts and distinguishing instrument visits from temperature effects. The other requires selecting a comparable denominator and interpreting pending eligibility decisions. All documents and identifiers are fictional.

## Conditions

| Condition | Author receives | Deliverable |
| :--- | :--- | :--- |
| Baseline | Pinned upstream skill and case packet | Markdown report |
| Portable | Fork skill and the same packet | Markdown report |
| Validated | Fork skill, same packet, evidence format, schema and example | A record submitted to the package validator, then a report generated from the accepted record |

An isolated Codex CLI session authors each response through an existing ChatGPT login. The runner specifies the same model and reasoning effort in every condition. Authors cannot browse or delegate. The runner rejects a trial if the CLI reports unexpected tool activity. A validated trial allows one new authoring call with the previous record and validator error to repair a rejection. Unsuccessful trials remain in the logs and count toward the completion denominator.

## Running a study

Use Python 3.9 or later, Git, the upstream commit referenced in the runner and a Codex CLI authenticated with ChatGPT. Use an empty output directory for each study. The default design uses two cases, three conditions and two repetitions, with one model call per response plus any repairs. The default model can be changed on both commands. The model calls consume the signed-in account's usage allowance.

```powershell
$stamp = Get-Date -Format 'yyMMdd-HHmm'
$study = "C:/Scratch/deep-research-cc/${stamp}_fixed-source-study"
python -B evaluation/run_study.py $study --stamp $stamp
python -B evaluation/grade_study.py $study --stamp $stamp
```

The grader randomizes report IDs and presents one case per new judge session. It withholds treatment labels and the decoding key. A trained human can read the files named `masked-reports` with the source packet and rubric for an independent judgment. Differences in presentation can reveal a condition. The scores measure this rubric on these cases.

## Reading results

* Calculate coverage by dividing the number of material findings recovered by the number predefined in the rubric. Calculate direct citation coverage using the same denominator and require the nearby source or sources to support the recovered finding.
* Report unsupported or erroneous numerical assertions separately. Count noncompletions and validator repairs. A validator acceptance establishes structural consistency. A reviewer compares each claim and number against the supplied documents.
* Compare conditions within cases and across repetitions. The logs record CLI-reported token counts, authoring time, validation attempts, prompt and skill hashes, and completed event types. Input tokens include product instructions and cached tokens. Elapsed time includes network and host scheduling.
* Report browsing, installed skill discovery, subagent scheduling and real-world sources separately. This study holds retrieval fixed and supplies the skill directly to isolate synthesis.
