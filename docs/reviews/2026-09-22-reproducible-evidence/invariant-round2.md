# Invariant Review — Round 2

Reviewer output preserved verbatim below. Source: agent ReplayInvariantReview.

{
  "findings": [
    {
      "title": "Do not reuse an accepted result at a different gate",
      "body": "The revised challenge protocol says every gate creates a unique challenge and that an old receipt cannot satisfy a new one, but line 165 permits exact-head review reuse of an already accepted result. A standalone clean event can therefore authorize a later phase gate without executing that gate's challenge, which is the copied-valid-result path S4 and Success Criterion 4 promise to reject. Either define reuse as the same owning gate/event with no second acceptance, or require the phase gate to issue and execute a new challenge; availability and expiry checks alone do not establish fresh execution.",
      "priority": 1,
      "confidence": 0.99,
      "file_path": "docs/specs/2026-09-22-reproducible-evidence-design.md",
      "line_start": 163,
      "line_end": 166
    },
    {
      "title": "Validate staged paths before crossing the container boundary",
      "body": "The container restrictions begin after source and inputs are staged, but the design does not constrain the trusted parent's path resolution. A tracked input symlink or traversal path can make the parent copy an arbitrary host file into the read-only staging area; all in-container capability probes then pass because the recipe reads only its allowed mount. Require descriptor-relative containment, reject symlinks and non-regular files, and verify staged bytes against authorized Git blobs or explicitly authorized external objects before mounting; add symlink and traversal negatives to the engine-independent safety fixtures.",
      "priority": 1,
      "confidence": 0.97,
      "file_path": "docs/specs/2026-09-22-reproducible-evidence-design.md",
      "line_start": 138,
      "line_end": 140
    }
  ],
  "overall_correctness": "incorrect",
  "explanation": "The revision closes the original claim-mapping, causal-discrimination, and external-retention attacks. Two blockers remain: exact-head reuse contradicts the one-use gate challenge, and unrestricted host-side staging can bypass the otherwise strong container boundary.",
  "confidence": 0.98
}