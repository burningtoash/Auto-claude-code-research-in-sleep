---
name: cfd-case-plan
description: "Transform CFD literature gaps into falsifiable fluid-mechanics hypotheses, read-only Benchmark bindings, dimensionless parameter envelopes, and a clean Case matrix prior to Human Gate 1."
argument-hint: "[study-scope-or-lit-review-path]"
allowed-tools: Bash(*), Read, Write, Edit, Glob, Grep, Skill
---

# CFD Hypothesis & Case Matrix Planning (Pre-Gate 1)

Read `../shared-references/cfd-vv-contract.md` and `../shared-references/reviewer-backends.md` before starting.

Input: **$ARGUMENTS**

## Workflow

1. **Ideation & Novelty Check**
   - When starting a fresh research direction, invoke `/idea-creator` grounded in `literature/CFD_LIT_REVIEW.md` and `research-wiki/query_pack.md`.
   - Verify novelty via `/novelty-check` and refine the selected hypothesis via `/research-refine`.
   - Request an independent critique via `/research-review` before freezing the Study plan.

2. **Declare Falsifiable Physical Hypotheses (`hypothesis.md`)**
   - State concrete physical predictions, competing explanations, and explicit falsification criteria.
   - Declare exact dimensionless definitions (characteristic length $D$, inflow $U_\infty$, $Re = U_\infty D / \nu$, $C_D$, $C_L$, $St$) and the **2D physical applicability envelope** (e.g., flag $Re_c \approx 188.5$ Mode A onset for a fixed circular cylinder).

3. **Bind Read-Only `Benchmark` & `Physics Template`**
   - Select the immutable `Benchmark` directory (default `cfd/benchmarks/B1_fixed_cylinder_Re100` for 2D fixed cylinder) and the locked `Physics Template` (`cfd/templates/waterlily_2d_fixed.jl`).
   - Declare the planned `G3` verification sequence: coarse/medium/fine mesh resolutions (same `Compute Backend` and precision), timestep cap sensitivity, domain blockage check, and Poisson tolerance check.

4. **Generate `case_matrix.csv`**
   - Columns: `case_id,geometry,reynolds_number,t_end,wall_clock_budget_seconds,role`.
   - Separate verification `Benchmark` Cases from formal `Production Batch` Cases.

5. **STOP AT HUMAN GATE 1**
   - Present `hypothesis.md`, `case_matrix.csv`, chosen `Benchmark`, and compute budget estimate to the user.
   - Do **not** start large verification sweeps or batch runs until the user explicitly approves.
