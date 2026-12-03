---
module: shipping
date: "2026-12-03"
problem_type: workflow_issue
component: external-review-ledger
severity: medium
symptoms:
  - "a spec success criterion requires four fields on a ledger line and matches zero lines at retro although the gate visibly ran"
  - "some lines for one record kind come from a script and the rest are transcribed by hand from a skill's template"
  - "hand-transcribed lines vary in which optional-looking fields they omit, and no check notices"
applies_when:
  - "a spec or gate criterion asserts the shape of a durable ledger or log line"
  - "one record kind gains a second writer, so a template in skill prose coexists with a script that serializes its own subset"
  - "adding or reviewing an observational success criterion whose measurement is a grep or regex over a run artifact"
  - "writing a feature whose new script governs the same release loop that ships it"
root_cause: the routine that computes a record's values differed from the routines that serialize it, so the record grammar stayed advisory for agent-written lines
resolution_type: design_constraint
related_components:
  - releasing
  - retrospective
  - designing
tags:
  - ledger-lines
  - single-writer
  - template-drift
  - success-criteria
  - external-review
  - observability
---

# A Shared Ledger Grammar Needs One Serializer, Not Transcribed Templates

## Context

Shipping's external-review gate stores every evaluation as a
`ship: external-review —` line in the release loop's progress ledger. During the
review-fallback-and-probe-gates cycle that introduced the gate, the same line
grammar grew two writers:

- The shipping state script serializes the `decision=wait` case itself in its
  `append_wait_entry` helper, deriving `bucket=`, `attempts=`, and `pr_head=`
  from its own inputs.
- Every non-`wait` decision — `satisfied`, `fired`, `waived`, `blocked`,
  `stopped`, `local-fallback`, `stale` — is specified only as a template in the
  **Durable record** paragraph of `skills/shipping/SKILL.md`, which directs the
  orchestrating agent to write the line into `progress_path`.

Because the deciding script only knew the `wait` branch, the loop never called a
routine capable of emitting the other lines. Instead the orchestrator composed
them by hand from the template. The ledger received a line with
`status=SUCCESS; bucket=pass; decision=satisfied` that nonetheless omitted
`attempts=` and `pr_head=`, and later another external-review line with neither
`bucket=` nor `decision=` at all. Neither omission broke the run.

The spec anticipated reliance on that line. Its tenth success criterion said
whatever decision the loop's own gate reached, the Log line must carry `bucket=`,
`attempts=`, `pr_head=`, and `decision=`, measured by:

```text
rg 'ship: external-review — .*bucket=.*attempts=.*pr_head=.*decision=' <progress_path>
```

It counted on a faithful template copy. At retro the expression matched zero
lines: the lone apparent witness had rearranged the template's promises rather
than honored them. No script inspected the shape of agent-written ledger lines;
existing tests synthesized their own well-formed fixture lines, so the drift sat
inside a hole surrounded by green checks.

## Guidance

Treat the format of a durability-critical record as owned by whichever routine
computes its contents — not jointly negotiated between that routine and prose.

1. **Make illegal shapes unrepresentable where the value originates.** Put the
   serializer next to the calculation that chooses the decision, and route every
   decision through it. A function that already possesses `reviews`, `threads`,
   `status`, `bucket`, `pr_head`, and the decision is the only reasonable place
   to guarantee their joint appearance. Splitting the record across "cases the
   script wins" and "cases the agent reproduces" guarantees eventual skew: the
   unwatched subset decays toward convenience, one forgotten field at a time.

2. **Give interactive exceptions a narrow door, not a pen.** Waivers legitimately
   involve a user answering a question, so refusing all agent involvement may be
   unrealistic. Have the interaction collect only the irreducible inputs
   (`waived_by`, `accepted_risk`, `reason`) and pass them to the same emitter, or
   restrict manual insertion to substituting values into a fixed scaffold the
   script generates. Degrees of textual freedom translate one-for-one into ways
   the record can lie.

