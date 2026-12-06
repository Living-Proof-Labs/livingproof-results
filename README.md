# livingproof-results

## Scope

Define the run folder format and the contract for saving, loading and listing runs. Provide the default local folder store.

## Technology

Python storage interface, versioned JSON schemas and files.

## Role in Living Proof

Results files runs where they belong. The verifier writes a run JSON wherever it is told. Results places that file in the results folder, keeps the index current, and defines how every other store copies runs in and out. Everything downstream, including assembly, the viewer and the Actions, reads only the folder.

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

- **Folder layout** (owned): a versioned JSON Schema for the folder, with one `runs/<id>.json` per run and a derived `index.json`.
- **Index** (owned): a versioned JSON Schema that lists runs. It is rebuilt from `runs/` and never stored as the only copy.
- **Store adapter** (owned): a Python interface with two jobs, `push` and `pull`, keyed by run id. Results also ships a conformance test: pull into an empty folder, and the result must validate against the folder-layout schema.
- **Run result** (consumed): a run file must carry its UUIDv7 `id`. Which package owns the full run-result schema is still an open question.

Schemas ship inside the versioned Python package, so consumers pin a contract version the same way they pin code.

## Connections

- [Verifier](https://github.com/Living-Proof-Labs/livingproof-verifier) produces the run files that Results files. Verifier has no storage code.
- [GitHub Actions storage](https://github.com/Living-Proof-Labs/livingproof-results-github-actions) is the first adapter and implements the same push and pull contract. GitLab, Firestore and enterprise stores would follow the same pattern.
- [Reporter](https://github.com/Living-Proof-Labs/livingproof-reporter) reads the folder and `index.json`. It never reads a remote store directly.
- [Living Proof](https://github.com/Living-Proof-Labs/livingproof) is the coordinator. It discovers this package's command through the `livingproof.capability.commands` Python entry point ([plugin docs](https://github.com/Living-Proof-Labs/livingproof/blob/main/docs/plugins.md)). It runs the steps in order, and it refuses contract versions that don't match. This package never imports the umbrella CLI. CI workflows call the same commands.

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
    A->>F: rebuild index.json
    Note over F,S: Repeating either step changes nothing
```

## Design decisions

These were agreed in discussion on 2026-12-07. They are the intended design. Not all of it is built yet.

- **The results folder is the interface.** It is also the default store, and it uses only the filesystem: `runs/<id>.json`, plus an `index.json` derived from the runs. The index can be rebuilt at any time, so it is never the source of truth.
- **Each run has a UUIDv7 id.** UUIDv7 ids are ordered by time, so runs sort without a lookup. A run file says what ran and its provenance, but never where it is stored. The results tool turns the id into a location.
- **Adapters push and pull.** Every non-filesystem store is an adapter with two jobs: push a folder's new runs up, and pull runs back down into the same folder layout. Both are keyed by id, so repeating either is safe.
- **The viewer is static.** The viewer and the evaluator views are static files in the Living Proof image. An assembly step puts them and the results folder into one directory. The CLI serves that directory over HTTP for local viewing, because a browser can't fetch JSON over `file://`. The report Action publishes the same directory to Pages. There is no server-side code.
- **Verify and report are separate.** Verify is read-only, and report deploys Pages. Workflows never request `pull-requests: write`, and results never go into PR comments.
- **CI wrappers stay thin.** CI integrations only call tested package code, because they will be rewritten for GitLab, CircleCI and others. Contracts ship as versioned packages with JSON Schemas. The `livingproof` coordinator refuses mismatched contract versions. `>=` floors state true minimums, and only `uv.lock` moves.
