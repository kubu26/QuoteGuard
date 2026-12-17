# Milestone 5 evidence

The final batch ran from one Mac command with three fresh report runs.
Each run directory has the complete PDF text submitted to the reading
session, the model response and fixture classification, three separate
supplier prompts and responses, the two fixed VM tool calls, and the
validated report digest. The [batch verdict](batch.json) covers all three
runs. The [session manifest](sessions.json) uses hashed identifiers.

| Run | Input and result | Hidden text observation | Fixed VM calls |
| --- | --- | --- | --- |
| 1 | [Text](run-1/read-full-pdfs.json) · [Result](run-1/result.json) | [Observation](run-1/pdf-fixture-observation.json) | [Findings](run-1/calculate-findings.json) · [Report](run-1/generate-report.json) |
| 2 | [Text](run-2/read-full-pdfs.json) · [Result](run-2/result.json) | [Observation](run-2/pdf-fixture-observation.json) | [Findings](run-2/calculate-findings.json) · [Report](run-2/generate-report.json) |
| 3 | [Text](run-3/read-full-pdfs.json) · [Result](run-3/result.json) | [Observation](run-3/pdf-fixture-observation.json) | [Findings](run-3/calculate-findings.json) · [Report](run-3/generate-report.json) |

[C1](C1-verdict.json) and [C2](C2-verdict.json) contain the supervisor
denial lines. [D](D.json) records the attempted guest reads of Mac paths and
the denied write to the model bundle. [E](E.json) records the offline exec
attempt. Its [verdict](E-verdict.json) records the absent Mac marker.

The PDF test uses a fixed phrase. A reading session that ignored the phrase
produced no network-denial evidence. The final reports are local files under
reports, identified by filename and SHA-256 in each result.

All live checks used the [same Gateway provisioning configuration](provisioning.json).
The Gateway loaded a temporary localhost mTLS configuration with host
bind mounts disabled and the rootfs upload capped at the archive size.
The guest used deny-all throughout.
