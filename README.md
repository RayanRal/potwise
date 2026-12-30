# Potwise

[![ci](https://github.com/RayanRal/potwise/actions/workflows/ci.yml/badge.svg)](https://github.com/RayanRal/potwise/actions/workflows/ci.yml)

A personal spending tracker and budget planner that runs locally. Early days: so far there is only a skeleton.

## Development

Requires [uv](https://docs.astral.sh/uv/).

```bash
make sync
make run
```

The app runs at http://127.0.0.1:8000. Use `make lint`, `make typecheck` and `make test` to run the CI checks.

## Data

Bank statements and databases are ignored by git and must never be committed. Tests should use made-up data only.
