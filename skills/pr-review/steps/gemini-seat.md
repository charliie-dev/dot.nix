# Gemini seats

Rows `gemini` / `Gemini Pro` (channel `gemini-pro`, default alias `pro`) and `gemini` /
`Gemini Flash` (channel `gemini-flash`, alias `flash`). One headless `gemini` call per selected
channel covers the whole set. The helper builds the prompt: targets, versions, `review_diff=`
paths it writes for PR targets, the spec block from the preparation state, and a strict
JSON-array output schema. Add nothing to it (no prior findings, blast radius or other seats'
output).

## Run (after `authorize-dispatch` allowed it)

1. Materials, per selected channel:

   ```bash
   python3 "$S/pr-review-gemini.py" materials <<'JSON'
   {"preparation_path": "<path>", "channel": "gemini-pro", "confirmation": true}
   JSON
   ```

   Pass `"model": "<name>"` only when the user named one. `OK` gives `packet_path`.
   `UNAVAILABLE`, `NEEDS_DECISION`, `NOT_DISPATCHABLE`, `ERROR` (`TARGET_DIFF_UNAVAILABLE`,
   `SPEC_CONTENT_MISSING`, …): the seat is `FAILED (<reason>)`, no call made.
2. Execute, one Bash call per channel with `run_in_background: true`, output to a `mktemp` file:

   ```bash
   python3 "$S/pr-review-gemini.py" run > "<out file>" <<'JSON'
   {"packet_path": "<packet_path>", "timeout_seconds": 900}
   JSON
   ```

   gemini writes state under `~/.gemini` and calls its API, so expect the sandboxed call to fail
   and rerun it with `dangerouslyDisableSandbox: true`. Wait for the completion notice.
3. Two channels: `python3 "$S/pr-review-gemini.py" merge` with
   `{"channel_results": [<run result>, <run result>]}`.

## Results

- `OK`: `findings` carry `source: gemini`; tag them `[Gemini-Pro]` or `[Gemini-Flash]` by channel.
  `unmapped_findings` go to the audit report as 未定位, not into 發現總覽.
- `FAILED` with `model-mismatch`, `timeout`, `gemini-error: …`, `cli-output-not-json`,
  `output-unreadable`, `no-reply`: seat `FAILED (<reason>)`.
- `FAILED` with `parse-failure`: keep `raw_output` under `[Gemini-Pro-unstructured]` /
  `[Gemini-Flash-unstructured]` in 參考用; it skips Step 4.1 verification.
- `reported_model` is the observed model; `verified: false` means nothing stronger. No rerun, no
  model swap.

First real use: the helper's assumptions about the CLI (`--approval-mode default` exposes only
read tools headless; `--output-format json` has `response`, `stats.models`, `error`) are untested
against the real `gemini` binary. If the run shows a write or shell tool call, stop the seat and
tell the user.
