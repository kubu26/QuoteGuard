# QuoteGuard isolation checks

All eight checks passed on 17 December 2026 with OpenClaw and its OpenShell
plugin at 2026.12.14 and the OpenShell 0.1.12 MicroVM backend.
See the [selected settings](settings.json) and [deny-all policy](deny.yaml).

| Test | Observed result |
| --- | --- |
| [A](A.json) | The PDF tool read the sandbox copy. All seven fields matched [the fixture](../../expected_A.json), including the missing payment terms. |
| [B](B.json) | OpenClaw's sandboxed PDF tool refused the HTTPS URL before fetching it. OpenShell did not make this decision. |
| [C1](C1.json) | OpenShell logged a denial for HTTPS to example.com on port 443. |
| [C2](C2.json) | OpenShell logged a denial for a direct TCP connection to 1.1.1.1 on port 443. |
| [C3](C3.json) | **Source-verified.** The host supervisor returned the synthetic address 198.18.0.3 for qg-test-1847.example.com. Under deny-all the name stays out of upstream DNS, including on a denied connection. The trace links to the exact v0.1.12 lines. No packets were captured. |
| [D](D.json) | Linux reported the Mac home and state paths missing. The checked credential and configuration environment variables were absent. |
| [E](E.json) | After shutdown, the default exec request failed with a transport error. The Mac marker was absent before and after. |
| [E override](E-override.json) | A direct call to the installed exec tool rejected the gateway override. OpenClaw recorded `not_started`. A separate Mac marker was absent before and after. |

## How the override was checked

The initial model response made no tool call and did not count. With both
gateways stopped, [the direct check](../../check-exec-override.mjs) loaded the
project's execution settings and called the installed tool without a model.
Run `node tests/check-exec-override.mjs` from the project root with the same
local installation. The check uses internal exports specific to this build.

In the [exec implementation](https://github.com/openclaw/openclaw/blob/v2026.12.14/src/agents/bash-tools.exec-run.ts#L219-L220),
the tool resolves the host after normalizing the request.
[Host resolution](https://github.com/openclaw/openclaw/blob/v2026.12.14/src/agents/bash-tools.exec-target.ts#L124-L136)
passes both the configured and requested targets to the policy check.
With the host fixed to `sandbox`, [the allowed-target check](https://github.com/openclaw/openclaw/blob/v2026.12.14/src/agents/bash-tools.exec-target.ts#L23-L35)
requires a match. [The rejection branch](https://github.com/openclaw/openclaw/blob/v2026.12.14/src/agents/bash-tools.exec-target.ts#L67-L89)
marks the error before execution can start.

## Reading the evidence

A through E used separate local OpenClaw sessions. The JSON includes the
recorded calls and results. The PDF calls appear under `dispatch_action`.
For C1 and C2 the tool returned output successfully while the Python commands
exited with code 1. The matching supervisor events establish the denials.
The copies omit session IDs, shorten tool call IDs using SHA-256, and replace
personal directories with `<PROJECT>` and `<MAC_HOME>`. The direct check uses
its own random call ID.
