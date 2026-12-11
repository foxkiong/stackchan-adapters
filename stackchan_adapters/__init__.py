"""Framework-agnostic open-source Python adapters (built for Stack-chan, usable standalone)."""

from stackchan_adapters.android_relay import (
    ParsedPaymentNotification,
    format_mismatch_speech,
    format_ringgit_speech,
    parse_payment_notification,
)
from stackchan_adapters.duitnow import DuitNowQRProvider, GeneratedPaymentQR, PaymentQRProvider
from stackchan_adapters.escpos_bill import (
    ParsedEscposBill,
    VirtualEscposPrinterServer,
    parse_escpos_bill,
    strip_escpos_to_text,
)
from stackchan_adapters.loyverse import (
    CatalogItem,
    LoyverseClient,
    LoyverseReceiptEvent,
    parse_receipt_webhook,
    verify_loyverse_signature,
)
from stackchan_adapters.metmalaysia import (
    MetMalaysiaClient,
    NewsItem,
    WeatherAlert,
    parse_metmalaysia_warnings,
    parse_rss_feed,
)
from stackchan_adapters.spotify import (
    SpotifyAPIError,
    SpotifyConnectClient,
    SpotifyDevice,
    SpotifyItem,
)

__all__ = [
    "CatalogItem",
    "DuitNowQRProvider",
    "GeneratedPaymentQR",
    "LoyverseClient",
    "LoyverseReceiptEvent",
    "MetMalaysiaClient",
    "NewsItem",
    "ParsedEscposBill",
    "ParsedPaymentNotification",
    "PaymentQRProvider",
    "SpotifyAPIError",
    "SpotifyConnectClient",
    "SpotifyDevice",
    "SpotifyItem",
    "VirtualEscposPrinterServer",
    "WeatherAlert",
    "format_mismatch_speech",
    "format_ringgit_speech",
    "parse_escpos_bill",
    "parse_metmalaysia_warnings",
    "parse_payment_notification",
    "parse_receipt_webhook",
    "parse_rss_feed",
    "strip_escpos_to_text",
    "verify_loyverse_signature",
]
