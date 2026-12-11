# Changelog

All notable changes to `stackchan-adapters` are documented here.

## [0.3.1] - 2026-12-11
### Changed
- `MetMalaysiaClient.fetch_warnings()` and `parse_metmalaysia_warnings()` now return all nationwide warnings when `target_regions` is omitted (pass `target_regions=(...)` to filter to specific regions).
- `parse_payment_notification()` now accepts optional `incoming_keywords` and `reject_keywords` overrides for custom banks or languages.
- Generalized Spotify Connect error wording to remove cafe-specific phrasing.

### Added
- `CONTRIBUTING.md`, `CHANGELOG.md`, and GitHub issue/PR templates for forkers and contributors.
- `examples/fastapi_pos_webhook_app.py` showing end-to-end integration of `VirtualEscposPrinterServer`, `DuitNowQRProvider`, `parse_payment_notification`, and `LoyverseClient`.
- Forking, submodule, and custom-adapter integration guides in `README.md`.

## [0.3.0] - 2026-12-11
### Added
- First public standalone release on GitHub.
- Bundled `duitnow_emv` directly inside root `pyproject.toml` for 1-command installation while preserving standalone `#subdirectory=duitnow_emv` zero-dependency installs.
- Added `[escpos-ocr]`, `[all]`, and `[dev]` optional extras, `py.typed` markers, and Python 3.11+ support.
- Added `raster_ocr_fn` parameter to `VirtualEscposPrinterServer` for cross-platform OCR (Linux/macOS/Raspberry Pi).
- Added standalone unit tests (`tests/test_adapters.py`), runnable `examples/`, and cross-platform GitHub Actions CI.
