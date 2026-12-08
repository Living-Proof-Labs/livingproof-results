# Living Proof Results

Defines the result format and storage interface.

## Scope

Define the run folder format and the contract for saving, loading and listing runs.
Provide the default local folder store.

## Current limits

- Released on PyPI as `livingproof-results` 2.x: the `run.json` run folder contract,
  the local results store, the `results` CLI, a golden results folder and the shared
  conformance check.
- Parts of the [repository overview](../README.md) record the design agreed on
  2026-12-07; the parts that live in other repositories are tracked there.

## First useful action

Check a run folder or a whole results folder against the shipped contract:

```sh
livingproof-results verify <run folder or results folder>
```

Every command is on the [Commands](../commands.md) page, the schema and folder
contract on [Contracts](../contracts.md), and the storage interface adapters implement
on [API](../api.md).

- [Documentation home](https://docs.livingprooflabs.com/)
- [Repository overview](../README.md)
- [Contribute](contribute.md)
- [Help](../help.md)
