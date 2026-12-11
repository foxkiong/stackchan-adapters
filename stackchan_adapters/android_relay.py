"""Zero-fee Android Notification Relay parser for Touch 'n Go eWallet & Malaysian DuitNow pushes."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_AMOUNT_RE = re.compile(r"(?:RM|MYR)\s*(\d+(?:,\d{3})*(?:\.\d{1,2})?)", re.IGNORECASE)
_SENDER_RE = re.compile(r"(?:from|daripada|来自)\s+([A-Za-z0-9\u4e00-\u9fff ._-]{2,40})", re.IGNORECASE)

_REJECT_KEYWORDS = (
    "you paid",
    "paid to",
    "you sent",
    "sent to",
    "transferred to",
    "debited",
    "deducted",
    "withdrawal",
    "cashback",
    "voucher",
    "promo",
    "chance to win",
    "win rm",
    "reload",
    "top up",
    "bill payment",
    "bayar kepada",
    "ditolak",
)

_INCOMING_KEYWORDS = (
    "received",
    "credited",
    "incoming",
    "payment received",
    "payment of",
    "duitnow qr payment",
    "diterima",
    "terima",
    "menerima",
    "dikreditkan",
    "masuk",
    "收到",
    "入账",
    "收款",
)


@dataclass(frozen=True)
class ParsedPaymentNotification:
    amount: float
    provider_hint: str
    sender: str
    raw_text: str


def parse_payment_notification(
    payload: dict[str, Any],
    *,
    incoming_keywords: tuple[str, ...] = _INCOMING_KEYWORDS,
    reject_keywords: tuple[str, ...] = _REJECT_KEYWORDS,
) -> ParsedPaymentNotification | None:
    """Extract incoming MYR payment amount and source from an Android MacroDroid/Tasker POST."""
    title = str(payload.get("title") or "").strip()
    body = str(payload.get("text") or payload.get("message") or "").strip()
    raw_text = " ".join(part for part in (title, body) if part).strip()
    amount: float | None = None
    explicit_amount = False

    if payload.get("amount") is not None:
        try:
            amount = round(float(payload["amount"]), 2)
            explicit_amount = True
        except (TypeError, ValueError):
            amount = None

    if amount is None and raw_text:
        lower_raw = raw_text.lower()
        if any(bad in lower_raw for bad in reject_keywords):
            return None
        if not any(good in lower_raw for good in incoming_keywords):
            return None
        m = _AMOUNT_RE.search(raw_text)
        if m:
            amount = round(float(m.group(1).replace(",", "")), 2)

    if amount is None or amount <= 0:
        return None

    lower = (str(payload.get("app", "")) + " " + raw_text).lower()
    if "touch" in lower or "tng" in lower:
        provider = "tng_ewallet"
    elif "maybank" in lower or "mae" in lower:
        provider = "maybank_mae"
    elif "duitnow" in lower:
        provider = "duitnow"
    elif "cimb" in lower:
        provider = "cimb"
    elif "public bank" in lower or "pbe" in lower:
        provider = "public_bank"
    elif "hong leong" in lower or "hlb" in lower:
        provider = "hlb"
    elif "rhb" in lower:
        provider = "rhb"
    elif "gxbank" in lower:
        provider = "gxbank"
    elif "boost" in lower:
        provider = "boost"
    elif "grab" in lower:
        provider = "grabpay"
    else:
        provider = "bank_relay"

    sm = _SENDER_RE.search(raw_text) if not explicit_amount or raw_text else None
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
