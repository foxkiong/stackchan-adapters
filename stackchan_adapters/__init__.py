"""Open-source reusable community adapters for stackchan-brain."""

from stackchan_adapters.android_relay import (
    ParsedPaymentNotification,
    format_mismatch_speech,
    format_ringgit_speech,
    parse_payment_notification,
)
from stackchan_adapters.duitnow import DuitNowQRProvider, GeneratedPaymentQR, PaymentQRProvider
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

__all__ = [
    "CatalogItem",
    "DuitNowQRProvider",
    "GeneratedPaymentQR",
    "LoyverseClient",
    "LoyverseReceiptEvent",
    "MetMalaysiaClient",
    "NewsItem",
    "ParsedPaymentNotification",
    "PaymentQRProvider",
    "WeatherAlert",
    "format_mismatch_speech",
    "format_ringgit_speech",
    "parse_metmalaysia_warnings",
    "parse_payment_notification",
    "parse_receipt_webhook",
    "parse_rss_feed",
    "verify_loyverse_signature",
]
