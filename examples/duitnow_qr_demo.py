"""Example: Inspect a static DuitNow QR and generate Mode Z3 / dynamic Mode Z1 payloads."""

from duitnow_emv import TLVField, crc16_ccitt_false, encode_tlv, inspect_duitnow_qr
from stackchan_adapters import DuitNowQRProvider


def _demo_static_qr() -> str:
    merchant = encode_tlv(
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
                TLVField("26", merchant),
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


def main() -> None:
    static_qr = _demo_static_qr()
    info = inspect_duitnow_qr(static_qr)
    print(f"Merchant: {info.merchant_name} ({info.merchant_city}), valid CRC: {info.crc_valid}")

    provider = DuitNowQRProvider(static_qr, mode="static_z3")
    qr = provider.generate_qr(24.50, reference="ORD-001")
    print(f"Mode Z3 title: {qr.display_title} | locked={qr.amount_locked_in_qr}")

    dyn = DuitNowQRProvider(static_qr, mode="dynamic_z1").generate_qr(24.50, reference="ORD-001")
    print(f"Mode Z1 payload: {dyn.qr_payload}")


if __name__ == "__main__":
    main()
