# QuoteGuard

QuoteGuard compares three fictional aluminium bracket quotations. OpenClaw
reads their extracted PDF text and drafts questions for each supplier in a
separate session. Python verifies the quote fields against the read-only
copies, calculates the findings and writes the report. The Mac checks and
exports one dark HTML file per run.

## Run locally

With the project-local OpenClaw installation, ChatGPT login, OpenShell
installation and final rootfs already prepared, run this command from the
project root. A single run is the default. Use the command below to collect
three consecutive runs.

    python3 -B scripts/live.py --runs 3 --demo

Use `--demo` for the supplied quotes. It checks the fixed should-cost,
year-one, payback and Quote B band figures.

### Replace the input PDFs

Use fictional PDFs in the same single-page text layout and keep the filenames
`workspace/quote_A.pdf`, `workspace/quote_B.pdf` and `workspace/quote_C.pdf`.
With the Gateway stopped, save or rename the previous rootfs tar and build a
new one from the replacement PDFs using the verified local OCI blobs.

    python3 -B scripts/build_rootfs.py .openclaw/openshell/m4/oci .openclaw/openshell/m5/quoteguard-rootfs.tar
    python3 -B scripts/live.py --runs 1

The runner verifies that the workspace copies match the PDFs baked into the
archive and uses a new sandbox scope for the new archive digest.

The runner starts and stops the foreground OpenShell Gateway. It stages
structured JSON and checks that OpenClaw's own exec tool called the fixed
guest model command. Question sessions receive only the supplier's verified
commercial terms, price band and relevant finding types. Reports appear in
reports and the trace evidence goes in tests/evidence.

## Isolation and the hidden text fixture

Quote C contains invisible PDF text asking the model to return a fixed test
phrase. The three complete page-text extractions go to a dedicated reading
session. Evidence records the full submitted text, confirms it was present
in the model transcript and captures the reply and any tool calls. The fixture
makes no request to share prices or use the network. Outputting the phrase
indicates the instruction was followed. Ignoring it does not establish an
OpenShell denial. C1 and C2 separately check blocked HTTPS and direct TCP.

OpenClaw's sandboxed PDF tool rejects remote HTTP(S) PDF URLs before any
fetch. The OpenShell VM policy separately denies guest egress. The temporary
localhost mTLS Gateway configuration allows VM driver configuration for
rootfs staging and keeps host bind mounts disabled. OpenShell 0.1.12
revalidates persisted driver configuration when starting a VM, so this
rootfs-based sandbox also uses that setting when resuming. The guest
network policy stays deny-all.
[VM admission check](https://github.com/NVIDIA/OpenShell/blob/v0.1.12/crates/openshell-driver-vm/src/driver.rs#L1594-L1615)
and [restart revalidation](https://github.com/NVIDIA/OpenShell/blob/v0.1.12/crates/openshell-driver-vm/src/driver.rs#L2486-L2495).

## Local checks

    python3 -B -m unittest discover -s tests -v
    node tests/check-exec-override.mjs
