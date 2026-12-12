# compound-loop

Engineering lifecycle skills with identical contracts, gates, and safety invariants in Claude Code and Codex.

compound-loop merges three lineages into one curated skill set:

- **superpowers** — process discipline (brainstorming, plans, TDD, systematic debugging, verification)
- **compound-engineering** — review pipeline rigor and knowledge compounding (persona lanes, confidence gating, docs/solutions)
- **release-loop** — a six-phase orchestrated lifecycle (Design → Plan → Implement → Review → Ship → Retro) with file-based state

Read [PRINCIPLES.md](PRINCIPLES.md) first — it is the charter every skill enforces. Accumulated learnings from past work live in [docs/solutions/](docs/solutions/), and [CONCEPTS.md](CONCEPTS.md) defines this repo's shared vocabulary — both are worth a look before working in an area they cover.

## Skills

| Skill | Role |
|---|---|
| `release-loop` | Orchestrates the six phases end to end; each phase invokes the standalone skill below |
| `release` | Owns the local versioned-release ceremony: artifact-derived CHANGELOG, synchronized manifests, USER-gated annotated tag |
| `designing` | Requirements exploration with scope tiering, rigor-gap probes, and mandatory measurable success criteria |
| `planning` | Implementation plans with stable unit IDs, per-unit test scenarios, and a risk-scored deepening pass |
| `implementing` | Plan execution with file-based handoffs, parallel-safety checks, and graceful degradation |
| `tdd` | Red-green-refactor discipline (Iron Law: no production code without a failing test) |
| `debugging` | Root-cause investigation with causal-chain gate and prediction discipline |
| `worktree-isolation` | Isolated workspaces: native tool → git worktree → work in place |
| `reviewing` | Lane-contract multi-perspective review with confidence gating and a machine-readable JSON mode |
| `shipping` | Verification gate, commit/PR protocol, CI watch loop, review-feedback resolution, merge gate |
| `retrospective` | Measured-vs-declared success comparison, carry-forward tracking, lessons |
| `compound` | Capture solved problems into `docs/solutions/` and maintain CONCEPTS.md vocabulary |
| `compound-refresh` | Periodic audit of accumulated knowledge docs (keep/update/consolidate/replace/delete) |

## Install

### Claude Code

```bash
/plugin marketplace add <path-or-repo>
/plugin install compound-loop
```

### Codex

User-level skill discovery root is `~/.agents/skills/` (current official docs; verify with your Codex version — legacy setups used `~/.codex/skills/`):

```bash
for s in skills/*/; do ln -s "$(pwd)/$s" ~/.agents/skills/"$(basename "$s")"; done
```

Skills are invoked as `/name` in Claude Code and `$name` in Codex.

## Cross-harness contracts

- Skills communicate through files, never through harness-specific channels: review findings as JSON artifacts (`mode:agent`), knowledge capture with terminal signal strings (`mode:headless`), loop state in `.release-loop/progress.md`.
- Every parallel dispatch degrades: native parallel subagents → sequential passes → single-call fallback.
- When installed, `ai-orchestration-phase` is an optional fresh-context dispatch tier. It exchanges path-and-digest request/result envelopes; the run's selected `progress_path` remains lifecycle authority and ordinary dispatch remains the correctness fallback.
- Plan documents follow a single schema (frontmatter + stable U-IDs + categorized test scenarios) shared by `planning`, `implementing`, and `reviewing`. See `schemas/`.

## Replay evidence

Use these profiles and commands for approval-bearing replay. See the [replay evidence schema](skills/reviewing/schemas/replay-evidence.md) for the full contract.

### Bootstrap

Store each profile in the repository's local Git config with `git config --local <section>.<key> <value>`. Loaders reject unknown keys.

