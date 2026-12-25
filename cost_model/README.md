# QuoteGuard should-cost model

[Demo assumptions](assumptions.json) are labeled illustrative in the report.
Private runs use the median of the other quotes unless the operator supplies
a named assumptions file. The overhead and margin in should-cost mode are
labeled conservative.
The model flags a unit price only when its unrounded variance is above 15%.
The report shows MOQ, tooling and engineering alongside the quoted unit price.
Amounts stay in the currency the quote states. Peer medians, tooling checks,
rankings and payback pairs use only quotes in that currency. Assumptions must
be in EUR and apply only to EUR quotes. No exchange rate is applied.
One-time tooling and engineering are charged once in spend and allocated over
annual demand in the year-one unit cost.

The Mac runner only reads bounded PDF bytes, hashes them and uploads them.
The fixed OpenClaw exec command checks each SHA-256 and launches a fresh
guest worker per PDF. Each worker has a 384 MiB hard address-space limit, a
six-second timeout, a 5 MiB input cap, a 12-page limit and bounded stream decoding. The image
uses pypdf 7.4.1 (BSD-3-Clause, with no required dependencies) from the
[hash-pinned wheel](pdf-requirements.txt). The build checks the wheel hash
and packages the Python files read-only without a system install.

OpenClaw receives the extracted pages as untrusted text with tools disabled.
Each field claim must cite an exact page and visible source line. Python
verifies the amount, field context, per-piece basis and applicable price
tier. In a price table with a total, the value must reconcile with the
quantity multiplied by the unit price. Hidden and AI-directed text is retained for reading evidence and
excluded from source verification. Scans without text require manual review.
A PDF that fails to read is shown as “could not be read”. The worker’s stderr
is drained in 4 KiB chunks. The operator gets short failure codes in the
gitignored `.openclaw/openshell/m5/diagnostics/` directory.
At least two readable quotes are required.

A supplier gets one or two questions, with up to three when two or more
findings apply. For LOW quotes, Python builds the first question from the
supplier's verified unit price and annual volume. It asks about full scope
and the duration and conditions of firm price and volume. OpenClaw drafts
any follow-ups. For HIGH quotes, OpenClaw asks which design or process change
could reduce the unit price and what trade-off it brings.
The question writer receives the supplier’s own verified terms, band and
finding types. Python blocks comparison language, private
calculation values, unsupported amounts and the test phrase.
A supplier's own figure can equal a private value. With two quotes, each price
is the other quote's reference. The figure then passes only where the wording
names it as the supplier's quoted term, such as “reduce the quoted unit price
of EUR 13.90”. Asking a supplier to match, reach or change by that amount
stays blocked.

## Local tests

    python3 -B -m unittest discover -s tests -v

## Build and run after assumption approval

Prepare the local OCI blobs for the pinned Linux ARM64 base
image. The [rootfs builder](../scripts/build_rootfs.py) verifies the manifest,
config, and layer digests. It streams Linux archive entries to a new tar
inside .openclaw and preserves stored Linux ownership and permissions.
Neither supplier PDFs nor cost assumptions are baked into the archive.
It rejects ambiguous cross-layer hard links.

The Python files are part of the image. Rebuild an existing setup after
updating them, or the VM keeps running the old code.

    python3 -B scripts/build_rootfs.py .openclaw/openshell/m4/oci .openclaw/openshell/m5/quoteguard-rootfs-next.tar
    mv .openclaw/openshell/m5/quoteguard-rootfs-next.tar .openclaw/openshell/m5/quoteguard-rootfs.tar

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