3. **Enforce the grammar over the population, not samples.** Where centralized
   emission is impractical, pair it with a sweep that reads every matching line
   in the artifact and fails on missing keys, unexpected orders, or unrecognized
   decision values. Fixture-built happy lines prove only that the printer can
   spell; a population validator is what detects transcription decay. Wire that
   sweep into the earliest affordable gate (a test invoking it on the run
   artifact, or the commit gate) so correction precedes archival.

4. **Distrust "positive witness" criteria that reward mimicry.** A criterion of
   the form "at least one line exhibits the full field set" invites crafting one
   exemplary line and forgetting the rest. Either strengthen it to quantify over
   all lines of that kind (possibly excluding documented historical exemptions),
   or couple it to the emitter so compliance is causal. When the criterion
   observes infrastructure built during the same iteration, run the finished
   machinery on that very iteration's Ship before ruling; a retrospectively
   assembled demo is not the loop exercising its own gate.

Balance: converting every conversational pause into script-mediated logging can
fight established flows — notably where review events themselves resist
mid-flight repair — so occasionally the pragmatic floor is (3). Whichever layers
you buy, recognize that prose-plus-best-effort lies beneath all of them.

## Why This Matters

An auditable gate quietly became unauditable while wearing a success metric.
Fields erased by handwriting were not decorative: `attempts=` drives the bounded
re-fetch count on resume, and `pr_head=` establishes whether the evaluated
review corresponds to the current head. Dropping them harms future automated
interpretation much more than it hurts a casual human skim — exactly the inverse
of what convenient shorthand assumes. Worse, the discrepancy survived until
retrospection because the only observers of ledger shape were optimistic
regular expressions pointed at fixtures the implementer wrote personally.

Centralization converts an editorial norm into a computational impossibility.
Once the calculating branch also spells, a new decision cannot forget a field
unless someone deliberately expands the union; conversely, expanding a template
cannot silently obligate strangers whom no mechanism informs. This is the same
economy the repo already trusts for immutable evidence records: the actor that
knows the observation should mint its permanent representation.

## When to Apply

- Declaring a spec success criterion expressed as a grep/regex over ledger, log,
  or progress-file lines.
- Introducing any additional producer for a record kind whose other producer is
  a script — or noticing a template directing agents to imitate a machine.
- Changing the grammar of a gate record; enumerate its writers before deciding
  where the schema lives.
- Performing a retro measurement whose expected witnesses disappear, especially
  when nearby criteria nevertheless pass.
- Reviewing proposals that lean on "copy this template exactly" as the
  enforcement story for a field set later queried structurally.

## Examples

**Observed drift.** Two authors disagreed on emphasis, not substance. Automated
`wait` emissions carried the complete tuple (including attempt tally and head);
the decisive `satisfied` record arrived abbreviated — no attempt tally, no head
identifier. Because only the `wait` path lived inside code, no amount of
diligence directed at that code improved the other path.

**Corrective contour.** Serve both halves of the gate through the same impure
appending seam, while the classifier stays pure: alongside the `wait` append, let
the commanding layer delegate terminal decisions — plus interactive attributes
such as waiver justification — to one shared builder that writes the full line.
Alternatively, add a `ledger-shape` subcommand — or a test-only equivalent — that walks
`progress_path`, isolates `ship: external-review —` entries, and rejects any whose
named decision class lacks the fields its class specifies. Until one exists, the
reassurance offered by the tempting regex is illusory whenever a person types the
line.

Contrast with the healthy analogue: the wait branch demonstrates that putting
derivation and formatting under one roof simultaneously solves counting,
staleness, and formatting. Uniform treatment simply extends that demonstrated
property to decisions that terminate the gate.

Adjacent accounts worth revisiting if broadening the safeguard:
`synthetic-review-result-manual-ledger-overwrite.md` forbids repairing review
events by hand where packaged operations exist, and
`structural-check-without-execution-evidence.md` explains why prose-only
guarantees resemble absences. Neither substitutes for this one: their remedies
presuppose that a sanctioned writer can express the required record, which is
precisely what the split-writer arrangement withheld.
