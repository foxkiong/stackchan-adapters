"""Loyverse POS REST v1.0 client and HMAC-SHA1 webhook verification."""

from __future__ import annotations

import base64
import hashlib
import hmac
from dataclasses import dataclass, field
from typing import Any

import httpx


@dataclass(frozen=True)
class CatalogItem:
    item_id: str
    name: str
    category: str
    price: float
    available: bool = True
    description: str = ""
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class LoyverseReceiptEvent:
    receipt_number: str
    total_money: float
    payment_names: tuple[str, ...]
    receipt_type: str
    line_items: tuple[dict[str, Any], ...] = field(default_factory=tuple)


def verify_loyverse_signature(raw_body: bytes, signature_header: str | None, webhook_secret: str) -> bool:
    """Verify X-Loyverse-Signature HMAC-SHA1 (accepts base64 or hex encoding)."""
    if not signature_header or not webhook_secret:
        return False
    digest = hmac.new(webhook_secret.encode("utf-8"), raw_body, hashlib.sha1).digest()
    expected_b64 = base64.b64encode(digest).decode("ascii")
    expected_hex = digest.hex()
    sig = signature_header.strip()
    return hmac.compare_digest(sig, expected_b64) or hmac.compare_digest(sig.lower(), expected_hex.lower())


def parse_receipt_webhook(
    payload: dict[str, Any],
    *,
    trigger_payment_keywords: tuple[str, ...] = ("online", "duitnow", "tng", "touch", "qr", "ewallet"),
) -> list[LoyverseReceiptEvent]:
    """Extract qualifying SALE receipts from a Loyverse receipts.update webhook payload."""
    receipts_raw = payload.get("receipts")
    if receipts_raw is None and "receipt_number" in payload:
        receipts_raw = [payload]

    events: list[LoyverseReceiptEvent] = []
    for rec in receipts_raw or []:
        rec_type = str(rec.get("receipt_type", "SALE")).upper()
        if rec_type != "SALE" or rec.get("cancelled_at"):
            continue
        payments = rec.get("payments") or []
        pay_names = tuple(str(p.get("name") or p.get("type") or "") for p in payments)
        if trigger_payment_keywords and pay_names:
            joined = " ".join(pay_names).lower()
            if not any(kw in joined for kw in trigger_payment_keywords):
                continue

        total = float(rec.get("total_money") or 0.0)
        if total <= 0:
            continue

        events.append(
            LoyverseReceiptEvent(
                receipt_number=str(rec.get("receipt_number") or ""),
                total_money=round(total, 2),
                payment_names=pay_names,
                receipt_type=rec_type,
                line_items=tuple(rec.get("line_items") or ()),
            )
        )
    return events


class LoyverseClient:
    """Async read-only catalog sync client for Loyverse REST API v1.0."""

    def __init__(
        self,
        api_token: str = "",
        *,
        base_url: str = "https://api.loyverse.com/v1.0",
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.api_token = api_token
        self.base_url = base_url.rstrip("/")
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=8.0)

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def fetch_catalog(self) -> list[CatalogItem]:
        """Fetch categories and items from Loyverse API v1.0 (read-only showcase)."""
        if not self.api_token:
            return []

        headers = {"Authorization": f"Bearer {self.api_token}"}

        cat_map: dict[str, str] = {}
        try:
            cat_resp = await self._client.get(f"{self.base_url}/categories", headers=headers)
            if cat_resp.status_code == 200:
                for c in cat_resp.json().get("categories", []):
                    cat_map[str(c["id"])] = str(c.get("name") or "General")
        except Exception:
            pass

        items_resp = await self._client.get(f"{self.base_url}/items", headers=headers)
        items_resp.raise_for_status()

        catalog: list[CatalogItem] = []
        for raw in items_resp.json().get("items", []):
            variants = raw.get("variants") or [{}]
            v0 = variants[0]
            stores = v0.get("stores") or []
            available = True
            price = float(v0.get("default_price") or 0.0)
            if stores:
                available = any(bool(s.get("available_for_sale", True)) for s in stores)
                if price <= 0 and stores[0].get("price") is not None:
                    price = float(stores[0]["price"])

            name = str(raw.get("item_name") or "Item")
            cat_id = str(raw.get("category_id") or "")
            category = str(raw.get("category_name") or cat_map.get(cat_id) or "Menu")
            desc = str(raw.get("description") or "").strip()

            catalog.append(
                CatalogItem(
                    item_id=str(raw["id"]),
                    name=name,
                    category=category,
                    price=round(price, 2),
                    available=available,
                    description=desc,
                    aliases=(name.lower(),),
                )
            )
        return catalog
