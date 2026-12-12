# Invariant Review — Issue 37 Integration

Reviewer output preserved verbatim below. Source: agent ReplayInvariantReview.

{
  "findings": [
    {
      "title": "Derive required reviewer class from the source plan",
      "body": "The Issue 37 manifest carries `required reviewer class`, but the author also supplies that manifest. The cheapest bundle can keep the plan's human-review requirement reference while settting the manifest class to `agent`; all approval checks then see no manifest-level human obligation, so an agent `clean` can pass. Bind reviewer class as a canonical field owned by the plan requirement, require the generic verifier to compare it with the manifest, and add a human-to-agent downgrade mutation to Success Criterion 12.",
      "priority": 1,
      "confidence": 0.98,
      "file_path": "docs/specs/2026-09-22-reproducible-evidence-design.md",
      "line_start": 205,
      "line_end": 213
    }
  ],
  "overall_correctness": "incorrect",
  "explanation": "The revised design fixes the event-reuse and host-containment blockers and integrates Issue 37 without a parallel lifecycle. One blocker remains: the manifest can downgrade a plan-owned human-review requirement to an agent reviewer class unless the generic verifier derives and compares that class from the source plan.",
  "confidence": 0.98
}