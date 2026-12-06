# livingproof-results

## Scope

Define the run folder format and the contract for saving, loading and listing runs. Provide the default local folder store.

## Technology

Python storage interface, versioned JSON schemas and files.

## Relationships

[Living Proof](https://github.com/Living-Proof-Labs/livingproof) coordinates writes. [Reporter](https://github.com/Living-Proof-Labs/livingproof-reporter) reads results. [GitHub Actions storage](https://github.com/Living-Proof-Labs/livingproof-results-github-actions) implements the same contract.
