"""TC-001: Deterministic contract tests for standalone pure-Python duitnow_emv."""

import ast
from pathlib import Path

import pytest

from duitnow_emv import (
    EMVError,
    TLVField,
    build_dynamic_qr,
    crc16_ccitt_false,
    encode_tlv,
    inspect_duitnow_qr,
    parse_tlv,
    verify_crc,
)


def _make_synthetic_duitnow_static() -> str:
    """Create a synthetic (non-real) Malaysian DuitNow static QR payload with valid CRC."""
    merchant_acct = encode_tlv(
        [
            TLVField("00", "MY.COM.PAYNET.TEST"),
            TLVField("01", "MERCHANT00001234"),
            TLVField("02", "01"),
        ]
    )
    fields = [
        TLVField("00", "01"),
        TLVField("01", "11"),  # Static
        TLVField("26", merchant_acct),
        TLVField("52", "5814"),  # Cafe / Fast Food MCC
        TLVField("53", "458"),  # MYR
        TLVField("58", "MY"),
        TLVField("59", "PANGKOR COFFEE LAB"),
        TLVField("60", "PANGKOR"),
    ]
    prefix = encode_tlv(fields) + "6304"
    return prefix + crc16_ccitt_false(prefix)


def test_crc16_ccitt_false_standard_check_vector() -> None:
    """Standard ISO/IEC 13239 CRC-16/CCITT-FALSE check value for '123456789' is 0x29B1."""
    assert crc16_ccitt_false("123456789") == "29B1"


def test_static_payload_inspection_and_roundtrip() -> None:
    static_qr = _make_synthetic_duitnow_static()
    assert verify_crc(static_qr) is True

    fields = parse_tlv(static_qr)
    assert encode_tlv(fields) == static_qr

    info = inspect_duitnow_qr(static_qr)
    assert info.is_malaysia_duitnow is True
    assert info.crc_valid is True
    assert info.point_of_initiation == "11"
    assert info.currency_code == "458"
    assert info.country_code == "MY"
    assert info.merchant_name == "PANGKOR COFFEE LAB"
    assert info.amount is None


def test_paynet_malaysia_format_02_is_recognized_as_duitnow() -> None:
    """Real Malaysian PayNet DuitNow QRs use Tag 00 = '02' (000202) as well as '01'."""
    acct = encode_tlv([TLVField("00", "MY.COM.PAYNET.TEST"), TLVField("01", "MERCHANT00001234")])
    prefix = (
        encode_tlv(
            [
                TLVField("00", "02"),
                TLVField("01", "11"),
                TLVField("26", acct),
                TLVField("52", "5814"),
                TLVField("53", "458"),
                TLVField("58", "MY"),
                TLVField("59", "REAL CAFE"),
                TLVField("60", "MY"),
            ]
        )
        + "6304"
    )
    qr = prefix + crc16_ccitt_false(prefix)
    info = inspect_duitnow_qr(qr)
    assert info.crc_valid is True
    assert info.payload_format == "02"
    assert info.is_malaysia_duitnow is True


def test_tc001_build_dynamic_qr_switches_tag01_inserts_tag54_and_recalculates_crc() -> None:
    """TC-001: Tag 01->12, Tag 54='28.50', valid Tag 63 CRC16, canonical tag ordering."""
    static_qr = _make_synthetic_duitnow_static()
    dynamic_qr = build_dynamic_qr(static_qr, 28.5)

    assert verify_crc(dynamic_qr) is True

    fields = parse_tlv(dynamic_qr)
    by_tag = {f.tag: f.value for f in fields}
    tags_order = [f.tag for f in fields]

    assert by_tag["00"] == "01"
    assert by_tag["01"] == "12"
    assert by_tag["54"] == "28.50"
    assert tags_order.index("53") < tags_order.index("54") < tags_order.index("58")
    assert tags_order[-1] == "63"
    assert "540528.50" in dynamic_qr


def test_build_dynamic_qr_with_bill_number_preserves_existing_tag62_subtags() -> None:
    base_fields = [
        TLVField("00", "01"),
        TLVField("01", "11"),
        TLVField("26", encode_tlv([TLVField("00", "MY.COM.PAYNET.TEST")])),
        TLVField("53", "458"),
        TLVField("58", "MY"),
        TLVField("59", "TEST CAFE"),
        TLVField("60", "LUMUT"),
        TLVField("62", encode_tlv([TLVField("07", "TERM01")])),
    ]
    prefix = encode_tlv(base_fields) + "6304"
    static_qr = prefix + crc16_ccitt_false(prefix)

    dyn = build_dynamic_qr(static_qr, "0.01", bill_number="SC0001")
    assert verify_crc(dyn) is True

    top = {f.tag: f.value for f in parse_tlv(dyn)}
    assert top["54"] == "0.01"
    sub62 = {sf.tag: sf.value for sf in parse_tlv(top["62"])}
    assert sub62["01"] == "SC0001"
    assert sub62["07"] == "TERM01"


def test_rejects_corrupted_crc_and_invalid_amounts() -> None:
    static_qr = _make_synthetic_duitnow_static()
    corrupted = static_qr[:-1] + ("0" if static_qr[-1] != "0" else "1")
    assert verify_crc(corrupted) is False

    with pytest.raises(EMVError, match="CRC-16"):
        build_dynamic_qr(corrupted, 10.00)

    for bad in (0, -5, "abc", "NaN"):
        with pytest.raises(EMVError):
            build_dynamic_qr(static_qr, bad)


def test_oss_isolation_duitnow_emv_has_zero_stackchan_or_thirdparty_imports() -> None:
    """Enforce standalone OSS purity: duitnow_emv uses Python stdlib only."""
    pkg_dir = Path(__file__).resolve().parents[1] / "duitnow_emv"
    allowed_stdlib = {"__future__", "dataclasses", "decimal", "duitnow_emv"}

    for py_file in pkg_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    assert root in allowed_stdlib, f"Forbidden import '{alias.name}' in {py_file.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                assert root in allowed_stdlib, f"Forbidden import '{node.module}' in {py_file.name}"
