# Codex CLI Executor with Pluggable Cross-Family Reviewer for Remote Portability

Status: accepted

We standardize on Codex CLI (`skills-codex/`) as the cross-platform primary executor and route cross-family independent review through ARIS's `.aris/reviewer.json` contract—defaulting to local `antigravity-exec` (`agy`) during desktop development and switching cleanly to HTTP API reviewers (`gemini-review` direct API or `llm-chat` via local `.env` secrets) on headless remote machines—while excluding Claude Code.

## Considered Options

- **Claude Code + Codex MCP (ARIS default)**: rejected due to account-ban risk noted by the advisor and absence of Claude Code in the target environment.
- **Antigravity Desktop + `codex-exec` MCP**: viable locally, but heavier to migrate onto headless Linux servers and remote workstations.
- **Single-family Codex self-review**: zero bridge overhead, but forfeits ARIS's core adversarial blind-spot detection and limits review acceptance to `provisional`.

## Consequences

- All CFD skills and helper scripts must maintain Codex-mirror parity, avoid GUI/IDE assumptions, and keep API credentials strictly in untracked environment files rather than repository state.
- Silent fallback from a configured cross-family reviewer to same-family Codex self-review is prohibited unless explicitly requested as `provisional`.
