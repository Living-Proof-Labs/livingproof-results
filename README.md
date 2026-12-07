# livingproof-results

Status: design only. Agreed in discussion on 2026-12-07 and not yet approved to build. Nothing described here is built, released or installable.

## Scope

Define the run folder format and the contract for saving, loading and listing runs. Provide the default local folder store.

## Technology

Python storage interface, versioned JSON schemas and files.

## Role in Living Proof

Results will file runs where they belong. The verifier will write a run JSON wherever it is told. Results will place that file in the results folder, build `index.json` from `runs/`, and define how every other store copies runs in and out. Everything downstream, including assembly, the viewer and the Actions, will read only the folder.

```mermaid
flowchart LR
    V["Verifier<br/>runs a trial"] -->|writes| J["Run JSON<br/>one file per run"]
    J -->|files| R["Results tool"]
    R -->|"runs/id.json"| F[("Results folder")]
    F <-->|"push and pull"| A["Store adapters<br/>such as GitHub artifacts"]
    F -->|copied by| S["Assemble<br/>one static directory"]
    W["Viewer and<br/>evaluator views"] -->|copied by| S
    S -->|"served locally or<br/>published to Pages"| B["Browser"]
    classDef here fill:#ffe08a,stroke:#b8860b,stroke-width:3px,color:#000
    class R,F here
```

*Highlighted: this repository's part.*

## Contracts

- **Folder layout** (to own): a versioned JSON Schema for the folder, with one `runs/<id>.json` per run and a derived `index.json`.
- **Index** (to own): a versioned JSON Schema that lists runs. Results code will write and rebuild `index.json` from `runs/`, and it will never be stored as the only copy. Pull and assemble will both call that code.
- **Store adapter** (to own): a Python interface with two jobs, `push` and `pull`, keyed by run id. Results will ship a conformance test: pull into an empty folder, and the result must validate against the folder-layout schema.
- **Run result** (to consume): a run file will carry its UUIDv7 `id`. Which package owns the full run-result schema is still an open question.

Schemas will ship inside the versioned Python package, so consumers will pin a contract version the same way they pin code.

## Relationships

[Living Proof](https://github.com/Living-Proof-Labs/livingproof) coordinates writes. [Reporter](https://github.com/Living-Proof-Labs/livingproof-reporter) reads results. [GitHub Actions storage](https://github.com/Living-Proof-Labs/livingproof-results-github-actions) implements the same contract.

In the planned design:

- [Verifier](https://github.com/Living-Proof-Labs/livingproof-verifier) will produce the run files that Results files. Verifier will have no storage code.
- [GitHub Actions storage](https://github.com/Living-Proof-Labs/livingproof-results-github-actions) will be the first adapter and will implement the same push and pull contract. GitLab, Firestore and enterprise stores would follow the same pattern.
- [Reporter](https://github.com/Living-Proof-Labs/livingproof-reporter) will read the folder and `index.json`. It will never read a remote store directly.
- [Living Proof](https://github.com/Living-Proof-Labs/livingproof) will be the coordinator. It will discover this package's command through the `livingproof.capability.commands` Python entry point ([plugin docs](https://github.com/Living-Proof-Labs/livingproof/blob/main/docs/plugins.md)), once this repo's #1 adds it. It will run the steps in order and refuse contract versions that don't match. This package will never import the umbrella CLI, and CI workflows will call the same commands.

### Push and pull

```mermaid
sequenceDiagram
    participant F as Results folder
    participant A as Store adapter
    participant S as Remote store
    Note over F,S: Push copies new runs up
    A->>F: list run ids
    A->>S: list stored ids
    A->>S: upload only the missing runs
    Note over F,S: Pull copies runs down
    A->>S: list stored ids
    A->>F: write missing runs to runs/id.json
    A->>F: call Results code to rebuild index.json
    Note over F,S: Repeating either step will change nothing
```

## Design decisions

These were agreed in discussion on 2026-12-07. They are the intended design. None of it is built yet.

- **The results folder is the interface.** It will also be the default store, using only the filesystem: `runs/<id>.json`, plus an `index.json` derived from the runs. Results code will build and rebuild `index.json` from `runs/`, and both pull and assemble will call it. Because the index can be rebuilt at any time, it will never be the source of truth.
- **Each run will have a UUIDv7 id.** UUIDv7 ids are ordered by time, so runs will sort without a lookup. A run file will say what ran and its provenance, but never where it is stored. The results tool will turn the id into a location.
- **Adapters will push and pull.** Every non-filesystem store will be an adapter with two jobs: push a folder's new runs up, and pull runs back down into the same folder layout. Both will be keyed by id, so repeating either will be safe.
- **The viewer will be static.** The viewer and the evaluator views will be static files in the Living Proof image, delivered as release tarballs rather than npm packages. An assemble step, run through the `livingproof` CLI, will copy them and the results folder into one directory, and will call Results code to write `index.json`. The CLI will serve that directory over HTTP for local viewing, because a browser can't fetch JSON over `file://`. The report Action will publish the same directory to Pages. There will be no server-side code.
- **Verify and report will be separate.** Verify will be read-only, and report will deploy Pages. Workflows will never request `pull-requests: write`, and results will never go into PR comments.
- **CI wrappers will stay thin.** CI integrations will only call tested package code, because they will be rewritten for GitLab, CircleCI and others. Contracts will ship as versioned packages with JSON Schemas. The `livingproof` coordinator will refuse mismatched contract versions. (It has no version check today.)

The standing org rule also applies: `>=` floors state true minimums, and only `uv.lock` moves.
