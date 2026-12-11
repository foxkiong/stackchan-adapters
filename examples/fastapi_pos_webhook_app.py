"""Example: Minimal FastAPI integration wiring Virtual ESC/POS + DuitNow QR + Android Relay + Loyverse.

Install FastAPI + Uvicorn in your own app environment to run:
    pip install fastapi uvicorn "git+https://github.com/foxkiong/stackchan-adapters.git@v0.3.1"
    uvicorn examples.fastapi_pos_webhook_app:app --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Header, HTTPException

from stackchan_adapters import (
    DuitNowQRProvider,
    LoyverseClient,
    ParsedEscposBill,
    VirtualEscposPrinterServer,
    format_mismatch_speech,
    format_ringgit_speech,
    parse_payment_notification,
)

# Configure via environment variables in your own project
STATIC_DUITNOW_QR = os.getenv("DUITNOW_STATIC_QR", "")
LOYVERSE_API_TOKEN = os.getenv("LOYVERSE_API_TOKEN", "")
RELAY_TOKEN = os.getenv("PAYMENT_RELAY_TOKEN", "change-me")
ESCPOS_PORT = int(os.getenv("ESCPOS_PRINTER_PORT", "9100"))
ESCPOS_PASSTHROUGH_HOST = os.getenv("ESCPOS_PASSTHROUGH_HOST", "")

state: dict[str, Any] = {
    "pending_amount": None,
    "active_qr": None,
    "last_event": "idle",
}

qr_provider = DuitNowQRProvider(STATIC_DUITNOW_QR, mode="static_z3") if STATIC_DUITNOW_QR else None
loyverse = LoyverseClient(api_token=LOYVERSE_API_TOKEN)


async def on_print_bill(_raw: bytes, peer_ip: str, parsed: ParsedEscposBill | None) -> None:
    """Triggered whenever your POS prints a bill to TCP port 9100."""
    if parsed is None or parsed.is_test_print or parsed.is_cash_receipt or parsed.is_refund:
        return
    state["pending_amount"] = parsed.total_amount
    state["active_qr"] = (
        qr_provider.generate_qr(parsed.total_amount, reference=parsed.ticket_ref).qr_payload
        if qr_provider
        else None
    )
    state["last_event"] = f"bill_from_{peer_ip}_RM_{parsed.total_amount:.2f}"


printer = VirtualEscposPrinterServer(
    host="0.0.0.0",
    port=ESCPOS_PORT,
    on_job=on_print_bill,
    passthrough_host=ESCPOS_PASSTHROUGH_HOST,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await printer.start()
    try:
        yield
    finally:
        await printer.stop()
        await loyverse.close()


app = FastAPI(title="POS + DuitNow Integration Demo", lifespan=lifespan)


@app.get("/checkout/current")
async def current_checkout() -> dict[str, Any]:
    """Frontend / kiosk display polls or subscribes to show the active QR."""
    return state


@app.get("/menu")
async def get_menu() -> dict[str, Any]:
    """Read-only Loyverse catalog lookup."""
    items = await loyverse.fetch_catalog()
    return {"count": len(items), "items": [{"name": i.name, "category": i.category, "price": i.price} for i in items]}


@app.post("/webhooks/payment")
async def payment_notification(
    payload: dict[str, Any],
    x_webhook_token: str = Header(default=""),
) -> dict[str, Any]:
    """Receive Android MacroDroid/Tasker payment notifications and verify against pending bill."""
    if x_webhook_token != RELAY_TOKEN:
        raise HTTPException(status_code=401, detail="Invalid webhook token")

    parsed = parse_payment_notification(payload)
    if parsed is None:
        return {"status": "ignored"}

    expected = state["pending_amount"]
    if expected is not None and abs(parsed.amount - expected) > 0.01:
        return {
            "status": "mismatch",
            "expected": expected,
            "paid": parsed.amount,
            "speech": format_mismatch_speech(parsed.amount, expected, language="en"),
        }

    state["pending_amount"] = None
    state["active_qr"] = None
    state["last_event"] = f"paid_RM_{parsed.amount:.2f}"
    return {
        "status": "paid",
        "amount": parsed.amount,
        "provider": parsed.provider_hint,
        "speech": format_ringgit_speech(parsed.amount, language="bilingual"),
    }
