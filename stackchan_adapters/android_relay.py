"""Zero-fee Android Notification Relay parser for Touch 'n Go eWallet & Malaysian DuitNow pushes."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_AMOUNT_RE = re.compile(r"(?:RM|MYR)\s*(\d+(?:,\d{3})*(?:\.\d{1,2})?)", re.IGNORECASE)
_SENDER_RE = re.compile(r"(?:from|daripada|来自)\s+([A-Za-z0-9\u4e00-\u9fff ._-]{2,40})", re.IGNORECASE)


@dataclass(frozen=True)
class ParsedPaymentNotification:
    amount: float
    provider_hint: str
    sender: str
    raw_text: str


def parse_payment_notification(payload: dict[str, Any]) -> ParsedPaymentNotification | None:
    """Extract MYR payment amount and source from an Android Tasker/MacroDroid/NotificationRelay POST."""
    raw_text = str(payload.get("text") or payload.get("message") or "").strip()
    amount: float | None = None

    if payload.get("amount") is not None:
        try:
            amount = round(float(payload["amount"]), 2)
        except (TypeError, ValueError):
            amount = None

    if amount is None and raw_text:
        m = _AMOUNT_RE.search(raw_text)
        if m:
            amount = round(float(m.group(1).replace(",", "")), 2)

    if amount is None or amount <= 0:
        return None

    lower = (str(payload.get("app", "")) + " " + raw_text).lower()
    if "touch" in lower or "tng" in lower:
        provider = "tng_ewallet"
    elif "duitnow" in lower:
        provider = "duitnow"
    elif "maybank" in lower or "mae" in lower:
        provider = "maybank_mae"
    else:
        provider = "bank_relay"

    sm = _SENDER_RE.search(raw_text)
    sender = sm.group(1).strip() if sm else ""
    return ParsedPaymentNotification(amount=amount, provider_hint=provider, sender=sender, raw_text=raw_text)


def format_ringgit_speech(amount: float, *, language: str = "bilingual") -> str:
    """Format an exact MYR payment amount into crisp natural spoken English, Mandarin, or bilingual."""
    amt = round(float(amount), 2)
    ringgit = int(amt)
    sen = int(round((amt - ringgit) * 100))

    if sen == 0:
        en = f"Received {ringgit} ringgit! Thank you!"
        zh = f"收到{ringgit}令吉，谢谢！"
    else:
        en = f"Received {ringgit} ringgit {sen} sen! Thank you!"
        zh = f"收到{ringgit}令吉{sen}仙，谢谢！"

    lang = language.lower()
    if lang.startswith("zh"):
        return zh
    if lang.startswith("en"):
        return en
    return f"{en} {zh}"


def format_mismatch_speech(paid: float, expected: float, *, language: str = "en") -> str:
    """Format exact underpayment or overpayment voice warning for Static QR Mode Z3."""
    diff = round(expected - paid, 2)
    if diff > 0:
        en = f"Payment mismatch: received RM {paid:.2f}, short of RM {diff:.2f}."
        zh = f"付款金额不符，收到 {paid:.2f} 令吉，还差 {diff:.2f} 令吉。"
    else:
        over = abs(diff)
        en = f"Payment notice: received RM {paid:.2f}, overpaid by RM {over:.2f}."
        zh = f"付款提醒，收到 {paid:.2f} 令吉，多付了 {over:.2f} 令吉。"

    if language.lower().startswith("zh"):
        return zh
    if language.lower().startswith("en"):
        return en
    return f"{en} {zh}"
