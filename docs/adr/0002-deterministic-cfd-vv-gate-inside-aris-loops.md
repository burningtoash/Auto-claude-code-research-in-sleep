# Deterministic CFD Verification Gates Inside ARIS Reflection Loops

Status: accepted

We adopt a hybrid "soft ends, hard middle" control architecture: upstream literature/ideation (W1) and downstream mechanism critique/writing (W2–W3) retain ARIS's autonomous multi-round reflection loops, while the CFD simulation and V&V layer (W1.5) is governed by immutable deterministic scripts, self-contained solver environments (WaterLily `v1.13+`), read-only Benchmarks, and six-stage Verification Gates (`G0–G5`) decoupled from runtime budgets.

## Considered Options

- **Pure Markdown ARIS skills + post-hoc audit**: stays closest to upstream ARIS's zero-code philosophy, but prompt rules alone cannot stop an autonomous agent from quietly relaxing convergence tolerances, mixing `Float32`/`Float64` precision, or leaking unvalidated runs into figures and prose.
- **Rigid top-to-bottom state machine**: maximizes determinism across all phases, but destroys ARIS's strengths in iterative literature synthesis, cross-model debate, and self-correcting manuscript refinement.

## Consequences

- Unvalidated or failed Attempts are mechanically blocked from entering Production Batches, publication figures, or manuscript claims; wall-clock timeouts are classified as resource events rather than scientific failures.
- Mandatory human checkpoints are enforced at two high-leverage boundaries: before locking a Study's hypothesis/Case matrix (end of W1) and before releasing a frozen Numerical Protocol into a Production Batch or remote cluster run (end of W1.5).
