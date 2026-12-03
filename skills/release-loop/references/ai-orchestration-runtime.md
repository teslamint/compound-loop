# AI Orchestration Runtime

`ai-orchestration-phase` is an optional fresh-context dispatch tier. Its absence never reduces correctness or phase coverage (`enforces: P9`). The selected `progress.md` remains lifecycle authority; the runtime result is only a temporary phase artifact until the packaged publisher accepts it.

The runtime currently accepts path-only execution through the `codex` CLI. It
does not inline skill or artifact bodies. Create a request under the selected
`<artifact_root>/.tmp/` with this closed shape:

```json
{
  "schema": "compound-loop-phase-request/v1",
  "phase": "review",
  "progress_path": ".release-loop/runs/<feature>/progress.md",
  "skill_path": "skills/reviewing/SKILL.md",
  "arguments": [
    "mode:agent",
    "base:<full-git-object-id>",
    "plan:docs/plans/<plan>.md"
  ],
  "artifacts": [
    {
      "role": "approved-plan",
      "path": "docs/plans/<plan>.md",
      "sha256": "<64 lowercase hex>",
      "bytes": 123
    }
  ],
  "result_path": ".release-loop/runs/<feature>/.tmp/review-result.json"
}
```

The progress, artifact, and result paths are repository-relative. `skill_path`
is relative to the trusted plugin root passed separately by the orchestrator.
`arguments` contains only the bounded native invocation tokens selected by the
orchestrator; Review dispatches that must not apply fixes use `mode:agent`.
Before invoking the runtime, hash each artifact from current bytes and record
its byte length. Use the phase's actual skill and only inputs that phase needs.
Then run:

```text
ai-orchestration-phase <request-path> --repo . --skill-root "$release_loop_skill_root/../.." --model codex --timeout-seconds 900
```

The runtime pins an ephemeral Codex `workspace-write` sandbox with approval
prompts disabled rather than inheriting machine-local execution settings. It
rejects absolute paths, parent traversal, symlinks, unsafe invocation arguments,
missing or changed inputs, non-temporary result paths, and pre-existing results
before a model call. It returns one bounded
`compound-loop-phase-result/v1` object. The model's final response follows the
invoked skill's native exit contract; the deterministic runner creates the
transport object only after the provider process exits. Verify the transport
status and native phase artifacts, then publish the temporary transport result
with the invocation packet's packaged publisher.

If the provider exits after native phase state was written but before the
transport result exists, inspect the selected ledger before degrading. Resume a
started review under the same event ID and result path; accept a complete native
event only after its immutable artifact validates. Compensate a pending
publisher transaction with `run-artifact-integrity.py compensate` before
redispatch. Never allocate a replacement event for a partial attempt.

A missing binary, rejected request, provider failure, malformed result, or
absent result degrades to the ordinary dispatch tier; it never marks the phase
complete by itself. Record runtime canary failure separately from the lifecycle
outcome, and never retry a cost-bounded live canary automatically.
