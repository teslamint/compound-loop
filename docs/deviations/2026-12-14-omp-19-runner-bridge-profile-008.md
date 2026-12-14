---
schema: deviation/v1
title: The omp 19.x runner has no tool-bridge anchor, so the bridge check becomes version-pinned
date: 2026-12-14
status: accepted
---

# The omp 19.x runner has no tool-bridge anchor, so the bridge check becomes version-pinned

## Original contract

Plan `docs/plans/2026-09-22-001-feat-reproducible-evidence-plan.md`, lines 497-502, binds `step_omp_event` to the version-pinned runner:

- "Let the pinned runner's `_tool_binding_state(user_ns)` initialize its lazy anchor; require its intact result and never write that anchor directly."
- "Require `__omp_prelude_loaded__ is True` and identity agreement with the runner-owned `_TRUSTED_TOOL_BRIDGE['bridge']`."
- "There is no public authenticated context getter; a different OMP version requires a new supported profile."

The check was measured on omp 18.3.0 (commit `c661edf`).

## Discovered contradiction

On omp 19.6.0, observed in a live Eval kernel on 2026-12-14:

- The runner module has no `_tool_binding_state` and no `_TRUSTED_TOOL_BRIDGE`.
- `tool` has no `__omp_tool_bridge__` attribute.
- `tool`, `agent`, and `_ToolProxy` are defined by an ordinary cell (`<cell-2>`) in the user namespace.
- The runner dispatches worker tool calls from `user_ns["__omp_tools__"]`, and `tool(fn, name=..., description=...)` writes that registry.

So `resolve_omp_bridge` refused every 19.6.0 kernel with `native-runtime-unavailable: the runner reports the tool binding is not intact`. Every bound OMP review was blocked. The release-loop run `gate-justification-and-host-portability` stopped at `unit:U1:1` with 0 provider launches spent.

## Resolution

This adds the "new supported profile" that the plan requires for a different OMP version:

- `resolve_omp_bridge(version, main=None)` takes the pinned `compound-loop-native.ompversion`. `step_omp_event` now loads the profile before it resolves the bridge.
- `omp/18.x.y` keeps the original anchor and gate check unchanged.
- `omp/19.x.y` runs a registry probe. The probe registers one throwaway tool through `tool`. The entry must land in `__omp_tools__` with that function, and `tool.undefine` must remove it. A missing registry is refused before registration. Any other failure refuses with `native-runtime-unavailable`, and the probe entry is removed.
- Every other version string is refused by name.
- The pin selects the check, never the runner. An 18.x pin on a runner without the anchor is refused. A 19.x pin on an anchored runner still runs the probe.
- `tests/conformance/reproducible-evidence/recordings/omp.json` is re-recorded on 19.6.0 with the repository recorder. The only surface change is `agent(..., model=None)`. The handle members are unchanged.

## Observable behavior

- With a 19.x pin, `step_omp_event` now dispatches on a 19.x kernel where it was refused before.
- The guarantee is weaker than on 18.x. On 18.x, the runner owns the anchor that `tool` is compared against. On 19.x, the prelude and `__omp_tools__` live in the user namespace. The probe therefore detects a mis-bound `tool`, but code in the same namespace could fake it.
- The plan already scopes this check to "binding mistakes, not hostile same-process code" under the trusted-orchestrator assumption. The 19.x check stays within that scope.

## Necessity

Without a 19.x profile, no bound OMP review can run on the current omp release. The plan names a new supported profile as the remedy for a version change.

## Safety and consent boundaries

- No provider launch, approval, or custody rule changes.
- The 18.x checks are unchanged. They now run only under an 18.x pin, and `step_omp_event` loads the profile before it resolves the bridge.
- An unknown version still fails closed.

## Verification changes

- `native-omp.test.py` adds 19.x fixtures (`FakeRunner19`, `FakeRegistryProxy`) and these cases:
  - 19.x resolves;
  - a tool that does not register is refused;
  - a probe left behind, or an `undefine` that raises, is refused and the probe is removed;
  - a missing registry is refused before any registration;
  - a missing prelude is refused;
  - an 18.x pin on an anchorless runner is refused;
  - a 19.x pin on an anchored runner is refused;
  - an unmeasured pinned version is refused;
  - the step passes the pinned version.
- 11 guard mutants, run on temporary copies of the tree, were all killed.
- In a live 19.6.0 kernel:
  - a 19.6.0 pin resolves the real bridge, and the tool registry is unchanged afterwards;
  - a shadow `tool` that does not register is refused;
  - an 18.3.0 pin is refused.

## Traceability

- User direction, 2026-12-14: "Fix the OMP bridge first, then continue the reviews." That direction authorizes the fix. It does not by itself accept the weaker 19.x guarantee, so the PR presents that decision to the user before merge.
- Blocked ledger line: run `gate-justification-and-host-portability`, `blocked_reason: native-runtime-unavailable`.
