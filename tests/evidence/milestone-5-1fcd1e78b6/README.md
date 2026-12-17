# Milestone 5 review fixes

The [single demo](../milestone-5-7d0d4a5446/batch.json) passed before the
[three-run demo](batch.json) was launched once. Each saved result records its
report filename and SHA-256. The final archive also omits the hidden-fixture
note for replacement PDFs that do not contain the fixture.

- [C1](C1-verdict.json) and [C2](C2-verdict.json) contain the exact denial lines printed to the terminal.
- [D](D-verdict.json) confirms VM file isolation. [E](E-verdict.json) records the offline exec failure and absent Mac marker.
- [Run 1](run-1/result.json), [run 2](run-2/result.json) and [run 3](run-3/result.json) identify the local reports.
