---
name: cfd-vv-loop
description: "W1.5 Deterministic CFD Verification & Validation engine: executes locked WaterLily v1.13+ Physics Template, runs G0-G5 Verification Gates, freezes Numerical Protocol, and stops at Human Gate 2."
argument-hint: "[benchmark-id] [--backend cpu|cuda] [--precision Float64|Float32]"
allowed-tools: Bash(*), Read, Write, Edit, Glob, Grep, Skill
---

# CFD Verification & Validation Loop (W1.5 Hard Middle)

Read `../shared-references/cfd-vv-contract.md` and `../shared-references/compute-env-contract.md` before starting.

Arguments: **$ARGUMENTS**

## Canonical Resolver (Policy A — Load-Bearing Gate)

Resolve `$ARIS_REPO` from env, `.aris/installed-skills.txt`, or `$HOME/.aris/repo`. If `$ARIS_REPO/cfd/engine/verifiers.py` is unresolved, **ABORT** — never hand-evaluate G0–G5 in prose.

## Workflow

1. **Environment & Template Pre-Flight**
   - Run `python "$ARIS_REPO/cfd/scripts/bootstrap.py" --check-only --study-dir .` to confirm locked `WaterLily v1.13+`, Python packages, and backend readiness.
   - Run `julia --project="$ARIS_REPO/cfd/env/julia" --startup-file=no "$ARIS_REPO/cfd/templates/waterlily_2d_fixed.jl" --selftest`.
   - If a Julia/CUDA/package error occurs, diagnose via `/web-debug-search` before retrying; never retry deterministic errors blindly.

2. **Execute Ordered Verification Sequence (No Mixing)**
   - Generate immutable `case.json` files for coarse → medium → fine resolutions (plus timestep, domain, and tolerance checks) sharing the **exact same** `backend` (`cpu` or `cuda`) and `precision` (`Float64` or `Float32`).
   - Run each `Attempt` via the locked `Physics Template` into `vv/attempts/<name>/`.
   - Evaluate every `Attempt` deterministically:
     ```bash
     PYTHONPATH="$ARIS_REPO" python "$ARIS_REPO/cfd/engine/verifiers.py" attempt \
       vv/attempts/<name> --benchmark "$ARIS_REPO/cfd/benchmarks/B1_fixed_cylinder_Re100"
     ```

3. **Failure Classification (Zero-Tolerance Referee)**
   - If `G0` fails (wrong diameter, `F_total != F_p + F_v`, Re > 2D ceiling): halt immediately, retry 0 times, log root cause in `findings.md`.
   - If `G1` reports `TIMEOUT` / `OVER_BUDGET`: classify as a resource budget event (NOT scientific failure), adjust wall-clock budget or backend, and re-run cleanly.
   - If `G2` fails (insufficient cycles or drift): extend `t_end` cleanly without altering benchmark thresholds.
   - If `G3` or `G4` fails: inspect mesh resolution, blockage ratio, or solver tolerance honestly; **NEVER** edit `reference.json` or `verifiers.py` to force `PASS`.

4. **Freeze `Numerical Protocol` (G5) & STOP AT HUMAN GATE 2**
   - Run:
     ```bash
     PYTHONPATH="$ARIS_REPO" python "$ARIS_REPO/cfd/engine/verifiers.py" freeze \
       --attempts vv/attempts/coarse vv/attempts/medium vv/attempts/fine \
       --dt-pair vv/attempts/medium vv/attempts/dt_half \
       --domain-pair vv/attempts/medium vv/attempts/domain_large \
       --tol-pair vv/attempts/medium vv/attempts/tol_tight \
       --benchmark "$ARIS_REPO/cfd/benchmarks/B1_fixed_cylinder_Re100" \
       --out vv/approved_numerical_protocol.json
     ```
   - Notice `human_release_approved` is strictly `false` by default.
   - Report the full `G0–G5` table, GCI diagnostics, `protocol_sha256`, hardware/precision used, and per-Case wall-clock estimate to the user.
   - **STOP** and wait for explicit human authorization before enabling `--approve-human-gate-2` and calling `/cfd-batch-run`.
