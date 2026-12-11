# Contributing to stackchan-adapters

Thank you for forking or contributing to `stackchan-adapters`! This repository is designed to stay small, dependency-light, and easy to integrate into any Python project (Stack-chan or otherwise).

## Quick Local Setup

```bash
git clone https://github.com/<your-username>/stackchan-adapters.git
cd stackchan-adapters
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows:     .venv\Scripts\activate
pip install -e ".[dev]"
pytest -q
```

## Adapter Design Rules

Keep every adapter reusable across projects:

1. **Zero framework lock-in:** Never import `stackchan_brain`, FastAPI, Flask, or database layers inside `stackchan_adapters/`. Return plain Python `dataclass(frozen=True)` models and expose pure functions or async clients.
2. **Minimal dependencies:** Use the Python standard library + `httpx` only for core adapters. Any heavier dependency (OCR, image processing, hardware SDKs) must be lazily imported and declared under `[project.optional-dependencies]` in `pyproject.toml`.
3. **Injectable HTTP clients & hooks:** Accept `http_client: httpx.AsyncClient | None = None` on network clients so callers can share connection pools and write deterministic unit tests with `httpx.MockTransport`.
4. **No hardcoded tenant/region lock-in:** Keep regional filters, device names, and keyword lists configurable via arguments with sensible generic defaults.
5. **Typed & tested:** Add type annotations (`from __future__ import annotations`), export public symbols in `stackchan_adapters/__init__.py`, and include offline unit tests in `tests/` (never commit live API tokens or real merchant QR strings).

## Forking & Staying in Sync With Upstream

If you maintain a fork integrated into your own project (via submodule or `pip install git+...`):

```bash
git remote add upstream https://github.com/foxkiong/stackchan-adapters.git
git fetch upstream
git rebase upstream/main   # or: git merge upstream/main
```

Keeping your custom app wiring in your own repo (or a new adapter file under `stackchan_adapters/`) minimizes merge conflicts when pulling upstream fixes.

## Pull Request Checklist

- [ ] `pytest -q` passes locally.
- [ ] New public classes/functions are typed and exported in `stackchan_adapters/__init__.py`.
- [ ] Optional dependencies (if any) are declared in `pyproject.toml` and lazily imported.
- [ ] `README.md` includes a short copy-paste usage snippet for new adapters or breaking changes.
- [ ] No real API keys, tokens, or merchant QR payloads are included in code or tests.
