# Tests

Install `requirements-dev.txt`, then run:

```sh
python -m unittest discover -s tests -q
```

Small captured PDP parser fixtures under `tests/fixtures/` are versioned. API credentials, provider raw responses, downloaded media and generated research/demo output under `validation/`, `output/`, `research/` stay local and are not versioned.

Tests that require those local datasets are explicitly skipped in a fresh clone; the self-contained parser, security, auth, budgets and web tests still run. On the original workspace all 44 tests pass with the real cached datasets available. No test needs live API requests or credentials. Missing raw datasets must not be replaced with invented data to claim a live validation success.
