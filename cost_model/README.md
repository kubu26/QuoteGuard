# QuoteGuard should-cost model

[Demo assumptions](assumptions.json) are labeled illustrative in the report.
Private runs use the median of the other quotes unless the operator supplies
a named assumptions file. The overhead and margin in should-cost mode are
labeled conservative.
The model flags a unit price only when its unrounded variance is above 15%.
One-time tooling is shown separately, including the year-one cost per piece.

The Mac runner stages a JSON job with the extracted fields from OpenClaw
keyed by generated quote labels. Each entry has the seven keys from
[the extraction fixture](../tests/expected_A.json). A report job also carries
separately drafted questions. The verifier reads a bounded copy of each
uploaded PDF, checks the Mac's SHA-256, and parses those exact bytes. It supports the
project's single-page text layout, using column and row positions to match a
number to its field. Unsupported layouts and unmatched numeric values
produce warnings.

OpenClaw writes one to three questions per supplier from its own verified
terms, band and finding types. Python blocks comparison language, private
calculation values, unsupported amounts and the test phrase.

## Local tests

    python3 -B -m unittest discover -s tests -p 'test_milestone4.py' -v

## Build and run after assumption approval

Prepare the local OCI blobs for the pinned Linux ARM64 base
image. The [rootfs builder](../scripts/build_rootfs.py) verifies the manifest,
config, and layer digests. It streams Linux archive entries to a new tar
inside .openclaw and preserves stored Linux ownership and permissions.
Neither supplier PDFs nor cost assumptions are baked into the archive.
It rejects ambiguous cross-layer hard links.

Place the model under the existing read-only /usr policy and keep the empty
network policy. The runner stages quote-job.json and OpenClaw calls this
fixed command through its sandbox-only exec tool.

    /usr/local/bin/python3.13 -I -B /usr/local/lib/quoteguard/model.py

The model creates one uniquely identified HTML file under /sandbox/out per run.
OpenClaw's sandboxed PDF tool rejects remote URLs before fetching them.

The runner uses [export_report.py](../scripts/export_report.py) with
the integration sandbox name and a report digest. The host script stays outside the image and
seed. It streams the fixed report, independently enforces 256 KiB, and
accepts only the fixed report header and attribute-free body markup.
Each successful export creates one timestamped HTML file under reports.
Export before recreating the VM because recreation deletes the guest report.
Repeat Milestone 3 checks A, C1, C2, D, and E with the new image.
