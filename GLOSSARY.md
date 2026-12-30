# ARIS-CFD Research Workflow

A domain adaptation of ARIS for computational fluid dynamics (CFD) and fluid-structure interaction (FSI) research, combining iterative research workflows with strict numerical verification and cross-machine portability.

## Language

### Research & Verification

**Study**:
A complete research project centered on a single scientific question and physical configuration, corresponding to one independent workspace and one target paper.
_Avoid_: Project, Topic, Experiment

**Benchmark**:
A read-only literature reference with explicit citation, geometry, blockage ratio, boundary definitions, and error tolerances used to validate solver trustworthiness; agents must never modify it.
_Avoid_: Ground Truth, Baseline, Reference

**Verification Gate**:
A staged scientific admissibility checkpoint enforced deterministically to determine whether simulation outputs are trustworthy enough to advance.
_Avoid_: Check, Review, Sanity Test

**Numerical Protocol**:
A frozen snapshot of discretization, solver version, precision, compute backend, domain, boundary conditions, time-stepping, solver tolerances, and statistical sampling rules locked after passing all Verification Gates; changing any core parameter invalidates it and requires re-verification.
_Avoid_: Locked Mesh, Config, Hyperparameters

### Execution & Production

**Case**:
A single physical simulation problem uniquely defined by a set of physical control parameters (such as Reynolds number, spacing ratio, or reduced velocity) under a frozen Numerical Protocol.
_Avoid_: Experiment, Job, Sample

**Attempt**:
One concrete execution of a solver process for a Case or verification mesh, which may succeed, crash, time out, or resume; a Case may have multiple Attempts, but at most one is marked valid.
_Avoid_: Run, Trial, Iteration

**Production Batch**:
A resumable batch of formal Cases launched only after a Numerical Protocol is frozen and approved for release.
_Avoid_: Sweep, Queue, Experiment

**Compute Backend**:
An execution target where solver Attempts run—such as a local CPU, local GPU, direct remote host, or cluster job scheduler—tracked explicitly so mixed-backend results are never conflated.
_Avoid_: Server, Cluster, Environment

**Physics Template**:
A locked, solver-specific implementation of one canonical flow class (such as a 2D fixed bluff body or 1-DOF vortex-induced vibration) parameterized solely by Case inputs.
_Avoid_: Script, Solver Code, Run File

### Publication & Style

**Style Corpus**:
A curated collection of fluid-mechanics exemplar papers and their extracted structural and figure conventions, readable only during drafting and plotting and never exposed to reviewers or auditors.
_Avoid_: Template, Ref Paper
