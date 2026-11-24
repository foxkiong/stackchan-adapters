"""EMVCo Merchant-Presented Mode (MPM) TLV parser, CRC16, and DuitNow QR builder.

Implements EMVCo QR Code Specification for Payment Systems (Merchant-Presented Mode):
- Strict 2-digit Tag, 2-digit Length, Value (TLV) decoding & encoding
- CRC-16/CCITT-FALSE (polynomial 0x1021, initial value 0xFFFF) on Tag 63
- Malaysian DuitNow QR structural inspection (Tag 53=458 MYR, Tag 58=MY)
- Safe Tag 54 (Transaction Amount) & optional Tag 62-01 (Bill Number) injection
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

CRC_TAG = "63"
CRC_PREFIX = "6304"
MYR_CURRENCY_CODE = "458"
MY_COUNTRY_CODE = "MY"


class EMVError(ValueError):
    """Raised when an EMVCo QR payload or parameter is malformed."""


@dataclass(frozen=True)
class TLVField:
    """Single EMVCo Tag-Length-Value data object."""

    tag: str
    value: str

    def encode(self) -> str:
        if len(self.tag) != 2 or not self.tag.isdigit():
            raise EMVError(f"Invalid EMV tag '{self.tag}': must be 2 ASCII digits.")
        length = len(self.value)
        if length > 99:
            raise EMVError(f"Tag '{self.tag}' value length {length} exceeds EMV max of 99.")
        return f"{self.tag}{length:02d}{self.value}"


@dataclass(frozen=True)
class DuitNowInspection:
    """Sanitized structural summary of an EMVCo / DuitNow QR payload."""

    payload_format: str
    point_of_initiation: str  # "11" = Static, "12" = Dynamic
    currency_code: str
    country_code: str
    merchant_name: str
    merchant_city: str
    amount: str | None
    has_tag_62: bool
    tag_62_subtags: tuple[str, ...]
    merchant_account_tags: tuple[str, ...]
    crc_valid: bool
    is_malaysia_duitnow: bool
    total_length: int


def crc16_ccitt_false(payload_without_crc_value: str) -> str:
    """Compute EMVCo CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF) as 4 uppercase hex chars."""
    crc = 0xFFFF
    for byte in payload_without_crc_value.encode("utf-8"):
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return f"{crc:04X}"


def parse_tlv(payload: str) -> list[TLVField]:
    """Parse an EMVCo TLV string into an ordered list of TLVField objects."""
    if not payload or not isinstance(payload, str):
        raise EMVError("Payload must be a non-empty string.")

    fields: list[TLVField] = []
    idx = 0
    total = len(payload)

    while idx < total:
        if idx + 4 > total:
            raise EMVError(f"Truncated TLV header at offset {idx}.")
        tag = payload[idx : idx + 2]
        len_str = payload[idx + 2 : idx + 4]
        if not tag.isdigit() or not len_str.isdigit():
            raise EMVError(f"Non-numeric TLV tag/length '{payload[idx:idx+4]}' at offset {idx}.")
        length = int(len_str)
        val_start = idx + 4
        val_end = val_start + length
        if val_end > total:
            raise EMVError(
                f"Tag '{tag}' declares length {length}, but only {total - val_start} chars remain."
            )
        fields.append(TLVField(tag=tag, value=payload[val_start:val_end]))
        idx = val_end

    return fields


def encode_tlv(fields: list[TLVField]) -> str:
    """Serialize an ordered list of TLVField objects back into an EMVCo string."""
    return "".join(f.encode() for f in fields)


def verify_crc(payload: str) -> bool:
    """Return True iff payload ends with a valid Tag 63 CRC-16/CCITT-FALSE checksum."""
    try:
        fields = parse_tlv(payload)
    except EMVError:
        return False
    if not fields or fields[-1].tag != CRC_TAG or len(fields[-1].value) != 4:
        return False
    prefix = payload[:-4]
    if not prefix.endswith(CRC_PREFIX):
        return False
    expected = crc16_ccitt_false(prefix)
    return fields[-1].value.upper() == expected


def inspect_duitnow_qr(payload: str) -> DuitNowInspection:
    """Decode and inspect a DuitNow / EMVCo QR string without exposing raw account IDs."""
    cleaned = payload.strip()
    fields = parse_tlv(cleaned)
    by_tag = {f.tag: f.value for f in fields}

    merchant_tags = tuple(f.tag for f in fields if 26 <= int(f.tag) <= 51)
    tag_62_subtags: tuple[str, ...] = ()
    if "62" in by_tag:
        try:
            tag_62_subtags = tuple(sub.tag for sub in parse_tlv(by_tag["62"]))
        except EMVError:
            tag_62_subtags = ()

    currency = by_tag.get("53", "")
    country = by_tag.get("58", "")
    is_my_duitnow = (
        by_tag.get("00") in ("01", "02")
        and currency == MYR_CURRENCY_CODE
        and country.upper() == MY_COUNTRY_CODE
        and len(merchant_tags) > 0
    )

    return DuitNowInspection(
        payload_format=by_tag.get("00", ""),
        point_of_initiation=by_tag.get("01", ""),
        currency_code=currency,
        country_code=country,
        merchant_name=by_tag.get("59", ""),
        merchant_city=by_tag.get("60", ""),
        amount=by_tag.get("54"),
        has_tag_62="62" in by_tag,
        tag_62_subtags=tag_62_subtags,
        merchant_account_tags=merchant_tags,
        crc_valid=verify_crc(cleaned),
        is_malaysia_duitnow=is_my_duitnow,
        total_length=len(cleaned),
    )


def _format_amount(amount: float | int | str | Decimal) -> str:
    """Validate and format a positive MYR transaction amount to 2 decimal places."""
    try:
        dec = Decimal(str(amount).strip())
    except (InvalidOperation, ValueError) as exc:
        raise EMVError(f"Invalid transaction amount: {amount!r}") from exc

    if not dec.is_finite() or dec <= Decimal("0"):
        raise EMVError(f"Transaction amount must be positive, got {amount!r}.")

    formatted = str(dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    if len(formatted) > 13:
        raise EMVError(f"Formatted amount '{formatted}' exceeds EMVCo 13-char Tag 54 limit.")
    return formatted


def _upsert_tag_62_bill_number(existing_tag_62: str | None, bill_number: str) -> str:
    """Preserve existing Tag 62 sub-tags and insert/replace sub-tag 01 (Bill Number)."""
    clean_ref = bill_number.strip()
    if not clean_ref or len(clean_ref) > 25:
        raise EMVError("Bill number must be 1..25 characters.")

    subfields: list[TLVField] = []
    if existing_tag_62:
        subfields = [sf for sf in parse_tlv(existing_tag_62) if sf.tag != "01"]
    subfields.insert(0, TLVField(tag="01", value=clean_ref))
    return encode_tlv(subfields)


def build_dynamic_qr(
    base_payload: str,
    amount: float | int | str | Decimal,
    *,
    point_of_initiation: str = "12",
    bill_number: str | None = None,
    require_valid_source_crc: bool = True,
) -> str:
    """Build an amount-embedded EMVCo DuitNow QR payload with recalculated Tag 63 CRC16.

    Args:
        base_payload: Valid EMVCo static (or dynamic) merchant DuitNow QR string.
        amount: Positive MYR amount (e.g. 0.01, 28.5, "28.50").
        point_of_initiation: Tag 01 value ("12" for Dynamic [default], "11" for Static test variant).
        bill_number: Optional Tag 62 sub-tag 01 Bill Number reference (1..25 chars).
        require_valid_source_crc: Reject corrupted input payloads before modifying.
    """
    cleaned = base_payload.strip()
    if point_of_initiation not in ("11", "12"):
        raise EMVError("point_of_initiation must be '11' (static) or '12' (dynamic).")

    if require_valid_source_crc and not verify_crc(cleaned):
        raise EMVError("Source EMVCo payload failed CRC-16 validation.")

    fields = parse_tlv(cleaned)
    if not fields or fields[0].tag != "00":
        raise EMVError("EMVCo payload must start with Tag 00 (Payload Format Indicator).")

    formatted_amount = _format_amount(amount)

    # Strip old Tag 63 (CRC), Tag 54 (Amount), and prepare Tag 01 / Tag 62 updates.
    existing_62: str | None = None
    filtered: list[TLVField] = []
    has_tag_01 = False

    for f in fields:
        if f.tag in (CRC_TAG, "54"):
            continue
        if f.tag == "01":
            has_tag_01 = True
            filtered.append(TLVField(tag="01", value=point_of_initiation))
            continue
        if f.tag == "62":
            existing_62 = f.value
            if bill_number is None:
                filtered.append(f)
            continue
        filtered.append(f)

    if not has_tag_01:
        filtered.insert(1, TLVField(tag="01", value=point_of_initiation))

    # Insert Tag 54 in canonical EMVCo position (immediately after Tag 53 if present, else sorted).
    amount_field = TLVField(tag="54", value=formatted_amount)
    inserted_54 = False
    for i, f in enumerate(filtered):
        if int(f.tag) > 54:
            filtered.insert(i, amount_field)
            inserted_54 = True
            break
    if not inserted_54:
        filtered.append(amount_field)

    # Insert updated Tag 62 (if bill_number requested) in canonical order before Tag 63.
    if bill_number is not None:
        tag_62_val = _upsert_tag_62_bill_number(existing_62, bill_number)
        tag_62_field = TLVField(tag="62", value=tag_62_val)
        inserted_62 = False
        for i, f in enumerate(filtered):
            if int(f.tag) > 62:
                filtered.insert(i, tag_62_field)
                inserted_62 = True
                break
        if not inserted_62:
            filtered.append(tag_62_field)

    body = encode_tlv(filtered) + CRC_PREFIX
    return body + crc16_ccitt_false(body)
