# Supported host execution

Owner: adapter maintainer; qualification owner owns the reviewed oracle admission and CI gate.
This host tool is not packaged into the adapter wheel. `guarded_execution.py` is the
byte-identical qualified C3.2D guard. `supported_runner.py` is the supported entry point
for the two reviewed G1/Power binding profiles; no raw Manager fallback, no generic
mission acceptance claim. Install pinned Core in the host, use a separate Manager-managed
instance, and supply independently admitted wheel and descriptor SHA-256 values.

Obtain the external public fixture `R108_SEMANTIC_ORACLE_PUBLIC_V2.zip` (SHA-256
`5b0361cea7b850655fb86955f840bc9f58c7ab3ffe1422be1bf4e8159eae421e`)
from the [PoC qualification fixture v2 release](https://github.com/OrbitFabric/spacecraft-recovery-evidence-poc/releases/tag/qualification-oracle-v2). The extracted directory remains `R108C31B_SEMANTIC_ORACLE`. Verify its digest before extracting into a fresh
controlled directory; do not modify it. Public fixture v1 and derived CI evidence were authorized on 2026-12-02. The local historical archive remains unchanged; the public derivative replaces eight local path fields and recomputes dependent provenance. Version 2 preserves the frozen reference data and admits adapter version 0.1.2. The permanent CI
accepts this archive via the repository Actions variable
`ORBITFABRIC_QUALIFICATION_ORACLE_URL`. Never put credentials in this URL. The runner verifies every extracted file and
uses only the reviewed oracle. `--help` describes the executable interface.
See `docs/existing-target-bindings.md` for the recipe. A zero exit and
`GUARDED_EXECUTION_PASS` with the exact current receipt are required; preserve rejected
outputs and investigate, do not reuse an attempt directory. No hostile concurrent writer,
crash durability or raw Manager guarantee. This is adapter qualification, not a new PoC run.
