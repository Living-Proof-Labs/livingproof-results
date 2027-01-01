# livingproof-results

Status: released on PyPI as `livingproof-results` 2.x. It ships the `run.json` run folder contract (packaged JSON Schema, writer, reader and verify), the local results store (`runs/<id>/` plus a derived `index.json`), the `results` CLI, a golden results folder and the shared [conformance check](#conformance-check). Later sections record the design agreed on 2026-12-07; the parts that live in other repositories are tracked there.

## Scope

Define the run folder format and the contract for saving, loading and listing runs. Provide the default local folder store.

## Technology

Python storage interface, versioned JSON schemas and files.

## Role in Living Proof

Results will file runs where they belong. The verifier will write a run folder wherever it is told: a `run.json` plus that run's evidence files, such as video, MCAP recordings and logs. Results will place that folder in the results folder under `runs/<id>/`, build `index.json` from `runs/`, and define how every other store copies runs in and out. Everything downstream, including assembly, the viewer and the Actions, will read only the folder.

```mermaid
flowchart LR
    V["Verifier<br/>runs a trial"] -->|writes| J["Run folder<br/>run.json and evidence"]
    J -->|files| R["Results tool"]
    R -->|"runs/id/"| F[("Results folder")]
    F <-->|"push and pull"| A["Store adapters<br/>such as GitHub artifacts"]
    F -->|copied by| S["Assemble<br/>one static directory"]
    W["Viewer and<br/>evaluator views"] -->|copied by| S
    S -->|"served locally or<br/>published to Pages"| B["Browser"]
    classDef here fill:#ffe08a,stroke:#b8860b,stroke-width:3px,color:#000
    class R,F here
```

*Highlighted: this repository's part.*

## Contracts

- **Folder layout** (to own): a versioned JSON Schema for the folder, with one `runs/<id>/` folder per run and a derived `index.json`. Each run folder will hold `run.json` and that run's evidence files.
- **Index** (shipped): `index.json` is checked against `livingproof_results/schema/index.schema.json` (`index_schema_text()`, `load_index_schema()`, `index_schema_errors()`). Results code writes and rebuilds it from `runs/`, and it is never stored as the only copy. Pull and assemble both call that code. The index stays small: one summary per run (`id`, `verdict`, `trial`, `started_at` and `manifest`, the path of its `run.json`), oldest run id first, never the media itself.
- **Index descriptor** (shipped): beside `runs`, `rebuild_index(store_dir, limit=None, source=None, more_available=None)` always writes `producer` (`{"name": "livingproof-results", "version": ...}`, the package that wrote it), `source` (where the runs were gathered from, `{"kind", "location", "ref"?}` such as `{"kind": "github-actions-artifacts", "location": "Living-Proof-Labs/verification-report-template", "ref": "main"}`, or null when the caller did not say), `generated_at` (UTC, ISO 8601 with a `Z`), `limit` (the limit asked for, or null), `count` (how many runs are listed) and `more_available`. With a limit, only the newest `limit` runs are listed (UUIDv7 run ids sort oldest to newest). The writer reads `limit + 1` runs and trims to `limit`, so when `more_available` is omitted (`None`), `more_available` is true only when runs beyond the limit are stored: exactly `limit` runs gives false, and no limit always gives false. A caller that drops older runs itself can pass `more_available=True` (requires an integer `limit` and at least `limit` readable runs) to record that older runs exist without keeping an unlisted older run folder in `runs/`; passing `more_available=False` when extra older runs are still stored is refused. A limit must be an integer of at least 1 (`TypeError` or `ValueError` otherwise), a non-boolean `more_available` raises `TypeError`, and a `source` or `more_available` value that breaks the index contract raises `IndexDescriptorError`; all are refused before anything is written. `results index rebuild --limit N [--more-available]` does the same from the CLI. The descriptor keys are optional in the schema, so an index written before them (only `runs`) stays valid; the schema is otherwise closed, at the top level and in each entry. Saving or deleting a run rebuilds the index without a limit, so a caller that caps the list calls `rebuild_index` with its limit last. The schema's `if`/`then` refuses `more_available: true` without an integer `limit`. Tests show the three cases in `tests/fixtures/index/`: capped, not capped and no limit.
- **Store adapter** (shipped): `livingproof-results` defines the whole-run store API (`save_run`, `load_run`, `list_runs`, `list_runs_page`, `StoreUnavailableError`) and ships the [conformance check](#conformance-check) (`assert_conforms`, `livingproof-results verify`). [livingproof-results-github-actions](https://github.com/Living-Proof-Labs/livingproof-results-github-actions) is the shipped adapter on PyPI: its commands are `stage`, `list` and `load`, and its `action.yml` runs `stage` and then `actions/upload-artifact` to upload a whole run folder, while `load` downloads selected artifacts into the local results folder through `save_run`.
- **Run result** (to consume): `run.json` will carry its UUIDv7 `id` and an artifact list. Each artifact entry will give its path relative to the run folder, its SHA-256 and its media type. The run-result schema will own that artifact list, and the verifier will write it. Results will consume that schema and check the artifacts against it. `provenance.robot` is optional: when present it names the robot (`name`, matching `^[a-z][a-z0-9\-]*$(?!\n)`) and optionally its `distribution` package, that distribution's installed `version` and the `entry_point` (the `module:attr` value of its `livingproof.robots` entry point), each a non-empty string; runs without it are evidence-only runs. A string `robot` is deprecated. It is the legacy form used by earlier 2.x fixtures, and it is still accepted. Writers emit the object form, for example `{"name": "go1", "distribution": "livingproof-unitree-go1", "version": "4.0.18", "entry_point": "livingproof_unitree_go1:Go1"}`. `version` and `entry_point` are optional, so runs that record only `name` or `name` and `distribution` stay valid.
- **Simulator provenance** (shipped): `provenance.simulator` is optional and sits next to `provenance.robot`. When present it is an object that names the simulator that ran the trial: a required `name` matching `^[a-z][a-z0-9\-]*$(?!\n)` (the same pattern as the robot name), and optional non-empty strings `distribution` (the Python distribution that provides it), `version` (that distribution's installed version) and `entry_point` (the `module:attr` value of its `livingproof.sims` entry point), for example `{"name": "mock", "distribution": "livingproof-sim", "version": "1.2.0", "entry_point": "livingproof_sim.contract:FakeSimulator"}`. Runs without it, including every earlier run, are runs in which no simulator ran and stay valid. The simulator's recordings use the reserved `observation` artifact role, like the robot's.
- **Image provenance**: `provenance.image` is optional and sits next to `provenance.simulator`. When present it is an object naming the livingproof image the run ran in: a required non-empty string `version`, an optional non-empty string `ref` (the reference the run was started from, such as `ghcr.io/living-proof-labs/livingproof:6.0.0@sha256:…`) and an optional `digest` matching `^sha256:[0-9a-f]{64}$(?!\n)`. It accepts no other keys and none of its values may be null. Runs without it, including every earlier run, are runs outside an image and stay valid.
- **Packages provenance**: `provenance.packages` is optional and sits next to `provenance.installed_packages`. When present it is a non-empty array listing the `livingproof*` distributions the run used, each with required non-empty strings `distribution` and `version` and a required `source` that is `image` (part of the livingproof image) or `installed` (installed on top of it), and no other keys. Any other `source` is a schema error. Runs without it, including every earlier run, stay valid.
- **Installed packages provenance**: `provenance.installed_packages` is optional and sits next to `provenance.image`. When present it is a non-empty array of objects describing package wheels explicitly installed before the run (for example by `livingproof install`), each with required `name` (non-blank string), `version` (non-blank string), `wheel` (wheel filename matching `^[A-Za-z0-9][A-Za-z0-9._+!\-]*\.whl$(?!\n)`) and `sha256` (64 lowercase hex characters), and no other keys. Runs without it, including every earlier run, are runs where no install step ran and stay valid.

- **Scenario and world**: top-level `scenario` and `world` are optional. When present, each is an object with the required keys `id` (matching `^[a-z][a-z0-9\-]*$(?!\n)`, the robot and simulator name pattern), `version` (a non-empty string) and `sha256` (64 lowercase hex characters, the pattern artifact digests use). `scenario` names the scenario the run was graded against and the sha256 of the scenario spec file it used; `world` names the world the trial ran in and the sha256 of the world document it used. Neither accepts any other key. `RunWriter.finish` and `manifest` take them as optional `scenario=` and `world=` arguments and write them only when given. Runs without them, including every earlier run, stay valid.
- **Review revisions** (shipped): later revisions of a run can record approved late reviews without changing the original automated result. All of these fields are optional, so every earlier `run.json` stays valid.
  - An evaluator entry may omit `verdict`. `evaluators[].participation` is optional and is one of `grading` (the entry's verdict counts toward the overall run verdict), `advisory` (recorded, never changes the grade) or `instructional` (an offer to review, which has no verdict). An `instructional` entry must not carry `verdict`, and a `grading` entry must carry `verdict` as `PASS`, `FAIL` or `INCONCLUSIVE`. An entry without `participation` is legacy: entries written by the original run keep their existing meaning, and late entries recorded before this field stay non-grading. `RunWriter.add_evaluator` takes `participation=` and accepts an omitted `verdict`.
  - Top-level `automated_verdict` is optional and is `PASS`, `FAIL` or `INCONCLUSIVE`: the original automated overall verdict, kept on a later revision whose `verdict` also counts approved grading reviews.
  - Top-level `predecessor_sha256` is optional and is the SHA-256 (64 lowercase hex characters) of the `run.json` bytes of the revision this revision continues.
  - Results stores these fields and checks their shape. It does not compute the overall verdict; the verifier that writes a revision does.
- **Preconditions and `UNSUPPORTED`** (shipped): `verdict` accepts `UNSUPPORTED` when a required pre-trial precondition was unmet and no trial ran. Top-level `preconditions` is optional: when present it is an array of objects with required `name` (non-blank string) and `met` (boolean), optional `required` (boolean; omitted means `true`), and optional `detail` (non-blank string), and no other keys. `RunWriter.finish` and `manifest` take it as optional `preconditions=` and write it only when given. `automated_verdict` and `evaluators[].verdict` with `participation: "grading"` remain restricted to `PASS`, `FAIL` and `INCONCLUSIVE`. Runs without `preconditions`, including every earlier run, stay valid.
- **Closed schema** (shipped): every object in `run.json` rejects unknown keys, including `scenario`, `world`, and `preconditions` items. The one place for experimental data is the top-level `extensions` object, which holds anything. `provenance` holds `robot`, `simulator`, `image`, `packages`, `installed_packages` and the keys livingproof-verifier writes (`verifier_version`, `config_ref`, `config_sha256`, `commit` and `ci_run_url`, which may be null, and `completed_at`), plus the deprecated string `verifier`. An artifact `role` is one of the named roles, exported as `ROLE_*` constants and listed in `ROLES` (`file`, `evaluator-result`, `evaluator-output`, `evidence-manifest`, `observation`, `thresholds`, `stop-record`, `video`, `review-instructions`, `live-record`), or an `x-` prefixed lowercase name such as `x-vendor-thermal`. Any other role is a schema error, and `RunWriter.add_file` and `target_path` raise `ValueError` for it before anything is copied. Producers and readers import the `ROLE_*` constants instead of writing the strings.

The `(?!\n)` after `$` is there because Python's `$` matches before a final newline and ECMAScript's `$` does not.

Schemas will ship inside the versioned Python package, so consumers will pin a contract version the same way they pin code.

### Selecting a run revision

`RunSnapshot.from_manifest` reads the run ID and revision from already verified
manifest metadata. Pass the SHA-256 of the exact manifest bytes, not of the archive.
A missing revision means revision 1. `select_latest_snapshot(run_id, candidates)`
selects the highest accepted revision for that run, collapses identical copies,
and rejects conflicting digests at the same revision. Storage adapters must fail
if their lookup is incomplete rather than passing a partial list. The selector
does not fetch, modify, or publish run folders, and it does not change the shipped
manifest schema or the local store's immutable-save behavior.

## Writer

`RunWriter` builds one run folder. `add_file` copies a file in and records its `role`, `title`, `description`, `producer`, `size_bytes`, SHA-256 and media type. `finish()` writes `run.json` last.

A large recording can be written in place, so it is not copied a second time. `target_path` returns the absolute path `add_file` (with no `dest`) would use for that name, `role` and `producer`, and it creates the parent folder. It writes no file and registers nothing. Write the bytes there, then call `add_file` on that path. The file is registered in place.

```python
target = writer.target_path("observations.mcap", "observation")
# producer writes the MCAP straight to target
writer.add_file(
    target,
    "observation",
    title="Trial observations",
    description="Robot state recorded during the trial, as an MCAP file readable with the mcap Python package.",
)
```

`title` and `description` must be non-empty strings (with non-whitespace characters) on every file. An unsafe name, a path already registered in the run, or a finished writer raises, and that call leaves no file behind.

## Conformance check

The package ships one golden results folder (`index.json` plus one `runs/<id>/` folder with an evaluator result, a media file, an MCAP observation and one file with an `x-` prefixed role) and the check every writer and reader runs against it.

```console
livingproof-results verify <run folder or results folder>
```

For a run folder it checks `run.json` against the shipped schema, every SHA-256 and `size_bytes`, safe relative paths and that every artifact's `producer` is `verifier` or an evaluator `id` in the run. For a results folder it checks every run that way, plus run ids against their folder names, duplicate run ids, that `index.json` passes the index schema and that it matches the index derived from `runs/`: its `runs` (cut to its own `limit`, when it has one), `count` and `more_available` (with the exception that a capped index with an integer `limit` and `limit` readable runs may record `more_available: true` without storing an extra unlisted run folder). The descriptive keys `producer`, `source` and `generated_at` are not compared. It exits 1 and lists each problem when the folder does not conform.

In Python tests:

```python
from livingproof_results import BAD_FIXTURES, assert_conforms, copy_golden, make_bad_fixture

golden = copy_golden(tmp_path / "golden")  # the shipped golden results folder
assert_conforms(golden)  # pytest helper, raises AssertionError
bad = make_bad_fixture("tampered-hash", tmp_path / "bad")
```

`BAD_FIXTURES` maps each defect (tampered hash, missing file, `..`, absolute path, symlink escape, symlinked artifact, unlisted file, unlisted symlink, duplicate paths, duplicate run ids, run id that does not match its folder, schema violation, stale index) to the error the check reports. Bad fixtures are made from the golden folder at run time, because a wheel cannot carry a symlink; the symlink fixtures raise a clear `OSError` where symlinks cannot be created, such as Windows without the symlink privilege.

A symlink on any listed artifact path, or on any folder above it inside the run, is refused even when it points inside the run, so copying, uploading or serving a listed path never follows a link. Every entry under `runs/` must be a run folder. Other entries at the results folder root are allowed and not checked, so tools such as assemble can keep their own files beside `runs/`.

### Verifying older runs during History discovery

Store adapters can opt into `verify_history_run(folder)`. It returns a current
verified run, or raises `VerifiedLegacyRunError` when an older Results v3 run
passes its original closed manifest schema and evidence checks but cannot be
indexed today. A plain verification error must still stop the load. The older
manifest reused the same format label, so the label alone is not sufficient.
This diagnostic does not migrate or save any files; `verify_run` and the store
APIs continue to require the current schema.

### Exporting scenario results as JUnit XML

`export_junit`, `write_junit`, and `livingproof-results junit` turn verified run
folders from the current execution into a platform-neutral JUnit XML report for
standard CI test views (never reading the rolling `index.json` History index,
regrading runs, or modifying saved evidence):

```console
livingproof-results junit --run path/to/run --out artifacts/scenarios.xml
```

Pass `--run` repeatedly, `--runs-dir path/to/runs` (scans immediate child
folders only), `--planned planned.json` (JSON array of expected trials so
missing results become infrastructure `<error>` testcases), `--suite-name`,
`--report-base-url`, and `--json`. Each testcase uses a stable
`(classname, name)` correlation key built from scenario, robot, simulator,
execution mode (`hardware` or `simulation`), variant, and replicate, excluding
run UUIDs, versions, hashes, and execution details (which go into bounded
`<properties>` and `<system-out>`). Automated `PASS` maps to success, `FAIL`
to `<failure>`, `UNSUPPORTED`, evidence-valid `INCONCLUSIVE`, and `NONE` to
`<skipped>`, and `stop-record` execution errors, invalid/missing run folders,
and missing planned trials to `<error>`. When a later revision sets
`automated_verdict`, the exporter keeps that original automated outcome while
recording the revised `verdict` and `revision` in metadata.

## Relationships

[Living Proof](https://github.com/Living-Proof-Labs/livingproof) coordinates writes. [Reporter](https://github.com/Living-Proof-Labs/livingproof-reporter) reads results. [GitHub Actions storage](https://github.com/Living-Proof-Labs/livingproof-results-github-actions) is the shipped store adapter on PyPI: it provides `stage`, `list` and `load`, and its `action.yml` runs `stage` followed by `actions/upload-artifact` to store whole run folders using `save_run` and `load_run`.

In the planned design for the remaining integrations:

- [Verifier](https://github.com/Living-Proof-Labs/livingproof-verifier) will produce the run folders that Results files, including `run.json` and its artifact list. Verifier will have no storage code.
- GitLab, Firestore and enterprise stores would follow the same whole-run adapter pattern as [GitHub Actions storage](https://github.com/Living-Proof-Labs/livingproof-results-github-actions).
- [Reporter](https://github.com/Living-Proof-Labs/livingproof-reporter) will read the folder and `index.json`. It will reach each run's evidence, such as video, through the relative artifact paths in `run.json`. It will never read a remote store directly.
- [Living Proof](https://github.com/Living-Proof-Labs/livingproof) will be the coordinator. It discovers this package's command through the `livingproof.commands` Python entry point ([plugin docs](https://github.com/Living-Proof-Labs/livingproof/blob/main/docs/plugins.md)). The `capability` group is gone, so plugins mount at the root under their tool name, the same way livingproof-verifier's `verifier` entry becomes `livingproof verifier`. This package's command will be `livingproof results`. It will run the steps in order and refuse contract versions that don't match. This package will never import the umbrella CLI, and CI workflows will call the same commands.

### Push and pull

[GitHub Actions storage](https://github.com/Living-Proof-Labs/livingproof-results-github-actions) implements push as `stage` plus `actions/upload-artifact` (via `action.yml`), and pull as `load` (alongside `list`).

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
    A->>F: write missing run folders to runs/id/
    A->>F: call Results code to rebuild index.json
    Note over F,S: Repeating either step will change nothing
```

## Design decisions

These were agreed in discussion on 2026-12-07. They are the intended design; the parts this repository owns and the [GitHub Actions storage](https://github.com/Living-Proof-Labs/livingproof-results-github-actions) adapter are built, as the status line says.

- **The results folder is the interface.** It will also be the default store, using only the filesystem: `runs/<id>/run.json` with that run's evidence files beside it, plus an `index.json` derived from the runs. Results code will build and rebuild `index.json` from `runs/`, and both pull and assemble will call it. Because the index can be rebuilt at any time, it will never be the source of truth.
- **Each run will have a UUIDv7 id.** UUIDv7 ids are ordered by time, so runs will sort without a lookup. A run file will say what ran and its provenance, but never where it is stored. The results tool will turn the id into a location.
- **Each run will be a folder named by its id.** `runs/<id>/` will replace the single `runs/<id>.json` file. The folder is the id, and everything inside it is extensible: `run.json` plus evidence files such as video, MCAP recordings and logs. New artifact kinds will need no layout change. `run.json` will list each artifact by its relative path, SHA-256 and media type. Paths will stay relative, so a run will never record where it is stored.
- **Adapters move whole run folders.** Every non-filesystem store moves whole run folders keyed by id, so repeating an upload or download is safe. [GitHub Actions storage](https://github.com/Living-Proof-Labs/livingproof-results-github-actions) ships this today with `stage` (`action.yml` + `actions/upload-artifact`), `list` and `load`.
- **The viewer will be static.** The viewer and the evaluator views will be static files in the Living Proof image, delivered as release tarballs rather than npm packages. An assemble step, run through the `livingproof` CLI, will copy them and the results folder into one directory, and will call Results code to write `index.json`. The CLI will serve that directory over HTTP for local viewing, because a browser can't fetch JSON over `file://`. The report Action will publish the same directory to Pages. There will be no server-side code.
- **Verify and report will be separate.** Verify will be read-only, and report will deploy Pages. Workflows will never request `pull-requests: write`, and results will never go into PR comments.
- **CI wrappers will stay thin.** CI integrations will only call tested package code, because they will be rewritten for GitLab, CircleCI and others. Contracts will ship as versioned packages with JSON Schemas. The `livingproof` coordinator will refuse mismatched contract versions. (It has no version check today.)

The standing org rule also applies: `>=` floors state true minimums, and only `uv.lock` moves.
