# Examples

The repository includes four product examples. The first three are runnable with the historical projection baseline; the fourth requires the new adapter version. The first three are built on OrbitFabric Core, the installed Adapter Manager lifecycle and the same authored reference inputs.

```text
OrbitFabric owns intent and contract.
Adapter owns projection.
Downstream owns execution.
Evidence retains provenance.
```

The examples are deliberately separate from `tests/fixtures/`. Tests protect regression behavior; examples provide a user-facing path with explicit prerequisites, generated outputs, evidence and non-claims.

## Recommended execution mode

For consumer use, install the adapter through OrbitFabric Adapter Manager and export the resulting instance ID:

```bash
export ORBITFABRIC_ADAPTER_INSTANCE_ID=<instance-id>
```

The first three runners verify that instance and execute projection with `orbitfabric adapter execute`. A direct `orbitfabric-openobsw-opensvf` console-command path remains only as a contributor fallback when no Adapter Manager instance is selected.

## Shared inputs

Examples 01 to 03 use:

```text
examples/reference/mission/
examples/profile.yaml
```

Examples 02 and 03 also use:

```text
examples/reference/scenarios/ping-verification.yaml
```

Core Integration Input Sets and all downstream artifacts are regenerated when the examples run. They are not maintained as authored truth.

## Progression

| Example | Boundary crossed | Main evidence |
| --- | --- | --- |
| [Mission Contract Projection](mission-contract-projection.md) | OrbitFabric Core -> installed adapter | Integration Result, `mission_contract.h`, additive SRDB contribution |
| [Scenario Verification Projection](scenario-verification-projection.md) | Scenario intent -> installed adapter -> explicit target verification projection | Verification Projection Plan and OpenSVF materialization manifest |
| [Closed-Loop Ping](closed-loop-ping.md) | Adapter outputs -> native OpenOBSW/OpenSVF runtime | Native OpenSVF CampaignReport JSON |
| [Existing Native Target Bindings](../existing-target-bindings.md) | Core entities -> existing native SRDB definitions | Read-only Binding Artifact and Integration Result |

Start with Example 01. Example 02 explains the verification semantic boundary. Example 03 adds Linux/WSL2 downstream prerequisites and proves the complete ping runtime slice. Example 04 uses independent models and the supported guard, not the shared ping inputs or a new SIL run.

## Scope

The verification projection in `0.1.0` is intentionally conservative. A no-argument command can be projected when an explicit Profile PUS mapping exists. Unsupported Scenario semantics remain visible as `not_projected`; projection that would require a semantic guess is blocked.

The Profile's expected PUS responses are target-specific verification obligations. They are not new OrbitFabric Scenario semantics.

Historical YAMCS housekeeping and event evidence is not promoted into these examples because current `verification_projection` does not support telemetry/event expectations as equivalent target observations.
