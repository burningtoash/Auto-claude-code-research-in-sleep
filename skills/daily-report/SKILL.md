---
name: daily-report
description: "Headless pure-Python daily advisor report generator: produces a strict 1-page 16:9 PDF, editable 1-slide PPTX, and 3-5 sentence WeChat group summary from Study logs and latest verified figures."
argument-hint: "[--date YYYY-MM-DD] [--figure path/to/latest.png]"
allowed-tools: Bash(*), Read, Write, Glob
---

# Daily 1-Page Advisor Report (Headless PDF + PPTX + WeChat Summary)

Read `../shared-references/cfd-vv-contract.md` before starting.

Arguments: **$ARGUMENTS**

## Workflow

1. **Resolve `$ARIS_REPO`** via env, `.aris/installed-skills.txt`, or `$HOME/.aris/repo`.
2. **Gather Grounded Study Facts** from `study_state.json`, `vv/approved_numerical_protocol.json`, `vv/attempts/*/vv_report.json`, `findings.md`, and the latest progress figure PNG.
   - Clearly label unverified metrics as `UNVALIDATED` if `G0–G5` has not yet passed; never present failed runs as validated breakthroughs.
3. **Write Structured Payload** to `reports/daily/payload_<YYYY-MM-DD>.json` containing:
   - `date`, `study_name`, `stage`, `protocol_sha256`, `scientific_status`
   - `kpis` (4 concise cards)
   - `figure_title`, `figure_caption`
   - `accomplishments` (2–4 concise items)
   - `issues` (1–3 honest blockers/risks)
   - `resolved` (1 concise sentence)
   - `next_plan` (2–3 concrete next steps)
4. **Render Headless Bundle** (works identically on Windows & headless Linux with zero GUI/LaTeX):
   ```bash
   PYTHONPATH="$ARIS_REPO" python "$ARIS_REPO/cfd/reporting/daily_report.py" \
     --input reports/daily/payload_<YYYY-MM-DD>.json \
     --out-dir reports/daily \
     --figure <latest-figure.png>
   ```
5. **Verify Outputs**: confirm `daily_<date>.pdf` (strictly 1 page), `daily_<date>.pptx` (strictly 1 slide), and `wechat_summary_<date>.txt` (4-part 3–5 sentence summary) exist and present the summary ready for the user to review before posting to the advisor WeChat group.
