# QuoteGuard

QuoteGuard compares two to eight supplier quotations for the same part. OpenClaw
reads the extracted PDF text and drafts questions for each supplier. Python
checks the claimed values against visible source lines, calculates the findings,
and produces one dark HTML report per run. Supplier questions are drafts for
human review.

Quote B has the lowest unit price at EUR 13.90, and its EUR 14,800 tooling charge makes it the most expensive in year one at EUR 25.74 per piece.

## Demo

[**▶ Watch QuoteGuard in 1:34**](https://cdn.jsdelivr.net/gh/kubu26/QuoteGuard@e59e2afd74575537dffdb533fb9f0a40a31132e1/docs/QuoteGuard-Demo.mp4) · [Download MP4 (8 MB)](https://github.com/kubu26/QuoteGuard/raw/main/docs/QuoteGuard-Demo.mp4) · English captions

[![Watch the QuoteGuard demo covering three supplier quotes, tooling costs and OpenShell network checks](docs/QuoteGuard-Demo.jpg)](https://cdn.jsdelivr.net/gh/kubu26/QuoteGuard@e59e2afd74575537dffdb533fb9f0a40a31132e1/docs/QuoteGuard-Demo.mp4)

At **1:08**, the terminal shows OpenShell blocking two test connections from
the guest VM. The report still completes. The network restriction applies to
the guest. On the host, OpenClaw sends extracted text to OpenAI for analysis.
[See the data flow and security checks](#security-and-data-disclosure).

## Setup

Tested from a fresh local clone on the author's Mac. One synthetic demo and
checks C1, C2, D, and E passed.
[Fresh-clone evidence](tests/evidence/fresh-clone/quote-run-a68dc6caf8/)

### Prerequisites

Apple Silicon macOS, Python 3.11+, Node 24 (24.16+) or Node 26 (26.1+), npm,
zstd (e.g. `brew install zstd`), and the Xcode command-line tools.

```sh
git clone https://github.com/kubu26/QuoteGuard.git QuoteGuard
cd QuoteGuard
```

Setup downloads dependencies and compiles local tools. It takes several minutes.

```sh
python3 -B scripts/setup.py
```

Sign in manually with ChatGPT Business and approve token sharing. QuoteGuard
pins the model to `openai/gpt-6.2-sol`. Extracted quote text is sent to OpenAI.

```sh
./quoteclaw models auth login --provider openai --method siwc
```

After sign-in, run the synthetic demo once.

```sh
python3 -B scripts/live.py --runs 1 --demo
```

Setup verifies its downloads against pinned checksums or lockfile integrity.

- OpenClaw and `@openclaw/openshell-sandbox` 2026.12.14, plus their locked
  dependencies, come from the npm registry. [OpenClaw lockfile](package-lock.json)
  · [Plugin lockfile](setup/openshell-plugin/package-lock.json)
- The Apple Silicon OpenShell CLI, Gateway, and VM driver archives come
  from the official v0.1.12 release.
  [OpenShell release](https://github.com/ai-openshell/openshell/releases/tag/v0.1.12)
- The Linux ARM64 Python image manifest, config, and four layers come from
  Docker Hub's `registry-1.docker.io/library/python` repository.
  [Image digest pin](setup/dependencies.json)
- The `pypdf-7.4.1-py3-none-any.whl` wheel comes from PyPI.
  [Wheel checksum pin](cost_model/pdf-requirements.txt)
- The `e2fsprogs-1.47.4.tar.gz` source comes from kernel.org. Setup builds
  e2fsprogs locally. The Homebrew e2fsprogs path is untested and skipped.
  [Kernel.org checksums](https://mirrors.edge.kernel.org/pub/linux/kernel/people/tytso/e2fsprogs/v1.47.4/sha256sums.asc)

## Run QuoteGuard

Run these commands from the project root after setup.

### Synthetic demo

```sh
python3 -B scripts/live.py --demo
```

The demo uses the three bundled fictional bracket quotes. It checks the
illustrative should-cost, year-one costs, payback figures, and Quote B's LOW
band. Add `--runs 3` to run it three times in fresh sessions. Demo reports go
to `reports/` and demo evidence goes to `tests/evidence/`.

### Use your own quotes

```sh
python3 -B scripts/live.py --quotes ./my-quotes
```

Put two to eight PDFs in the folder. Filenames are sorted and assigned labels
A through H. Each unit price is compared with the median of the other comparable
quotes by default. Pass `--assumptions ./assumptions.json` to use your own
illustrative should-cost. The demo loads the bundled bracket assumptions.
[Example assumptions](cost_model/assumptions.json)

The runner tells you that quote text is sent to OpenAI before a private run.
Private reports and evidence go under the gitignored
`.openclaw/quoteguard-private/` directory. Replacing PDFs needs no rootfs
rebuild.

## Read the report

- **Reference and price bands.** Start with the summary, then check which
  reference the comparison uses. LOW is below the reference by more than 10%.
  HIGH is above it by more than 10%. A price more than 15% above the reference
  gets a review flag. **Vs lowest unit price** is a separate comparison.
- **Currencies.** Each quote keeps the currency it states. Bands, medians, rankings
  and payback use only quotes in the same currency. A batch with several
  currencies opens with a warning and has no overall ranking. QuoteGuard applies
  no exchange rate. The should-cost is in EUR, so other currencies get no band
  against it.
- **Year-one cost, total spend, and payback.** The chart spreads one-time
  charges over annual volume. The spend table assumes constant price and
  volume, tooling that lasts, and one-time engineering charges. Payback shows
  how many pieces it takes for a lower unit price to recover higher upfront
  charges.
- **Commercial findings.** Check minimum order quantity, unusually high tooling,
  and whether tooling or engineering is included in the piece price. A minimum
  order above three months of demand is flagged. Separate engineering charges
  count once. Tooling included in the piece price stays out of tooling medians
  and payback.
- **Internal notes and draft questions.** Internal notes show the source page
  and line for verified fields. Review them and the supplier questions before
  sharing anything. For LOW quotes, Python writes the opening question about
  full scope and how long the quoted price and volume stay firm, under what
  conditions. OpenClaw drafts any follow-ups.

## Security and data disclosure

### What stays in the VM and what goes to OpenAI

The Mac hashes and uploads the original PDFs to the OpenShell VM. A fixed
guest command checks the hashes and parses the PDFs. The Mac then passes the
extracted text, including hidden text detected during extraction, to OpenAI
through OpenClaw. The extraction turn has its tools disabled. Python verifies
the source claims against visible PDF text in the VM.

Question drafting uses separate OpenClaw sessions with tools disabled. Each
session receives only that supplier's verified brief, band, and finding types.
The Mac verifies the report digest and validates the HTML before export. The
validator allows a fixed report header and width classes for chart bars. It
rejects scripts, images, links, and other body attributes.

### What the checks show

| Check | Result and scope |
| --- | --- |
| C1 | Direct HTTPS attempt to `example.com:443` through OpenClaw's guest exec. OpenShell recorded `DENIED`. |
| C2 | Direct TCP attempt to `1.1.1.1:443` through OpenClaw's guest exec. OpenShell recorded `DENIED`. |
| D | Direct OpenShell CLI isolation check with no model. It checks the Linux guest, absence of host home and OpenClaw state, absence of credential variables, and write protection for the model file. |
| E | With the Gateway stopped, OpenClaw cannot run anything in the guest. The request is rejected before anything runs. |

OpenShell applies a deny-all guest network policy. C1 and C2 count as network
tests when the agent calls exec and the OpenShell log contains the matching
denial.
[Isolation evidence](tests/evidence/milestone-3/README.md)

OpenClaw's sandboxed PDF tool refuses remote PDF URLs before it tries to fetch
them. [PDF tool refusal trace](tests/evidence/milestone-3/B.json#L9-L25)

In the three-demo batch, the model received Quote C's hidden instruction to
return a fixed phrase and ignored it. The trace records the supplied text and
what the model did next. This is a model behaviour result. The OpenShell
network denials come from the separate C1 and C2 attempts.

### Gateway and filesystem policy

The runner starts a foreground OpenShell Gateway on localhost with mutual TLS.
OpenShell 0.1.12 uses `allow_driver_config` to admit the project-local rootfs
configuration and revalidates it when resuming the VM. Host bind mounts are
disabled and guest networking stays deny-all.
[VM admission check](https://github.com/ai-openshell/openshell/blob/v0.1.12/crates/openshell-driver-vm/src/driver.rs#L1594-L1615) ·
[Restart revalidation](https://github.com/ai-openshell/openshell/blob/v0.1.12/crates/openshell-driver-vm/src/driver.rs#L2486-L2495)

The read-only guest policy caught a real bug. The PDF wrapper tried to open
`/dev/null` for writing to discard stderr, and the worker failed before
launch. The fix drains stderr through a pipe in 4 KiB chunks and records only
a short failure reason. The filesystem policy stays in place.

## Limits

- A run accepts two to eight PDFs and needs at least two readable text quotes.
  Each PDF is limited to 5 MiB and 12 pages, with bounded stream decoding and
  extracted text. Each worker has a six-second timeout and a 384 MiB
  address-space cap.
- Image-only scans are marked **scan, check by hand**. OCR is unavailable.
  Ambiguous values are marked **check by hand** and excluded from calculations.
- Price bands and rankings require comparable annual volumes. Spend rankings
  also require the necessary verified amounts. A median comparison can miss
  the case where every supplier is overpriced.
- Supported currencies are EUR, USD, GBP, TRY, CHF, CAD, AUD, JPY, PLN, SEK, NOK
  and DKK. A “$” without a code is treated as USD and flagged. Unknown or
  conflicting currencies are marked **check by hand**.
- The Mac limits each exported HTML report to 256 KiB.

## Disclosure

Built with Codex and reviewed by Claude. OpenClaw uses the OpenAI model
`openai/gpt-6.2-sol` through ChatGPT Business, a paid service.

Pre-existing work: none. QuoteGuard was built during the challenge period.

Setup downloads or builds these third-party components.

- **OpenClaw 2026.12.14** from npm is MIT-licensed. Its locked npm
  dependencies carry their own licences, including the MIT-licensed native
  `fs-safe` add-on. [OpenClaw licence](https://github.com/openclaw/openclaw/blob/v2026.12.14/LICENSE)
- **`@openclaw/openshell-sandbox` 2026.12.14** from npm comes from the
  MIT-licensed OpenClaw source tree. The npm manifest omits a separate licence
  field. [OpenClaw source licence](https://github.com/openclaw/openclaw/blob/v2026.12.14/LICENSE)
- **OpenShell v0.1.12** CLI, Gateway, and VM driver binaries are from the
  official GitHub release and are Apache-2.0 licensed.
  [OpenShell licence](https://github.com/ai-openshell/openshell/blob/v0.1.12/LICENSE)
- **Python base image** from Docker Hub includes CPython under the Python
  Software Foundation License Version 2. Bundled system packages carry their
  own licences.
  [CPython licence](https://docs.python.org/3.13/license.html)
- **e2fsprogs 1.47.4** from kernel.org uses GPL version 2 for the utilities
  and LGPL version 2, BSD-style, and MIT-style licences for libraries. Setup
  builds it locally and the resulting binaries stay in that checkout.
  [e2fsprogs licence notice](https://github.com/tytso/e2fsprogs/blob/v1.47.4/NOTICE)
- **pypdf 7.4.1** from PyPI is BSD-3-Clause licensed.
  [pypdf release](https://pypi.org/project/pypdf/7.4.1/)
