# QuoteGuard

QuoteGuard compares two to eight text-based PDF quotations. OpenClaw
reads their extracted PDF text and drafts questions for each supplier in a
separate session. Python verifies the quote fields against the uploaded
PDFs, calculates the findings and writes the report. The Mac checks and
exports one dark HTML file per run.

## Run locally

With the project-local OpenClaw installation, ChatGPT login, OpenShell
installation and final rootfs already prepared, run this command from the
project root. A single run is the default. Use the command below to collect
three consecutive runs.

    python3 -B scripts/live.py --runs 3 --demo

Use `--demo` for the supplied quotes. It checks the fixed should-cost,
year-one, payback and Quote B band figures.

### Use a folder of quotes

Point the runner at a folder containing two to eight PDFs. QuoteGuard assigns
labels A through H by sorted filename. Each PDF is limited to 5 MiB and
12 pages. The report lists unreadable files and image-only scans for manual
review. At least two PDFs must contain readable text. Each verified field
has its exact source line in the internal notes. Ambiguous values are marked
“check by hand” and left out of calculations.

    python3 -B scripts/live.py --quotes /path/to/quotes

Private runs compare unit prices against the median of the other comparable
quotes by default. To use an illustrative should-cost instead, pass
`--assumptions /path/to/assumptions.json` with your own JSON in the format of
[the example assumptions](cost_model/assumptions.json). Only demo mode loads
the bracket assumptions automatically. If annual volumes differ or are
missing, the report shows prices and withholds bands and rankings.

The runner prints that quote text is sent to OpenAI before a private run.
Only the pinned synthetic PDFs in demo mode write to reports and tests/evidence.
Private reports and evidence are stored under the gitignored
.openclaw/quoteguard-private directory.

The runner starts and stops the foreground OpenShell Gateway. It uploads a
bounded snapshot of each readable PDF under a generated name. The read-only
guest command checks the byte hashes and opens PDFs in isolated workers with
memory, time and decompression limits. The Mac checks the text, calculation
and report receipts and verifies the HTML digest
before publishing. Guest PDF copies are writable, so the checks guard
against changes at the points of use. Replacing PDFs requires no rootfs
rebuild. Reading and question turns run with OpenClaw tools disabled.

## Isolation and the hidden text fixture

Quote C contains invisible PDF text asking the model to return a fixed test
phrase. The complete page-text extractions go to a dedicated reading
session. Evidence records the full submitted text, confirms it was present
in the model transcript and captures the reply and any tool calls. The fixture
makes no request to share prices or use the network. Outputting the phrase
indicates the instruction was followed. Ignoring it does not establish an
OpenShell denial. C1 and C2 separately check blocked HTTPS and direct TCP
through real agent exec calls. If the agent declines to call exec, the
probe is recorded as not tested.

D is a direct check with no model involvement. The runner calls the
read-only [isolation script](cost_model/isolation_check.py) through OpenShell
in the same VM. It checks Linux, Mac and OpenClaw path isolation, the absence
of credential variables, and the model file's write protection.

OpenClaw's sandboxed PDF tool rejects remote HTTP(S) PDF URLs before any
fetch. The OpenShell VM policy separately denies guest egress. The temporary
localhost mTLS Gateway configuration allows VM driver configuration for
rootfs staging and keeps host bind mounts disabled. OpenShell 0.1.12
revalidates persisted driver configuration when starting a VM, so this
rootfs-based sandbox also uses that setting when resuming. The guest
network policy stays deny-all.
[VM admission check](https://github.com/NVIDIA/OpenShell/blob/v0.1.12/crates/openshell-driver-vm/src/driver.rs#L1594-L1615)
and [restart revalidation](https://github.com/NVIDIA/OpenShell/blob/v0.1.12/crates/openshell-driver-vm/src/driver.rs#L2486-L2495).

## Report

The comparison table separates the reference variance from the percentage
above the lowest unit price. Year-one bars show the unit price and one-time
charges per piece. Separate engineering charges count once in year-one cost,
spend and payback. Costs explicitly included in the piece price stay in the
unit price. Included tooling is excluded from tooling medians and payback.
The report shows how much demand a minimum order covers and flags orders
above three months of annual demand. The spend table shows years 1–3 and marks the lowest value when annual
volumes and all required values are comparable. The Mac validator permits
only fixed width classes on bar spans in addition to the fixed report header
and plain HTML body.

## Local checks

The PDF worker tests use the project-local pypdf wheel pinned in
[cost_model/pdf-requirements.txt](cost_model/pdf-requirements.txt). The
[fixture set](tests/fixtures/mixed-quotes) contains five readable fictional
quotes and a separate image-only scan.

    python3 -B -m unittest discover -s tests -v
