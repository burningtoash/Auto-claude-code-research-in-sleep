---
name: cfd-batch-run
description: "Fail-closed, resumable Production Batch runner for CFD Cases across local-cpu, local-cuda, remote-ssh, and SLURM/PBS HPC clusters with L0-L4 tiered storage hygiene."
argument-hint: "[case_matrix.csv] [--export-hpc slurm|pbs]"
allowed-tools: Bash(*), Read, Write, Edit, Glob, Grep
---

# CFD Production Batch Execution & Remote Dispatch

Read `../shared-references/cfd-vv-contract.md` and `../shared-references/compute-env-contract.md` before starting.

Arguments: **$ARGUMENTS**

## Pre-Flight Gate (Fail-Closed — ADR-0002)

Resolve `$ARIS_REPO` via env, `.aris/installed-skills.txt`, or `$HOME/.aris/repo`.

Run the deterministic batch release check FIRST:
```bash
PYTHONPATH="$ARIS_REPO" python "$ARIS_REPO/cfd/engine/verifiers.py" check-batch-gate vv/approved_numerical_protocol.json \
  --benchmark "$ARIS_REPO/cfd/benchmarks/B1_fixed_cylinder_Re100"
```
If exit code != 0 (missing protocol, SHA-256 tamper mismatch, `scientific_status != PASS`, or `human_release_approved == false`), **STOP immediately**. Never override or bypass this gate.

## Local / Direct Workstation Execution

```bash
PYTHONPATH="$ARIS_REPO" python "$ARIS_REPO/cfd/engine/batch.py" . \
  --protocol vv/approved_numerical_protocol.json \
  --benchmark "$ARIS_REPO/cfd/benchmarks/B1_fixed_cylinder_Re100" \
  --matrix case_matrix.csv
```

- Already-completed valid `Case`s are skipped automatically (crash-safe idempotent resume).
- Deterministic numerical failures (`FAILED_NUMERICAL`) retry **0 times** and are logged to `findings.md`.
- `study_state.json` is atomically rebuilt from disk artifacts after every `Case`.

## Remote SSH & Air-Gapped HPC Cluster Dispatch

- **Direct remote workstation (`remote-ssh`)**: use `cfd/engine/backends.py` (`RemoteSshBackend`) which runs detached `nohup` with PID + `exit_code.txt` sentinels (zero `screen` dependency) and fetches only `L0`/`L1` (and selected `L2`) artifacts.
- **800–900 core Linux CPU cluster (`hpc-scheduler`)**:
  1. Package and cold-start-verify the offline Julia depot on a compatible node via `python "$ARIS_REPO/cfd/scripts/bundle_offline_julia.py" --stage-dir <tmp> --output julia_offline_depot.tar.gz`.
  2. Export the SLURM or PBS job-array bundle:
     ```bash
     PYTHONPATH="$ARIS_REPO" python "$ARIS_REPO/cfd/engine/batch.py" . \
       --protocol vv/approved_numerical_protocol.json \
       --benchmark "$ARIS_REPO/cfd/benchmarks/B1_fixed_cylinder_Re100" \
       --matrix case_matrix.csv --export-hpc slurm
     ```
  3. Confirm `OPENBLAS_NUM_THREADS=1`, `OMP_NUM_THREADS=1`, `JULIA_PKG_OFFLINE=true`, and node-local scratch staging before submitting.
- **Storage discipline**: Keep `L0` in Git, sync `L1`/`L2` via `rsync`/`scp`, and NEVER commit `L3`/`L4` heavy flowfields or checkpoints.
