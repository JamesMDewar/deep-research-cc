# Controlled document reads (optional pilot)

Use this local Python 3.9+ command when a research run needs an enforceable ceiling on reads of preselected public documents. Put the questions and rationale in the evidence record. Give the controller a manifest containing one to five tracks. The initial phase and optional follow-up phase each accept up to 12 distinct URLs per track. To recheck a document independently, declare its URL in another track or phase. Each declared read draws on its track's budget.

```json
{
  "tracks": [
    {
      "id": "http",
      "limit": 8,
      "initial": ["https://www.rfc-editor.org/rfc/rfc9110.txt"],
      "followup": ["https://www.rfc-editor.org/rfc/rfc9111.txt"]
    }
  ]
}
```

Save the manifest as `manifest.json`. From the skill directory run:

```sh
python scripts/track_reads.py manifest.json state.sqlite
python scripts/track_reads.py manifest.json state.sqlite --attempt 2
python scripts/track_reads.py manifest.json state.sqlite --phase followup
```

- The first command reserves one slot per selected initial read before opening the connection. The JSON report lists reservations, final dispositions, HTTP statuses, retained byte counts and unattempted URLs. Each track has 8 to 12 slots shared across phases. A controller invocation processes its eligible documents sequentially. Concurrent invocations share the same local SQLite file.
- Rerunning a phase and attempt number cannot duplicate that reservation. The second command explicitly requests a second attempt for failed, timed out or interrupted first attempts. It consumes another slot. Successful documents are skipped. To retry another failure, select the next consecutive attempt. Automatic redirects and transport retries are disabled.
- Start the optional follow-up after initial work has finished or exhausted its budget. The phase transition is permanent for that state. Replaying the follow-up resumes the same pass. Changing the manifest requires a new run and a different state file.
- Use `--timeout SECONDS` for a wall-time limit of 1 to 30 seconds per document, including DNS lookup and body transfer. The default is 10 seconds. Each worker process uses the first vetted public address and verifies the hostname certificate for HTTPS. The controller reads at most 65,537 response bytes and retains at most 65,536. A truncated result is a partial document. The controller preserves completed documents when another read fails or the process stops. An owner that disappears leaves a charged reservation. After the deadline plus three seconds, a later invocation records it as interrupted. It may be impossible to tell whether the remote server received that request.
- Inspect the retained bytes before quoting or citing the document. For example, the following command prints the retained UTF-8 text for one successful document. Specify its exact manifest URL as the last argument.

```sh
python -c "import sqlite3,sys; db=sqlite3.connect(sys.argv[1]); row=db.execute('SELECT body FROM reads WHERE url=? AND status=?',(sys.argv[2],'ok')).fetchone(); print(row[0].decode('utf-8',errors='replace') if row else 'No saved success')" state.sqlite https://www.rfc-editor.org/rfc/rfc9110.txt
```

A successful command returns a JSON status report even if some reads failed. Carry failed, interrupted, truncated and budget-exhausted reads into the research record as appropriate. Reads that exceed the remaining budget stay unattempted. Each run can retain at most 60 successful responses of 64 KiB each. Keep the state on a local filesystem that supports SQLite locking.

The count covers controller reservations. Some may never reach a server. Search, browser actions, citation quality, worker delegation, and any tool called outside this command remain outside its observation. The pilot offers no search service, dynamic URL discovery, authenticated browsing or hosted endpoint. It limits document bodies and elapsed time. It does not select the most relevant passages when a document exceeds the byte limit.

In the deterministic fault test, two unchecked workers see seven occupied slots against a limit of eight. Both would dispatch, producing nine total. With atomic reservations and two SQLite connections, only one worker can claim that final slot. Loopback fixture tests separately exercise success, a server error, redirect refusal, a delayed endpoint and body truncation. An interruption test recovers a prior completed response and charges the unresolved reservation. These checks establish the tested controller properties. They do not measure effects on research quality or live host-managed usage.
