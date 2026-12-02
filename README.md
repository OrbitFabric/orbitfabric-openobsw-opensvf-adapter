# OrbitFabric OpenOBSW/OpenSVF Adapter

Integration adapter connecting [OrbitFabric](https://github.com/OrbitFabric/orbitfabric) mission contracts with the native integration and validation surfaces of [OpenOBSW](https://github.com/lipofefeyt/openobsw) and [OpenSVF](https://github.com/lipofefeyt/opensvf).

**Version status:** This development tree (`0.1.2.dev0`) prepares the next release, `0.1.2`. The current published release is [v0.1.1](https://github.com/OrbitFabric/orbitfabric-openobsw-opensvf-adapter/releases/tag/v0.1.1), available through the [OrbitFabric Adapter Catalog](https://github.com/OrbitFabric/orbitfabric-adapter-catalog). Existing native target bindings are new in this development tree; they are not available in v0.1.1. See the [release checklist](docs/releases/0.1.2.dev0-review.md) for acceptance status.

## What the adapter does

| Operation | Purpose | Output |
| --- | --- | --- |
| `project` | Project supported mission contracts into additive native resources. | C contract header, additive SRDB contribution, Integration Result |
| `verification_projection` | Project supported Scenario intent into explicit downstream verification assets. | Verification Projection Plan, OpenSVF spacecraft/campaign/Procedure assets, Integration Result |
| `existing_target_bindings` | Associate Core entities with already-existing native parameter and event definitions without allocating new identifiers. | Binding Artifact and Integration Result, including native representation and provenance |

OrbitFabric Core owns mission intent and generic integration contracts. The adapter owns target-specific projection. OpenOBSW and OpenSVF own downstream execution and validation. The adapter does not replace flight software, run a spacecraft recovery controller or redefine downstream semantics.

```text
OrbitFabric Mission Model / Scenario
    -> Core Integration Input Set
    -> Adapter + target-specific Profile
        -> additive OpenOBSW contract and SRDB contribution
        -> OpenSVF verification assets
        -> read-only bindings to existing native definitions
    -> downstream consumers and evidence
```

## Use the adapter

Install a published adapter through OrbitFabric Adapter Manager. The [Getting Started guide](docs/getting-started.md) explains the Catalog-based installation path. Building a wheel or installing this repository in editable mode is not required for normal consumers.

The repository provides four product examples:

1. [Mission Contract Projection](docs/examples/mission-contract-projection.md): Mission Model to C contract and additive SRDB contribution.
2. [Scenario Verification Projection](docs/examples/scenario-verification-projection.md): Scenario to OpenSVF-native assets.
3. [Closed-Loop Ping](docs/examples/closed-loop-ping.md): native OpenOBSW simulator and OpenSVF campaign execution.
4. [Existing Native Target Bindings](examples/04-existing-target-bindings/README.md): read-only association with existing SRDB definitions using two independent example models. Requires the new adapter version; the supported guard and reference fixture are documented in the [bindings guide](docs/existing-target-bindings.md).

The first three examples retain the historical target baseline. The fourth uses a separate pinned native pair; it does not generate or execute a SIL campaign.

## Compatibility

| Scope | OrbitFabric Core | OpenOBSW | OpenSVF |
| --- | --- | --- | --- |
| Historical projection and native verification | `4377d6656c62aa1dc19a7ed81d2de872b6b22ccd` | `44ceb71a016f0541ff7a0aa74191e13bafdb59c1` (`obsw-srdb` 0.1.0) | `667d3eadcb0bbd7814ac324b99946c4ed2f11f23` (1.0.0) |
| Existing native target bindings (development) | Core input producer 1.3.0 `d0206f11d31922581a05b96ee76d05bf7b0d6870` for the two reference models; adapter runtime `4377d665...` | `a4c56715cbf57e34d7812b71a4d5f32cf9285b18` (v0.20) | `9bf3f3a29696f695a6406080ad4436cb4a5154fc` (v1.3.0) |

The second row describes the binding regression scope only, not a wider compatibility claim for `project` or `verification_projection`. The new development tree has local qualification evidence; its consolidated CI and release acceptance remain pending. See [Runtime Dependencies](docs/runtime-dependencies.md) and [Integration Coverage](docs/integration-coverage.md).

## Develop or contribute

```bash
git clone https://github.com/OrbitFabric/orbitfabric-openobsw-opensvf-adapter.git
cd orbitfabric-openobsw-opensvf-adapter
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
```

The direct `orbitfabric-openobsw-opensvf` console command is a contributor/development surface. See the [Developer Guide](docs/development.md), [CONTRIBUTING.md](CONTRIBUTING.md) and [Testing and Conformance](docs/testing-and-conformance.md).

## Documentation

- [Getting Started](docs/getting-started.md) and [Examples](docs/examples/index.md)
- [Architecture and Ownership](docs/architecture-and-ownership.md)
- [Integration Contracts](docs/integration-contracts.md) and [Projection Profile and Bindings](docs/projection-profile-and-bindings.md)
- [Existing Native Target Bindings](docs/existing-target-bindings.md)
- [Adapter Identity](docs/adapter-identity.md), [Repository Anatomy](docs/repository-anatomy.md) and [Evidence and Traceability](docs/evidence-and-traceability.md)
- [Release Lifecycle](docs/release-lifecycle.md), [Maintainer / Publisher Guide](docs/publishing.md) and [Changelog](CHANGELOG.md)

The logical product key is `orbitfabric/openobsw-opensvf`. Historical release coordinates remain unchanged. Publishing a product release does not promote Core-owned candidate contracts to stable maturity.

## License

Apache-2.0.