- `compound-loop-replay.*` ([loader](skills/implementing/scripts/evidence_runner.py)): Podman keys are `podmanimage`, `podmanexecutable`, `podmansha256`, `podmanversion`, `podmanhostidentity`, and `podmanmachineidentity`. Docker keys are `dockercontext`, `dockerendpoint`, `dockerimage`, `dockerexecutable`, `dockersha256`, and `dockerdaemonid`.
- Both engine executables must use absolute real paths and matching SHA-256 values. Both image keys require full `sha256:` IDs. Podman also pins its version, host identity, and machine identity. Docker pins its context, local Unix endpoint, and daemon ID.
- `evidence_runner.observed_profile(<docker context>)` returns this host's current engine pins, except the image IDs. Record its values once; later replays compare the host against them.
- `compound-loop-native.*` ([loader](skills/implementing/scripts/evidence_observer.py)): OMP uses `ompexecutable` and `ompversion`. Claude uses `claudeexecutable`, `claudeversion`, `claudesha256`, and `formdirectory`. Codex uses `codexexecutable`, `codexversion`, `codexsha256`, and `formdirectory`.
- Claude and Codex executables require absolute real paths and matching SHA-256 values. All native profiles pin their client version.
- `compound-loop-evidence.*` ([loader](skills/implementing/scripts/evidence_store.py)) accepts `bundleroot`, `retentionowner`, `supportlifetimedays`, and optional `remote`.
- `bundleroot` must be an existing absolute directory outside the worktree and temporary roots. `supportlifetimedays` must be positive. `remote` must name a configured Git remote.

### Replay and review events

- [`replay-evidence.py`](skills/implementing/scripts/replay-evidence.py) supports `validate`, `run`, `archive`, `restore`, and `verify`.
- `validate`, `run`, and `archive` take `--repo`, `--progress-path`, and `--manifest`. `run` also takes `--engine podman` or `--engine docker`.
- `restore` takes `--repo`, `--generation`, and `--destination`; `--bundle` is optional. `verify` takes `--repo`, `--progress-path`, `--manifest`, and `--restored`.
- `verify` returns `accepted`, `blocked`, or `historical-uncertified`. Only `accepted` advances a consumer; the other states exit nonzero.
- Common engine diagnostics include `engine-profile-invalid`, `engine-identity-mismatch`, `engine-endpoint-not-local`, and `engine-image-mismatch`.
- Other common diagnostics include `native-runtime-unavailable`, `custody-profile-invalid`, `custody-unproved`, `replay-outcome-mismatch`, and `replay-predicate-failed`.
- Approval and restore diagnostics include `approval-required`, `approval-review-unobserved`, `authority-unobserved`, `restore-target-occupied`, and `restore-target-foreign`.
- [`review-event-integrity.py`](skills/implementing/scripts/review-event-integrity.py) manages events with `allocate`, `bind-manifest`, `dispatch`, and `complete`.
- Approval operations are `issue-approval`, `present-approval`, `reserve-answer`, `consume-answer`, and `cancel-approval`.
- `verify-re-review`, `defer`, `set-gate`, `verify-gate`, and `approve-plan` resolve findings and acceptance.

### Retrieval and consent

- [`evidence_store.py`](skills/implementing/scripts/evidence_store.py) `export` writes a bundle. `restore` restores a generation. `discard-restore` removes only a destination covered by its restore claim.
- `prepare-push` and `prepare-fetch` create transfer packets; neither command performs network transfer.
- `verify-remote` always blocks with `remote-consent-required` before it contacts a remote, because no native path records first-hand USER consent for `git ls-remote` yet. Use an exported bundle for durable custody.
- Actual outward push or fetch requires separate first-hand USER consent. Provider calls require separate first-hand USER consent.
- Human approval counts only for the USER's first-hand answer through a native surface. Each surface shows the review body verbatim and its SHA-256 before the request.
- Container engines, kernels, repository custody, and orchestrator identity sources are trusted prerequisites.
- The certification claim does not cover a hostile process running as the same OS account or one that directly replaces trust state.

## Python compatibility gate

The supported interpreter boundary is declared once in
[`schemas/python-support.json`](schemas/python-support.json). Maintainers can run
`bash scripts/test-python-compatibility.sh all` for the operational gate or
`bash scripts/test-python-compatibility.sh fixtures` for its disposable fixture
suite. The gate fails closed when either endpoint is unavailable or does not
match the declared implementation and minor version. When command discovery is
not suitable, `PYTHON_OLDEST` and `PYTHON_NEWEST` accept absolute interpreter
paths.

The registry in `scripts/test-python-compatibility.sh` has two explicit classes:
committed Python entry points and Python generated for later execution. Add new
artifacts to that registry rather than copying endpoint policy into another
file. Direct heredocs that execute immediately remain outside this boundary.
