# Contributing to `kap-client`

Thank you for your interest in contributing to `kap-client`!

## Development Setup

```bash
git clone https://github.com/semudu/kap-client.git
cd kap-client
python -m venv .venv
# Linux / macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

## Checks Before Opening a PR

All unit tests run offline using mocked HTTP responses (`pytest-httpx`).

```bash
ruff check src tests examples
ruff format --check src tests examples
mypy src
pytest -v
```

## Guidelines

- Keep the library synchronous, minimal-dependency (`httpx`, `pydantic`), and strictly typed (`mypy --strict`).
- Preserve backward compatibility in public signatures and frozen Pydantic models.
- Never commit live credentials or temporary scratch scripts.
- Add unit tests for every new feature or bug fix in `tests/`.
- Update `README.md`, `README.tr.md`, and `LLM_USAGE.md` when changing public APIs.
