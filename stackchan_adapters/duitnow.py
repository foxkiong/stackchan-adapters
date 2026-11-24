"""Thin DuitNow QR adapter binding standalone pure-Python duitnow_emv to PaymentProvider workflows."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from duitnow_emv import build_dynamic_qr, inspect_duitnow_qr, verify_crc


@dataclass(frozen=True)
class GeneratedPaymentQR:
    qr_payload: str
    amount: float
    mode: Literal["static_z3", "dynamic_z1"]
    amount_locked_in_qr: bool
    display_title: str


class PaymentQRProvider(Protocol):
    def generate_qr(self, amount: float, reference: str = "") -> GeneratedPaymentQR: ...


class DuitNowQRProvider:
    """Zero-fee DuitNow QR provider supporting Mode Z3 (locked default) and Mode Z1 (EMVCo Tag 54)."""

    def __init__(
        self,
        static_merchant_qr: str,
        *,
        mode: Literal["static_z3", "dynamic_z1"] = "static_z3",
        validate_source_crc: bool = True,
    ) -> None:
        cleaned = static_merchant_qr.strip()
        if validate_source_crc and not verify_crc(cleaned):
            raise ValueError("Configured static_merchant_qr failed EMVCo CRC-16 validation.")
        self.static_merchant_qr = cleaned
        self.mode = mode
        self.inspection = inspect_duitnow_qr(cleaned)

    def generate_qr(self, amount: float, reference: str = "") -> GeneratedPaymentQR:
        amt = round(float(amount), 2)
        if amt <= 0:
            raise ValueError(f"Payment amount must be positive, got {amount}.")

        if self.mode == "dynamic_z1":
            payload = build_dynamic_qr(
                self.static_merchant_qr,
                amt,
                point_of_initiation="12",
                bill_number=reference[:25] if reference else None,
            )
            return GeneratedPaymentQR(
                qr_payload=payload,
                amount=amt,
                mode="dynamic_z1",
                amount_locked_in_qr=True,
                display_title=f"PAY RM {amt:.2f}",
            )

        # Mode Z3 (Field-verified zero-fee default): unmodified official static DuitNow QR + bold amount banner
        return GeneratedPaymentQR(
            qr_payload=self.static_merchant_qr,
            amount=amt,
            mode="static_z3",
            amount_locked_in_qr=False,
            display_title=f"PAY RM {amt:.2f}",
        )
