"""Virtual LAN ESC/POS Network Printer (:9100) for <200ms Loyverse Print Bill / Charge triggers."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import Awaitable, Callable

# Strip common ESC/POS control sequences (ESC @, ESC ! n, GS V m, ESC d n, etc.)
_ESCPOS_CMD_RE = re.compile(rb"(\x1b[@a-zA-Z!][^\r\n]?|\x1d[Va-zA-Z][^\r\n]?|\x1b[\x00-\x1f])")
_TOTAL_LINE_RE = re.compile(
    r"(?:grand\s*total|amount\s*due|total\s*due|balance\s*due|total|合计|总计)\s*[:\-]?\s*(?:RM|MYR)?\s*(\d+(?:,\d{3})*(?:\.\d{2})?)",
    re.IGNORECASE,
)
_RECEIPT_NUM_RE = re.compile(r"(?:receipt|bill|ticket|order)\s*(?:#|no\.?)?\s*[:\-]?\s*([A-Za-z0-9\-]+)", re.IGNORECASE)


@dataclass(frozen=True)
class ParsedEscPosBill:
    total_amount: float
    receipt_ref: str
    raw_text: str


def strip_escpos_text(raw_bytes: bytes) -> str:
    """Strip ESC/POS printer escape codes and decode printable lines."""
    cleaned = _ESCPOS_CMD_RE.sub(b"", raw_bytes)
    text = cleaned.decode("utf-8", errors="ignore")
    # Remove non-printable control chars except newline/tab
    return "".join(ch for ch in text if ch in ("\n", "\r", "\t") or ord(ch) >= 32)


def parse_escpos_bill(raw_bytes: bytes) -> ParsedEscPosBill | None:
    """Extract the final payable total amount (MYR) from a Loyverse ESC/POS bill or receipt."""
    text = strip_escpos_text(raw_bytes)
    matches = _TOTAL_LINE_RE.findall(text)
    if not matches:
        return None
    # Use the LAST matching Total line (skipping 'Subtotal')
    raw_num = matches[-1].replace(",", "")
    try:
        amount = round(float(raw_num), 2)
    except ValueError:
        return None
    if amount <= 0:
        return None

    ref_match = _RECEIPT_NUM_RE.search(text)
    ref = ref_match.group(1) if ref_match else ""
    return ParsedEscPosBill(total_amount=amount, receipt_ref=ref, raw_text=text.strip())


OnBillCallback = Callable[[ParsedEscPosBill], Awaitable[None]]


class EscPosTcpServer:
    """Async TCP :9100 listener with optional transparent forwarding to a physical thermal printer."""

    def __init__(
        self,
        on_bill: OnBillCallback,
        *,
        host: str = "0.0.0.0",
        port: int = 9100,
        upstream_printer_host: str | None = None,
        upstream_printer_port: int = 9100,
    ) -> None:
        self.on_bill = on_bill
        self.host = host
        self.port = port
        self.upstream_printer_host = upstream_printer_host
        self.upstream_printer_port = upstream_printer_port
        self._server: asyncio.AbstractServer | None = None

    @property
    def bound_port(self) -> int:
        if self._server is None or not self._server.sockets:
            return self.port
        return int(self._server.sockets[0].getsockname()[1])

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle_client, self.host, self.port)

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        chunks: list[bytes] = []
        try:
            while True:
                data = await asyncio.wait_for(reader.read(4096), timeout=2.0)
                if not data:
                    break
                chunks.append(data)
        except asyncio.TimeoutError:
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

        raw = b"".join(chunks)
        if not raw:
            return

        # Optional transparent pass-through to real physical thermal printer
        if self.upstream_printer_host:
            try:
                _, up_writer = await asyncio.wait_for(
                    asyncio.open_connection(self.upstream_printer_host, self.upstream_printer_port),
                    timeout=2.0,
                )
                up_writer.write(raw)
                await up_writer.drain()
                up_writer.close()
                await up_writer.wait_closed()
            except Exception:
                pass

        parsed = parse_escpos_bill(raw)
        if parsed is not None:
            await self.on_bill(parsed)
