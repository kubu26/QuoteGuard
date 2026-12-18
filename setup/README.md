# QuoteGuard setup

From a fresh Apple Silicon macOS checkout, run `python3 -B scripts/setup.py`.
Setup builds the local runtime and prints the paths and versions it uses.
It leaves browser sign-in and the live demo to the operator.

The tested ext4 path builds e2fsprogs 1.47.4 under the checkout from the pinned
kernel.org archive. An existing Homebrew e2fsprogs keg is reported as untested
and is skipped. An existing Apple build toolchain is required.

The base image comes from Docker Hub's `registry-1.docker.io` registry. Setup
checks the pinned manifest digest, then checks the config and every layer
against their digests before building the tar. Docker is unnecessary.

Setup uses the npm lockfiles for OpenClaw and its OpenShell plugin. It runs
OpenClaw's compatibility preinstall and bundled-plugin postinstall explicitly
after checking for the locked native add-on. Only the downloaded VM driver is
ad-hoc signed, using the entitlement in `hypervisor.plist`.

When setup reports ready, run `./quoteclaw models auth login --provider openai
--method siwc` in the fresh checkout. Choose ChatGPT Business and approve
token sharing.

The operator can then run `python3 -B scripts/live.py --runs 1 --demo`.
