---
name: cfd-review-loop
description: "W2 CFD physical-mechanism analysis and adversarial review loop: replaces W&B-coupled auto-review-loop with artifact-grounded fluid-mechanics critique, claim adjudication, and validated wiki capture."
argument-hint: "[study-scope] [--max-rounds 3]"
---

# CFD Physical Mechanism & Cross-Model Review Loop (W2)

Read `../shared-references/cfd-vv-contract.md`, `../shared-references/reviewer-backends.md`, and `../shared-references/reviewer-independence.md` before starting.

Target Study: **$ARGUMENTS**

## Prerequisites

1. Verify `study_state.json` and `vv/approved_numerical_protocol.json` exist and have `scientific_status == "PASS"`.
2. Exclude every `Attempt` whose `vv_report.json` is not `PASS`. Never mix unvalidated exploratory outputs with validated `Production Batch` evidence.

## Iterative Review Loop (Default Max 3 Rounds)

In each round:
1. **Synthesize Physical Mechanism Narrative (`analysis/MECHANISM_DRAFT.md`)**
   - Separate observed metrics (linked to exact `cases/<id>/attempts/<n>/metrics.json` & `forces.csv`), inferred physical mechanisms (pressure distribution, vortex shedding phase, energy/rotation balance), competing hypotheses, and explicit 2D validity boundaries ($Re_c \approx 188.5$ for fixed cylinder).
2. **Integrity & Claim Adjudication**
   - Run `/experiment-audit` pointing the configured reviewer directly at `vv/approved_numerical_protocol.json`, `cases/*/attempts/*/run.json`, `metrics.json`, and `vv_report.json` (never pass executor summaries in place of raw files).
   - Run `/result-to-claim` to classify every physical claim as supported, limited, or missing computational evidence.
3. **Adversarial Critique & Action Routing**
   - Run `/research-review` (and `/kill-argument` on the final pre-writing round) using `.aris/reviewer.json` (remember same-family Codex self-review is strictly `provisional`; cross-family acceptance requires an opposite-family reviewer such as `antigravity`, `agy`, or `llm-chat`).
   - Route reviewer findings honestly:
     - **Numerical gap (`COMPUTE`)**: return to `/cfd-case-plan` / `/cfd-vv-loop` / `/cfd-batch-run` to add targeted Cases (respecting Human Gate 2 if protocol or major compute budget changes).
     - **Mechanism depth gap (`DEEPEN`)**: extract targeted diagnostics (e.g., pressure/viscous decomposition, phase-averaged wake structure, scaling laws) from existing `L1`/`L2` data.
     - **Accepted (`PASS`)**: finalize `NARRATIVE_REPORT.md` ready for `/cfd-paper-write`.

## Validated Research Wiki Capture (ADR-0004)

After `PASS`, ingest ONLY verified `Benchmark` and `Production Batch` summaries into `research-wiki/experiments/` with `protocol_sha256` and `verification_status: VALIDATED`. Never ingest failed or unvalidated `Attempt`s.
