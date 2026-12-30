---
name: cfd-pipeline
description: "End-to-end CFD & WaterLily research orchestrator: W1 fluid literature & case planning -> Human Gate 1 -> W1.5 deterministic G0-G5 V&V & Production Batch -> Human Gate 2 -> W2 cross-model physical-mechanism review -> W3 fluid journal writing & headless daily reports."
argument-hint: "[study-topic-or-brief] [--backend local-cpu|local-cuda|remote-ssh|hpc-scheduler] [--venue pof|elsevier]"
allowed-tools: Bash(*), Read, Write, Edit, Grep, Glob, Skill
---

# CFD Research Pipeline (WaterLily End-to-End Orchestrator)

Read `../shared-references/cfd-vv-contract.md` and `../shared-references/reviewer-backends.md` before starting.

Study request: **$ARGUMENTS**

## Architecture: Soft Ends, Hard Middle

This orchestrator replaces ML-centric `/research-pipeline` for computational fluid dynamics and fluid-structure interaction Studies:

1. **Stage W1 — Fluid Literature & Study Design (Flexible Reflection)**
   - Ensure persistent memory exists via `/research-wiki` (`init` if absent).
   - Run `/cfd-lit-review` to survey local PDFs, optional Zotero, OpenAlex, Semantic Scholar, and CrossRef (never rely on arXiv alone for fluid journals).
   - Run `/cfd-case-plan` to formalize falsifiable hypotheses, dimensionless parameters, read-only `Benchmark` references, and `case_matrix.csv`.
   - **MANDATORY HUMAN GATE 1**: Present the hypothesis, chosen `Benchmark`, 2D physical applicability boundary (e.g., $Re_c \approx 188.5$ for fixed cylinder), and `case_matrix.csv`. Stop and wait for explicit user approval before spending compute.

2. **Stage W1.5 — Deterministic CFD Verification & Production Batch (Hard Middle)**
   - Run `/cfd-vv-loop` to execute the locked `Physics Template`, verify `G0–G5` deterministically, and freeze `vv/approved_numerical_protocol.json`.
   - **MANDATORY HUMAN GATE 2**: Present the `G0–G5` Verification Gate evidence, `protocol_sha256`, hardware/precision metadata, and estimated compute budget. Wait for explicit user release approval (`--approve-human-gate-2`) before running `/cfd-batch-run`.
   - Run `/cfd-batch-run` to execute the resumable `Production Batch` on the configured `Compute Backend` (`local-cpu`, `local-cuda`, `remote-ssh`, or `hpc-scheduler` export).

3. **Stage W2 — Physical Mechanism & Cross-Model Critique**
   - Run `/cfd-review-loop` so an independent opposite-family reviewer audits raw `forces.csv` / `metrics.json` / `vv_report.json` against proposed physical mechanisms and decides whether supplementary Cases are required.
   - Ingest **only** `VALIDATED` Benchmark and Production Batch outcomes into `/research-wiki` per ADR-0004.

4. **Stage W3 — Fluid Journal Publication & Audits**
   - Run `/cfd-paper-write` with optional `Style Corpus` (writer-side only) targeting `pof` (AIP `revtex4-2`) or `elsevier` (`elsarticle`), followed by full claim, citation, and forensic audits.

5. **Daily Reporting Cadence**
   - At the end of each workday or milestone, invoke `/daily-report` to emit the strict 1-page 16:9 PDF, editable PPTX, and 3–5 sentence WeChat summary.

## Hard Rules

- Never bypass Human Gate 1 or Human Gate 2, even if `AUTO_PROCEED=true` is passed.
- Never allow an `Attempt` or `Case` with `scientific_status != PASS` into W2 mechanism claims, W3 figures, or `research-wiki/experiments/`.
- Resolve `$ARIS_REPO` through the canonical chain (`$ARIS_REPO` → `.aris/installed-skills.txt` → `$HOME/.aris/repo`); never hardcode machine-local paths.
