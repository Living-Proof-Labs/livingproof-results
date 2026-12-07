# Agent instructions

<!-- renovate: guidelines -->
[collaboration-guidelines v9.22.2](https://github.com/Living-Proof-Labs/collaboration-guidelines/blob/v9.22.2/AGENTS.md)
applies, with its procedures, to every change in this repository.
Resolved adoption commit: `d8192d8af6d671de422b9ea2ae0105ab43bf877f`.

Local additions:
- This repository provides the `livingproof-results` distribution and its
  `results` entry point under `livingproof.commands`.
- Do not depend on the `livingproof` umbrella CLI.
- Own the `run.json` contract (the JSON Schema ships in the package at
  `livingproof_results/schema/run.schema.json`), the run folder writer and reader,
  whole-run transport (`runs/<id>/` plus derived `index.json`), and the `results` CLI.
- Original repository content is Apache-2.0.
- Use `task setup` and `task verify`.
- Substantive changes stay in a draft pull request until independent review.
- Do not enable new registry/security permissions or alter organization settings.
