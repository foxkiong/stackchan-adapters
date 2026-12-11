"""Example: Run a standalone virtual LAN ESC/POS printer on TCP port 9100."""

from __future__ import annotations

import asyncio

from stackchan_adapters import ParsedEscposBill, VirtualEscposPrinterServer


async def on_print_job(_raw: bytes, peer_ip: str, parsed: ParsedEscposBill | None) -> None:
    if parsed is None:
        print(f"[{peer_ip}] Received ESC/POS job (no bill total found)")
        return
    print(
        f"[{peer_ip}] Bill total=RM {parsed.total_amount:.2f} "
        f"ref={parsed.ticket_ref or '-'} is_bill={parsed.is_bill} cash={parsed.is_cash_receipt}"
    )


async def main() -> None:
    server = VirtualEscposPrinterServer(host="0.0.0.0", port=9100, on_job=on_print_job)
    started = await server.start()
    if not started:
        raise RuntimeError(f"Failed to bind port 9100: {server.last_error}")
    print(f"Virtual ESC/POS printer listening on {server.host}:{server.bound_port} (Ctrl+C to stop)")
    try:
        await asyncio.Event().wait()
    finally:
        await server.stop()


if __name__ == "__main__":
    asyncio.run(main())
