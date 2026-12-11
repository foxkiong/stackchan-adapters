"""Standalone unit tests for all stackchan_adapters modules (zero stackchan-brain dependency)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json

import httpx
import pytest

from duitnow_emv import TLVField, crc16_ccitt_false, encode_tlv
from stackchan_adapters import (
    DuitNowQRProvider,
    LoyverseClient,
    MetMalaysiaClient,
    SpotifyAPIError,
    SpotifyConnectClient,
    VirtualEscposPrinterServer,
    format_mismatch_speech,
    format_ringgit_speech,
    parse_escpos_bill,
    parse_metmalaysia_warnings,
    parse_payment_notification,
    parse_receipt_webhook,
    parse_rss_feed,
    strip_escpos_to_text,
    verify_loyverse_signature,
)


def _sample_static_duitnow_qr() -> str:
    merchant_info = encode_tlv(
        [
            TLVField("00", "MY.PAYNET.DUITNOW"),
            TLVField("01", "01"),
            TLVField("02", "DEMO-MERCHANT-01"),
        ]
    )
    without_crc = (
        encode_tlv(
            [
                TLVField("00", "01"),
                TLVField("01", "11"),
                TLVField("26", merchant_info),
                TLVField("52", "5812"),
                TLVField("53", "458"),
                TLVField("58", "MY"),
                TLVField("59", "DEMO CAFE"),
                TLVField("60", "KUALA LUMPUR"),
            ]
        )
        + "6304"
    )
    return without_crc + crc16_ccitt_false(without_crc)


def test_duitnow_provider_static_and_dynamic_modes() -> None:
    static_qr = _sample_static_duitnow_qr()

    z3 = DuitNowQRProvider(static_qr, mode="static_z3")
    res_z3 = z3.generate_qr(18.50, reference="ORD-101")
    assert res_z3.qr_payload == static_qr
    assert res_z3.amount == 18.50
    assert res_z3.amount_locked_in_qr is False
    assert res_z3.display_title == "PAY RM 18.50"

    z1 = DuitNowQRProvider(static_qr, mode="dynamic_z1")
    res_z1 = z1.generate_qr(18.50, reference="ORD-101")
    assert res_z1.amount_locked_in_qr is True
    assert "540518.50" in res_z1.qr_payload
    assert res_z1.qr_payload != static_qr

    with pytest.raises(ValueError):
        z3.generate_qr(0)


def test_android_relay_parsing_filters_and_speech() -> None:
    incoming = parse_payment_notification(
        {
            "title": "Touch 'n Go eWallet",
            "text": "You have received RM 28.50 from ALEX via DuitNow QR",
        }
    )
    assert incoming is not None
    assert incoming.amount == 28.50
    assert incoming.provider_hint == "tng_ewallet"
    assert incoming.sender == "ALEX via DuitNow QR"

    # Reject outgoing payments and promotional messages
    assert parse_payment_notification({"text": "Touch 'n Go eWallet: You paid RM 28.50 to Cafe"}) is None
    assert parse_payment_notification({"text": "Win RM 50.00 cashback voucher today!"}) is None

    # Custom keyword overrides allow adapting to other banks/languages cleanly
    custom = parse_payment_notification(
        {"text": "BankXYZ: RM 15.00 masuk akaun"},
        incoming_keywords=("masuk akaun",),
    )
    assert custom is not None and custom.amount == 15.00

    assert "28 ringgit 50 sen" in format_ringgit_speech(28.50, language="en").lower()
    assert "28令吉50仙" in format_ringgit_speech(28.50, language="zh")
    assert "short of RM 3.50" in format_mismatch_speech(25.00, 28.50, language="en")
    assert "overpaid by RM 1.50" in format_mismatch_speech(30.00, 28.50, language="en")


def test_escpos_bill_parser_text_and_raster_ocr_hook() -> None:
    raw = (
        b"\x1b@\x1ba\x01DEMO CAFE\n"
        b"Ticket: T-08\n"
        b"1x Iced Latte       RM 13.00\n"
        b"1x Tiramisu         RM 16.00\n"
        b"Total               RM 29.00\n"
        b"\x1dV\x00"
    )
    assert "Total" in strip_escpos_to_text(raw)
    parsed = parse_escpos_bill(raw)
    assert parsed is not None
    assert parsed.total_amount == 29.00
    assert parsed.ticket_ref == "T-08"
    assert parsed.is_bill is True
    assert parsed.is_cash_receipt is False

    # Cash receipts and refunds are flagged appropriately
    cash = parse_escpos_bill(b"Total RM 12.00\nCash RM 20.00\nChange RM 8.00\n")
    assert cash is not None and cash.is_cash_receipt is True

    refund = parse_escpos_bill(b"REFUND\nTotal RM 12.00\n")
    assert refund is not None and refund.is_refund is True

    # Graphic-mode raster payload delegates to custom raster_ocr_fn
    raster_job = b"\x1b@\x1dv0\x00\x02\x00\x02\x00\xff\xff\xff\xff\x1dV\x00"
    ocr_parsed = parse_escpos_bill(
        raster_job,
        raster_ocr_fn=lambda _png: "Bill #B-42\nTotal\nRM 38.OO\n",
    )
    assert ocr_parsed is not None
    assert ocr_parsed.total_amount == 38.00


@pytest.mark.asyncio
async def test_virtual_escpos_printer_server_and_passthrough() -> None:
    forwarded = bytearray()
    got_forward = asyncio.Event()
    got_parsed: list[float] = []
    got_job = asyncio.Event()

    async def _physical_sink(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        forwarded.extend(await reader.read(4096))
        got_forward.set()
        writer.close()
        await writer.wait_closed()

    sink = await asyncio.start_server(_physical_sink, "127.0.0.1", 0)
    sink_port = sink.sockets[0].getsockname()[1]

    async def _on_job(_raw: bytes, _peer_ip: str, parsed) -> None:
        if parsed:
            got_parsed.append(parsed.total_amount)
        got_job.set()

    server = VirtualEscposPrinterServer(
        host="127.0.0.1",
        port=0,
        on_job=_on_job,
        passthrough_host="127.0.0.1",
        passthrough_port=sink_port,
        idle_read_timeout_s=0.1,
    )
    assert await server.start() is True
    try:
        payload = b"\x1b@Bill #T-09\nTotal RM 42.50\n\x1dV\x00"
        _, writer = await asyncio.open_connection("127.0.0.1", server.bound_port)
        writer.write(payload)
        await writer.drain()
        writer.close()
        await writer.wait_closed()

        await asyncio.wait_for(got_job.wait(), timeout=3.0)
        await asyncio.wait_for(got_forward.wait(), timeout=3.0)
        assert got_parsed == [42.50]
        assert bytes(forwarded) == payload
    finally:
        await server.stop()
        sink.close()
        await sink.wait_closed()


@pytest.mark.asyncio
async def test_loyverse_signature_webhook_and_paginated_catalog() -> None:
    body = json.dumps(
        {
            "receipts": [
                {
                    "receipt_number": "1-1001",
                    "receipt_type": "SALE",
                    "total_money": 15.50,
                    "payments": [{"name": "DuitNow QR", "money_amount": 15.50}],
                },
                {
                    "receipt_number": "1-1002",
                    "receipt_type": "SALE",
                    "cancelled_at": "2026-12-01T00:00:00Z",
                    "total_money": 9.00,
                    "payments": [{"name": "Online", "money_amount": 9.00}],
                },
            ]
        }
    ).encode("utf-8")
    secret = "test-secret"
    sig_b64 = base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha1).digest()).decode()
    assert verify_loyverse_signature(body, sig_b64, secret) is True
    assert verify_loyverse_signature(body, "wrong", secret) is False

    events = parse_receipt_webhook(json.loads(body))
    assert len(events) == 1
    assert events[0].receipt_number == "1-1001"
    assert events[0].total_money == 15.50

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/categories"):
            return httpx.Response(200, json={"categories": [{"id": "cat-1", "name": "Coffee"}]})
        if request.url.path.endswith("/items"):
            cursor = request.url.params.get("cursor")
            if not cursor:
                return httpx.Response(
                    200,
                    json={
                        "cursor": "page-2",
                        "items": [
                            {
                                "id": "i1",
                                "item_name": "Latte",
                                "category_id": "cat-1",
                                "variants": [
                                    {"variant_id": "v1", "option1_value": "Hot", "default_price": 10.0, "stores": [{"price": 12.0, "available_for_sale": True}]},
                                    {"variant_id": "v2", "option1_value": "Iced", "default_price": 13.0, "stores": [{"available_for_sale": True}]},
                                ],
                            }
                        ],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "i2",
                            "item_name": "Americano",
                            "category_id": "cat-1",
                            "variants": [{"default_price": 8.0}],
                        }
                    ]
                },
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = LoyverseClient(api_token="pat-test", http_client=http)
        items = await client.fetch_catalog()
    assert [(i.name, i.price, i.category) for i in items] == [
        ("Latte (Hot)", 12.0, "Coffee"),
        ("Latte (Iced)", 13.0, "Coffee"),
        ("Americano", 8.0, "Coffee"),
    ]


@pytest.mark.asyncio
async def test_metmalaysia_warnings_and_rss_parser() -> None:
    records = [
        {
            "heading_en": "Thunderstorm Warning",
            "text_en": "Heavy rain and strong winds over Manjung, Perak.",
            "valid_from": "2026-12-11T08:00:00+08:00",
        },
        {
            "heading_en": "Sunny",
            "text_en": "Clear skies over Sabah.",
        },
    ]
    # Nationwide mode (default when target_regions is omitted) returns all warnings
    all_alerts = parse_metmalaysia_warnings(records)
    assert len(all_alerts) == 2

    alerts = parse_metmalaysia_warnings(records, target_regions=("perak", "manjung"))
    assert len(alerts) == 1
    assert alerts[0].severity == "CRITICAL"
    assert set(alerts[0].matched_regions) == {"perak", "manjung"}

    rss = """<?xml version="1.0"?>
    <rss version="2.0"><channel>
      <item><title>Ferry Schedule Update</title><description>Normal operations.</description><link>https://example.com/1</link></item>
    </channel></rss>"""
    news = parse_rss_feed(rss, source="local")
    assert len(news) == 1 and news[0].title == "Ferry Schedule Update"

    def _met_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=records)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_met_handler)) as http:
        met = MetMalaysiaClient(http_client=http)
        fetched = await met.fetch_warnings(target_regions=("perak",))
    assert len(fetched) == 1


@pytest.mark.asyncio
async def test_spotify_connect_auto_refresh_and_playback() -> None:
    calls: list[tuple[str, str]] = []

    def _spotify_handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, str(request.url)))
        if str(request.url) == "https://accounts.spotify.com/api/token":
            return httpx.Response(200, json={"access_token": "fresh-tok"})
        if request.headers.get("Authorization") == "Bearer expired-tok":
            return httpx.Response(401, json={"error": {"message": "expired"}})
        if request.url.path.endswith("/me/player/devices"):
            return httpx.Response(
                200,
                json={"devices": [{"id": "dev-1", "name": "Cafe Speaker", "type": "Speaker", "is_active": True}]},
            )
        if request.url.path.endswith("/search"):
            return httpx.Response(
                200,
                json={
                    "tracks": {
                        "items": [
                            {
                                "uri": "spotify:track:abc",
                                "name": "Coffee Jazz",
                                "artists": [{"name": "Trio"}],
                                "duration_ms": 180000,
                            }
                        ]
                    }
                },
            )
        if request.url.path.endswith("/me/player/play"):
            return httpx.Response(204)
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_spotify_handler)) as http:
        sp = SpotifyConnectClient(
            access_token="expired-tok",
            client_id="cid",
            client_secret="csec",
            refresh_token="rtok",
            device_name="Cafe Speaker",
            http_client=http,
        )
        dev = await sp.resolve_device()
        assert dev.device_id == "dev-1"
        tracks = await sp.search("coffee jazz", item_type="track", limit=3)
        assert len(tracks) == 1 and tracks[0].uri == "spotify:track:abc"
        await sp.play_uri(tracks[0].uri, device_id=dev.device_id)

    unconfigured = SpotifyConnectClient()
    with pytest.raises(SpotifyAPIError):
        await unconfigured.list_devices()
