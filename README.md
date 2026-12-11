# stackchan-adapters

Open-source (MIT) Python adapters built for [Stack-chan](https://github.com/stack-chan/stack-chan) and usable completely standalone in any Python 3.11+ project.

Includes the zero-dependency `duitnow_emv` EMVCo MPM QR library bundled out of the box.

## Installation

Install directly from GitHub (bundles both `stackchan_adapters` and `duitnow_emv`):

```bash
pip install "git+https://github.com/foxkiong/stackchan-adapters.git@v0.3.1"
```

With optional Graphic-mode ESC/POS raster decoding (`pillow` + `numpy`):

```bash
pip install "stackchan-adapters[escpos-ocr] @ git+https://github.com/foxkiong/stackchan-adapters.git@v0.3.1"
```

Need **only** the pure-Python zero-dependency DuitNow EMVCo QR library (`duitnow_emv`)?

```bash
pip install "git+https://github.com/foxkiong/stackchan-adapters.git@v0.3.1#subdirectory=duitnow_emv"
```

## Included Modules

| Module | What it does | Extra dependencies |
| --- | --- | --- |
| `duitnow_emv` | Pure-Python EMVCo MPM TLV parser, Tag 54 amount injection, and CRC-16/CCITT-FALSE validator (supports PayNet `000201` and `000202`) | None |
| `stackchan_adapters.duitnow` | Static QR (Mode Z3) and dynamic Tag 54 QR (Mode Z1) provider | `duitnow_emv` (bundled) |
| `stackchan_adapters.escpos_bill` | Async TCP port 9100 virtual ESC/POS receipt/bill printer with optional physical thermal printer pass-through and Graphic-mode OCR hook | `[escpos-ocr]` for raster decoding |
| `stackchan_adapters.android_relay` | Parses incoming Touch 'n Go eWallet / Malaysian bank payment notifications (filters outgoing/promo spam) + EN/ZH ringgit speech formatters | None |
| `stackchan_adapters.loyverse` | Async Loyverse POS REST v1.0 catalog client (auto-paginated) + HMAC-SHA1 webhook verification | `httpx` |
| `stackchan_adapters.metmalaysia` | Async METMalaysia Open Data (`data.gov.my`) regional weather warning client + stdlib RSS/Atom parser | `httpx` |
| `stackchan_adapters.spotify` | Async Spotify Web API & Spotify Connect playback control with automatic OAuth token refresh | `httpx` |

---

## Quickstart Snippets

### 1. DuitNow EMVCo QR (`duitnow_emv` & `DuitNowQRProvider`)

```python
from duitnow_emv import inspect_duitnow_qr
from stackchan_adapters import DuitNowQRProvider

static_qr = "000201010211..."  # Your official PayNet DuitNow static QR string
info = inspect_duitnow_qr(static_qr)
print(info.merchant_name, info.crc_valid)

# Mode Z3 (unmodified static QR + display banner) or mode="dynamic_z1" (EMVCo Tag 54 amount)
provider = DuitNowQRProvider(static_qr, mode="static_z3")
qr = provider.generate_qr(18.50, reference="ORD-101")
print(qr.display_title, qr.qr_payload)
```

### 2. Virtual LAN ESC/POS Bill Printer (`VirtualEscposPrinterServer`)

Point any POS app's Ethernet printer setting (e.g., Loyverse **Print Bill**) to your host IP on port `9100`:

```python
import asyncio
from stackchan_adapters import ParsedEscposBill, VirtualEscposPrinterServer

async def on_bill(raw_bytes: bytes, peer_ip: str, parsed: ParsedEscposBill | None) -> None:
    if parsed and not parsed.is_cash_receipt and not parsed.is_refund:
        print(f"Bill from {peer_ip}: RM {parsed.total_amount:.2f} (ref={parsed.ticket_ref})")

async def main() -> None:
    server = VirtualEscposPrinterServer(
        host="0.0.0.0",
        port=9100,
        on_job=on_bill,
        passthrough_host="",  # Optional: mirror raw bytes to a real Ethernet printer IP
    )
    await server.start()
    await asyncio.Event().wait()

asyncio.run(main())
```

**Cross-platform Graphic-mode OCR note:** By default, raster (`GS v 0`) receipts use Windows WinRT OCR. On Linux, macOS, or Raspberry Pi, pass your own `raster_ocr_fn` (for example with `pytesseract`):

```python
import io
from PIL import Image
import pytesseract
from stackchan_adapters import VirtualEscposPrinterServer

def tesseract_ocr(png_bytes: bytes) -> str:
    return pytesseract.image_to_string(Image.open(io.BytesIO(png_bytes)))

server = VirtualEscposPrinterServer(port=9100, on_job=on_bill, raster_ocr_fn=tesseract_ocr)
```

### 3. Android Payment Notification Relay (`android_relay`)

```python
from stackchan_adapters import format_ringgit_speech, parse_payment_notification

parsed = parse_payment_notification({
    "title": "Touch 'n Go eWallet",
    "text": "You have received RM 28.50 from ALEX via DuitNow QR",
})
if parsed:
    print(parsed.amount, parsed.provider_hint)
    print(format_ringgit_speech(parsed.amount, language="bilingual"))
```

### 4. Loyverse POS Catalog Sync (`LoyverseClient`)

```python
import asyncio
from stackchan_adapters import LoyverseClient

async def main() -> None:
    client = LoyverseClient(api_token="YOUR_LOYVERSE_PAT")
    try:
        items = await client.fetch_catalog()
        for item in items:
            print(f"[{item.category}] {item.name}: RM {item.price:.2f}")
    finally:
        await client.close()

asyncio.run(main())
```

### 5. METMalaysia Weather Alerts & RSS (`MetMalaysiaClient`)

```python
import asyncio
from stackchan_adapters import MetMalaysiaClient

async def main() -> None:
    client = MetMalaysiaClient()
    try:
        alerts = await client.fetch_warnings(target_regions=("selangor", "kuala lumpur"))
        for alert in alerts:
            print(alert.severity, alert.heading)
    finally:
        await client.close()

asyncio.run(main())
```

### 6. Spotify Connect Playback (`SpotifyConnectClient`)

```python
import asyncio
from stackchan_adapters import SpotifyConnectClient

async def main() -> None:
    sp = SpotifyConnectClient(
        client_id="YOUR_CLIENT_ID",
        client_secret="YOUR_CLIENT_SECRET",
        refresh_token="YOUR_REFRESH_TOKEN",
        device_name="Cafe Speaker",
    )
    try:
        device = await sp.resolve_device()
        tracks = await sp.search("bossa nova coffee", item_type="track", limit=1)
        if tracks:
            await sp.play_uri(tracks[0].uri, device_id=device.device_id)
    finally:
        await sp.close()

asyncio.run(main())
```

## Integrating Into Your Own Project

Every adapter is framework-agnostic (no FastAPI, database, or Stack-chan dependency required). Choose the integration style that fits your team:

```mermaid
flowchart LR
    POS["POS App (ESC/POS TCP 9100)"] --> ESC["VirtualEscposPrinterServer"]
    PHONE["Android Relay (MacroDroid/Tasker)"] --> RELAY["parse_payment_notification"]
    ESC --> APP["Your App (FastAPI / Flask / Kiosk / Robot)"]
    RELAY --> APP
    APP --> QR["DuitNowQRProvider / duitnow_emv"]
    APP --> LOY["LoyverseClient"]
    APP --> MET["MetMalaysiaClient"]
    APP --> SP["SpotifyConnectClient"]
```

### Option 1: Pin in `pyproject.toml` (or point to your own fork)

```toml
[project]
dependencies = [
    "stackchan-adapters @ git+https://github.com/foxkiong/stackchan-adapters.git@v0.3.1",
]
```

If you fork this repo to customize parsers or add your own POS/payment adapter, replace `foxkiong` with your GitHub username and pin a tag or commit SHA.

### Option 2: Embed as a Git Submodule

```bash
git submodule add https://github.com/<your-username>/stackchan-adapters.git submodules/stackchan-adapters
pip install -e "./submodules/stackchan-adapters"
```

Pull upstream fixes into your fork at any time:

```bash
git remote add upstream https://github.com/foxkiong/stackchan-adapters.git
git fetch upstream && git merge upstream/main
```

### Option 3: Extend Without Modifying Library Internals

- **Custom QR provider:** Implement the `PaymentQRProvider` protocol (`generate_qr(amount, reference) -> GeneratedPaymentQR`) to swap in PromptPay, PayNow, QRIS, or Stripe without changing your checkout flow.
- **Shared HTTP pools & mocking:** Pass `http_client=httpx.AsyncClient(...)` into `LoyverseClient`, `MetMalaysiaClient`, or `SpotifyConnectClient` to reuse connection pools or inject `httpx.MockTransport` in tests.
- **Custom OCR engine:** Pass `raster_ocr_fn` into `VirtualEscposPrinterServer` or `parse_escpos_bill`.
- **Custom bank/eWallet notification rules:** Pass `incoming_keywords` and `reject_keywords` into `parse_payment_notification`.
- **Nationwide vs regional weather:** Call `await met.fetch_warnings()` for all Malaysia warnings, or pass `target_regions=("penang", "kedah")` to filter.

## Runnable Examples

- [examples/fastapi_pos_webhook_app.py](examples/fastapi_pos_webhook_app.py) — Full FastAPI app wiring Virtual ESC/POS Print Bill + DuitNow QR + Android Relay + Loyverse menu.
- [examples/duitnow_qr_demo.py](examples/duitnow_qr_demo.py) — Inspect and generate static (Mode Z3) and dynamic Tag 54 (Mode Z1) DuitNow QR payloads.
- [examples/virtual_escpos_printer.py](examples/virtual_escpos_printer.py) — Standalone TCP port 9100 virtual receipt printer listener.

## Development, Forking & Contributing

```bash
pip install -e ".[dev]"
pytest -q
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for adapter design rules and PR guidelines, and [CHANGELOG.md](CHANGELOG.md) for release history.

## License

MIT — see [LICENSE](LICENSE).
