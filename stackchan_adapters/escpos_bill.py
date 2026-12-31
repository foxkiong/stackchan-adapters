"""Virtual LAN ESC/POS Bill Printer (TCP Port 9100) for instant pre-charge POS QR triggers.

Accepts raw ESC/POS print jobs directly over local Wi-Fi from POS apps (e.g., Loyverse "Print Bill"),
strips printer control/raster commands, extracts the exact multi-item bill total, and optionally
proxies the raw bytes transparently to a physical Ethernet thermal printer.
"""

from __future__ import annotations

import asyncio
import io
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable


@dataclass(frozen=True)
class ParsedEscposBill:
    """Structured result extracted from a raw ESC/POS thermal printer payload."""

    total_amount: float
    is_bill: bool
    is_test_print: bool
    is_cash_receipt: bool
    is_refund: bool
    ticket_ref: str
    raw_text: str


# Matches currency-optional monetary amounts like "RM 27.50", "MYR 1,250.00", "27.50",
# tolerating WinRT OCR 'O'/'o' <-> '0' confusion (e.g. "RM38.OO") when at least one digit is present.
_MONEY_RE = re.compile(
    r"(?:RM|MYR|\$)?\s*([0-9Oo]{1,3}(?:,[0-9Oo]{3})*\.[0-9Oo]{2}|[0-9Oo]+\.[0-9Oo]{2})\b",
    re.IGNORECASE,
)
_MONEY_ONLY_LINE_RE = re.compile(
    r"^\s*(?:RM|MYR|\$)?\s*(?:[0-9Oo]{1,3}(?:,[0-9Oo]{3})*\.[0-9Oo]{2}|[0-9Oo]+\.[0-9Oo]{2})\s*$",
    re.IGNORECASE,
)


def _extract_amounts(line: str) -> list[float]:
    amounts: list[float] = []
    for m in _MONEY_RE.finditer(line):
        raw_num = m.group(1)
        if not any(ch.isdigit() for ch in raw_num):
            continue
        cleaned = raw_num.replace(",", "").replace("O", "0").replace("o", "0")
        try:
            amounts.append(float(cleaned))
        except ValueError:
            continue
    return amounts
_TOTAL_LINE_RE = re.compile(
    r"(?:^|\b)(?:grand\s+total|net\s+total|amount\s+due|balance\s+due|total\s+due|total|jumlah|总计|總計|合计|合計|应付|應付)\b",
    re.IGNORECASE,
)
_SUBTOTAL_LINE_RE = re.compile(r"\b(?:sub[\s-]*total|小计|小計)\b", re.IGNORECASE)
_TICKET_REF_RE = re.compile(
    r"(?:ticket|receipt|bill|order|table)\s*[:#-]?\s*([A-Za-z0-9#_-]{1,32})",
    re.IGNORECASE,
)
_CASH_PAID_RE = re.compile(r"(?:^|\b)(?:cash|change|tunai|baki|现金|現金|找零)\b", re.IGNORECASE)
_ONLINE_PAY_RE = re.compile(r"(?:^|\b)(?:online|duitnow|tng|touch|qr|ewallet|e-wallet)\b", re.IGNORECASE)
_REFUND_RE = re.compile(r"\b(?:refund|void|cancelled|canceled|退款|作废)\b", re.IGNORECASE)


def strip_escpos_to_text(raw: bytes) -> str:
    """Strip ESC/POS control sequences and raster bitmaps, returning clean readable receipt lines."""
    if not raw:
        return ""
    out = bytearray()
    n = len(raw)
    i = 0

    while i < n:
        b = raw[i]

        # ESC (0x1B) sequences
        if b == 0x1B:
            if i + 1 >= n:
                break
            cmd = raw[i + 1]
            if cmd == 0x2A and i + 4 < n:
                # ESC * m nL nH d1..dk (bit-image mode)
                m = raw[i + 2]
                nl, nh = raw[i + 3], raw[i + 4]
                cols = nl + (nh << 8)
                bytes_per_col = 3 if m in (32, 33) else 1
                i += 5 + cols * bytes_per_col
                continue
            if cmd == 0x44:
                # ESC D n1..nk NUL (horizontal tab positions)
                i += 2
                while i < n and raw[i] != 0x00:
                    i += 1
                i += 1
                continue
            if cmd == 0x70:
                # ESC p m t1 t2 (cash drawer pulse)
                i += 5
                continue
            if cmd in (0x24, 0x5C, 0x5A):
                # 2-byte parameter ESC commands
                i += 4
                continue
            if cmd in (
                0x20, 0x21, 0x25, 0x2D, 0x33, 0x3D, 0x3F, 0x45, 0x47,
                0x4A, 0x4B, 0x4D, 0x52, 0x54, 0x56, 0x61, 0x63, 0x64,
                0x74, 0x7B,
            ):
                # 1-byte parameter ESC commands (bold, align, feed, codepage, etc.)
                i += 3
                continue
            # Parameterless 2-byte ESC commands (e.g., ESC @ init, ESC 2 default line spacing)
            i += 2
            continue

        # GS (0x1D) sequences
        if b == 0x1D:
            if i + 1 >= n:
                break
            cmd = raw[i + 1]
            if cmd == 0x76 and i + 7 < n and raw[i + 2] == 0x30:
                # GS v 0 m xL xH yL yH d1..dk (raster bit image — logos / QR codes)
                xl, xh = raw[i + 4], raw[i + 5]
                yl, yh = raw[i + 6], raw[i + 7]
                data_len = (xl + (xh << 8)) * (yl + (yh << 8))
                i += 8 + data_len
                continue
            if cmd == 0x28 and i + 4 < n:
                # GS ( k / GS ( L pL pH ... (2D barcode / QR / graphics function block)
                pl, ph = raw[i + 3], raw[i + 4]
                block_len = pl + (ph << 8)
                i += 5 + block_len
                continue
            if cmd == 0x56:
                # GS V m [n] (paper cut)
                if i + 2 < n and raw[i + 2] in (65, 66, 0x41, 0x42):
                    i += 4
                else:
                    i += 3
                continue
            if cmd == 0x6B and i + 2 < n:
                # GS k m ... (1D barcode)
                m = raw[i + 2]
                if m <= 6:
                    i += 3
                    while i < n and raw[i] != 0x00:
                        i += 1
                    i += 1
                elif i + 3 < n:
                    dlen = raw[i + 3]
                    i += 4 + dlen
                else:
                    i += 3
                continue
            if cmd in (0x4C, 0x57):
                # GS L / GS W (2-byte margin/width)
                i += 4
                continue
            if cmd in (0x21, 0x42, 0x48, 0x66, 0x68, 0x77):
                # 1-byte parameter GS commands (font size, inverse, barcode height/width)
                i += 3
                continue
            i += 2
            continue

        # FS (0x1C) Chinese kanji mode commands
        if b == 0x1C:
            if i + 1 < n and raw[i + 1] in (0x21, 0x2D, 0x57):
                i += 3
            else:
                i += 2
            continue

        # DLE (0x10) real-time status queries (3 bytes: DLE EOT n)
        if b == 0x10:
            i += 3
            continue

        # Preserve printable text, UTF-8 multibyte bytes, newlines, and tabs (drop DEL 0x7F)
        if b in (0x0A, 0x0D, 0x09) or (b >= 0x20 and b != 0x7F):
            out.append(b)
        i += 1

    text = out.decode("utf-8", errors="replace")
    # Normalize CRLF / CR to LF and collapse blank noise
    lines = [ln.strip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return "\n".join(ln for ln in lines if ln)


def decode_escpos_raster_to_png(raw: bytes) -> bytes | None:
    """Reconstruct Loyverse Graphic-mode `GS v 0` monochrome bitmap strips into a crisp PNG image."""
    if not raw or b"\x1dv0" not in raw:
        return None
    try:
        import numpy as np
        from PIL import Image
    except Exception:
        return None

    strips: list[Any] = []
    i = 0
    n = len(raw)
    while i < n:
        if raw[i : i + 3] == b"\x1dv0" and i + 8 <= n:
            xl, xh = raw[i + 4], raw[i + 5]
            yl, yh = raw[i + 6], raw[i + 7]
            w_bytes = xl + (xh << 8)
            h = yl + (yh << 8)
            byte_len = w_bytes * h
            if w_bytes > 0 and h > 0 and i + 8 + byte_len <= n:
                data = raw[i + 8 : i + 8 + byte_len]
                bits = np.unpackbits(np.frombuffer(data, dtype=np.uint8)).reshape(h, w_bytes * 8)
                strips.append(bits)
                i += 8 + byte_len
                continue
        i += 1

    if not strips:
        return None

    max_w = max(int(s.shape[1]) for s in strips)
    padded = [np.pad(s, ((0, 0), (0, max_w - int(s.shape[1])))) for s in strips]
    full = np.vstack(padded)
    # Add clean white border so OCR reads top/bottom lines reliably
    full = np.pad(full, ((16, 16), (16, 16)), constant_values=0)
    img = Image.fromarray(((1 - full) * 255).astype(np.uint8), mode="L")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


_WINRT_OCR_PS = r"""
$ImgPath = $env:ESCPOS_OCR_PATH
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await($WinRtTask, $ResultType) {
    $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImgPath)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bmp = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) { exit 0 }
$res = Await ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
$words = New-Object System.Collections.Generic.List[object]
foreach ($ln in $res.Lines) {
    foreach ($w in $ln.Words) {
        $r = $w.BoundingRect
        $words.Add([pscustomobject]@{
            Text = $w.Text
            X = [double]$r.X
            Y = [double]$r.Y
            Cy = [double]($r.Y + ($r.Height / 2.0))
            H = [double]$r.Height
        })
    }
}
$sorted = $words | Sort-Object Cy, X
$rows = New-Object System.Collections.Generic.List[object]
foreach ($w in $sorted) {
    $placed = $false
    for ($i = $rows.Count - 1; $i -ge 0; $i--) {
        $row = $rows[$i]
        $tol = [Math]::Max(10.0, 0.55 * [Math]::Max($row.H, $w.H))
        if ([Math]::Abs($w.Cy - $row.Cy) -le $tol) {
            $row.Words.Add($w)
            $placed = $true
            break
        }
    }
    if (-not $placed) {
        $wlist = New-Object System.Collections.Generic.List[object]
        $wlist.Add($w)
        $rows.Add([pscustomobject]@{ Cy = $w.Cy; H = $w.H; Words = $wlist })
    }
}
foreach ($row in $rows) {
    $lineText = (($row.Words | Sort-Object X) | ForEach-Object { $_.Text }) -join ' '
    [Console]::Out.WriteLine($lineText)
}
"""


def ocr_raster_png_windows(png_bytes: bytes) -> str:
    """Run offline built-in Windows 10/11 WinRT OCR on a crisp ESC/POS monochrome PNG (~100-250 ms)."""
    if sys.platform != "win32" or not png_bytes:
        return ""
    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(prefix="escpos_", suffix=".png", delete=False) as tf:
            tf.write(png_bytes)
            tmp_path = tf.name
        env = dict(os.environ)
        env["ESCPOS_OCR_PATH"] = tmp_path
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", _WINRT_OCR_PS],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=6.0,
            env=env,
            creationflags=creationflags,
        )
        if proc.returncode == 0:
            lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
            return "\n".join(lines)
    except Exception:
        return ""
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
    return ""


def parse_escpos_bill(
    raw: bytes,
    *,
    enable_raster_ocr: bool = False,
    raster_ocr_fn: Callable[[bytes], str] | None = None,
) -> ParsedEscposBill | None:
    """Parse a raw ESC/POS print payload (Text mode or Graphic GS v 0 mode) into a structured bill total."""
    text = strip_escpos_to_text(raw)
    if not text and (enable_raster_ocr or raster_ocr_fn is not None):
        png = decode_escpos_raster_to_png(raw)
        if png:
            ocr_fn = raster_ocr_fn or ocr_raster_png_windows
            text = (ocr_fn(png) or "").strip()
    if not text:
        return None

    low = text.lower()
    is_test = (
        "test print" in low
        or "test receipt" in low
        or "printer test" in low
        or "test page" in low
    )
    is_refund = bool(_REFUND_RE.search(text))
    is_bill = bool(re.search(r"\b(?:bill|proforma|check|open\s+ticket)\b|账单|賬單", low))

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    has_cash = False
    has_online = False
    ticket_ref = ""
    total_candidates: list[float] = []
    subtotal_candidates: list[float] = []

    for idx, ln in enumerate(lines):
        if not ticket_ref:
            tm = _TICKET_REF_RE.search(ln)
            if tm:
                cand_ref = tm.group(1).strip()
                if cand_ref.lower() not in ("print", "page", "number"):
                    ticket_ref = cand_ref

        if _CASH_PAID_RE.search(ln) and (
            _extract_amounts(ln) or (idx + 1 < len(lines) and _extract_amounts(lines[idx + 1]))
        ):
            has_cash = True
        if _ONLINE_PAY_RE.search(ln):
            has_online = True

        amounts = _extract_amounts(ln)
        if not amounts and _TOTAL_LINE_RE.search(ln) and idx + 1 < len(lines):
            # Handle Graphic-mode OCR splitting wide-spaced "Total          RM 27.50" across lines
            # (including column-grouped right-column prices where the last money-only line is the total).
            look = idx + 1
            block_amts: list[float] = []
            while look < len(lines) and _MONEY_ONLY_LINE_RE.match(lines[look]):
                block_amts.extend(_extract_amounts(lines[look]))
                look += 1
            if not block_amts:
                block_amts = _extract_amounts(lines[idx + 1])
            if block_amts:
                if _SUBTOTAL_LINE_RE.search(ln):
                    subtotal_candidates.append(round(block_amts[-1], 2))
                else:
                    total_candidates.append(round(block_amts[-1], 2))
                continue
        if not amounts:
            continue

        if _SUBTOTAL_LINE_RE.search(ln):
            subtotal_candidates.append(round(amounts[-1], 2))
        elif _TOTAL_LINE_RE.search(ln):
            total_candidates.append(round(amounts[-1], 2))

    # Prefer the LAST explicit Total line (after taxes, service charge, and discounts)
    total = total_candidates[-1] if total_candidates else (subtotal_candidates[-1] if subtotal_candidates else 0.0)
    is_cash_receipt = has_cash and not has_online and not is_bill

    if total <= 0 and not is_test:
        return None

    return ParsedEscposBill(
        total_amount=round(total, 2),
        is_bill=is_bill or (not has_cash),
        is_test_print=is_test and total <= 0,
        is_cash_receipt=is_cash_receipt,
        is_refund=is_refund,
        ticket_ref=ticket_ref,
        raw_text=text,
    )


BillCallback = Callable[[bytes, str, ParsedEscposBill | None], Awaitable[None]]


def _escpos_status_replies(chunk: bytes) -> bytes:
    """Build standard ESC/POS 'online + paper OK' replies for status/ID/ASB probes, skipping raster data."""
    if not chunk or (0x10 not in chunk and 0x1B not in chunk and 0x1D not in chunk):
        return b""
    out = bytearray()
    n = len(chunk)
    i = 0
    while i < n:
        b0 = chunk[i]
        # Skip GS v 0 raster bitmaps so pixel bytes never trigger spurious replies
        if b0 == 0x1D and i + 7 < n and chunk[i + 1] == 0x76 and chunk[i + 2] == 0x30:
            xl, xh = chunk[i + 4], chunk[i + 5]
            yl, yh = chunk[i + 6], chunk[i + 7]
            i += 8 + (xl + (xh << 8)) * (yl + (yh << 8))
            continue
        if b0 == 0x10 and i + 2 < n and chunk[i + 1] == 0x04 and chunk[i + 2] in (1, 2, 3, 4):
            # DLE EOT 1 (printer status) -> 0x16 (online); 2/3/4 (offline/error/paper) -> 0x12 (OK)
            out.append(0x16 if chunk[i + 2] == 1 else 0x12)
            i += 3
            continue
        if b0 == 0x1B and i + 1 < n and chunk[i + 1] == 0x76:
            # ESC v (transmit paper sensor status -> 0x00 paper adequate)
            out.append(0x00)
            i += 2
            continue
        if b0 == 0x1B and i + 2 < n and chunk[i + 1] == 0x75:
            # ESC u n (transmit peripheral status -> 0x00 OK)
            out.append(0x00)
            i += 3
            continue
        if b0 == 0x1D and i + 2 < n and chunk[i + 1] == 0x72 and chunk[i + 2] in (1, 2, 49, 50):
            # GS r n (transmit status: paper/drawer OK -> 0x00)
            out.append(0x00)
            i += 3
            continue
        if b0 == 0x1D and i + 2 < n and chunk[i + 1] == 0x61 and chunk[i + 2] != 0:
            # GS a n (enable Automatic Status Back -> 4-byte online + paper-adequate ASB packet)
            out.extend(b"\x14\x00\x00\x0f")
            i += 3
            continue
        if b0 == 0x1D and i + 2 < n and chunk[i + 1] == 0x49:
            # GS I n (transmit printer ID)
            out.append(0x20)
            i += 3
            continue
        i += 1
    return bytes(out)


def _find_cut_end(buf: bytes) -> int:
    """Return index immediately after the first complete GS V paper-cut command, or -1 if none."""
    n = len(buf)
    i = 0
    while i < n:
        b = buf[i]
        if b == 0x1D and i + 1 < n:
            cmd = buf[i + 1]
            if cmd == 0x76 and i + 7 < n and buf[i + 2] == 0x30:
                xl, xh = buf[i + 4], buf[i + 5]
                yl, yh = buf[i + 6], buf[i + 7]
                i += 8 + (xl + (xh << 8)) * (yl + (yh << 8))
                continue
            if cmd == 0x56 and i + 2 < n:
                mode = buf[i + 2]
                if mode in (65, 66, 0x41, 0x42):
                    return (i + 4) if i + 3 < n else -1
                return i + 3
        i += 1
    return -1


def _is_status_probe_only(raw: bytes) -> bool:
    """Return True if raw payload contains only ESC/POS status/init control bytes and no receipt content."""
    if not raw or b"\x1dv0" in raw:
        return False
    return not strip_escpos_to_text(raw).strip()


class VirtualEscposPrinterServer:
    """Async TCP port 9100 virtual Ethernet receipt/bill printer with optional physical printer pass-through."""

    def __init__(
        self,
        *,
        host: str = "0.0.0.0",
        port: int = 9100,
        on_job: BillCallback | None = None,
        on_session: Callable[[dict[str, Any]], None] | None = None,
        passthrough_host: str = "",
        passthrough_port: int = 9100,
        idle_read_timeout_s: float = 0.35,
        keepalive_timeout_s: float = 2.5,
        raster_ocr_fn: Callable[[bytes], str] | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.on_job = on_job
        self.on_session = on_session
        self.passthrough_host = passthrough_host.strip()
        self.passthrough_port = int(passthrough_port or 9100)
        self.idle_read_timeout_s = idle_read_timeout_s
        self.keepalive_timeout_s = keepalive_timeout_s
        self.raster_ocr_fn = raster_ocr_fn
        self._server: asyncio.AbstractServer | None = None
        self.bound_port: int = 0
        self.last_error: str = ""
        self.last_session: dict[str, Any] | None = None

    @property
    def is_running(self) -> bool:
        return self._server is not None and self._server.is_serving()

    async def start(self) -> bool:
        if self.is_running:
            return True
        try:
            self._server = await asyncio.start_server(self._handle_client, self.host, self.port)
            socks = self._server.sockets or []
            if socks:
                self.bound_port = int(socks[0].getsockname()[1])
            self.last_error = ""
            return True
        except OSError as exc:
            self.last_error = str(exc)
            self._server = None
            return False

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            try:
                await self._server.wait_closed()
            except Exception:
                pass
            self._server = None
            self.bound_port = 0

    async def _forward_passthrough(self, raw: bytes) -> None:
        if not self.passthrough_host or not raw:
            return
        try:
            _, writer = await asyncio.wait_for(
                asyncio.open_connection(self.passthrough_host, self.passthrough_port),
                timeout=3.0,
            )
            writer.write(raw)
            await writer.drain()
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
        except Exception:
            pass

    async def _dispatch_job(self, raw_bytes: bytes, peer_ip: str) -> None:
        if not raw_bytes or _is_status_probe_only(raw_bytes):
            return
        if self.passthrough_host:
            asyncio.create_task(self._forward_passthrough(raw_bytes))
        parsed = await asyncio.to_thread(
            parse_escpos_bill,
            raw_bytes,
            enable_raster_ocr=True,
            raster_ocr_fn=self.raster_ocr_fn,
        )
        if self.on_job is not None:
            await self.on_job(raw_bytes, peer_ip, parsed)

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername")
        peer_ip = str(peer[0]) if isinstance(peer, tuple) and peer else "unknown"
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        buf = bytearray()
        total_rx = bytearray()
        total_tx = bytearray()
        dispatched_tasks: list[asyncio.Task[None]] = []
        eof_reason = "empty"
        try:
            # Keep TCP socket open for POS keep-alive, post-print status checks, and back-to-back jobs.
            while len(total_rx) < 512 * 1024:
                if not total_rx:
                    wait_s = 5.0
                elif not buf:
                    wait_s = self.keepalive_timeout_s
                elif _is_status_probe_only(bytes(buf)):
                    wait_s = max(self.idle_read_timeout_s, 1.5)
                else:
                    wait_s = max(self.idle_read_timeout_s, 0.8)

                try:
                    chunk = await asyncio.wait_for(reader.read(4096), timeout=wait_s)
                except asyncio.TimeoutError:
                    eof_reason = "idle_timeout"
                    break
                if not chunk:
                    eof_reason = "client_eof"
                    break

                total_rx.extend(chunk)
                buf.extend(chunk)

                reply = _escpos_status_replies(chunk)
                if reply:
                    total_tx.extend(reply)
                    writer.write(reply)
                    await writer.drain()

                # Dispatch completed ticket immediately at GS V cut while keeping the socket alive
                while True:
                    cut_end = _find_cut_end(bytes(buf))
                    if cut_end <= 0:
                        break
                    job_bytes = bytes(buf[:cut_end])
                    del buf[:cut_end]
                    if not _is_status_probe_only(job_bytes):
                        dispatched_tasks.append(asyncio.create_task(self._dispatch_job(job_bytes, peer_ip)))
        except (ConnectionError, OSError) as exc:
            eof_reason = f"conn_err:{type(exc).__name__}"
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

        if total_rx:
            session_info = {
                "peer_ip": peer_ip,
                "rx_bytes": len(total_rx),
                "tx_bytes": len(total_tx),
                "duration_ms": round((loop.time() - t0) * 1000.0, 1),
                "eof_reason": eof_reason,
                "jobs_cut": len(dispatched_tasks),
                "rx_hex_head": bytes(total_rx[:48]).hex(),
                "rx_hex_tail": bytes(total_rx[-48:]).hex(),
                "tx_hex": bytes(total_tx[:32]).hex(),
            }
            self.last_session = session_info
            if self.on_session is not None:
                try:
                    self.on_session(session_info)
                except Exception:
                    pass

        if buf and not _is_status_probe_only(bytes(buf)):
            await self._dispatch_job(bytes(buf), peer_ip)
        if dispatched_tasks:
            await asyncio.gather(*dispatched_tasks, return_exceptions=True)

    def get_status(self) -> dict[str, Any]:
        return {
            "running": self.is_running,
            "host": self.host,
            "port": self.bound_port or self.port,
            "passthrough": f"{self.passthrough_host}:{self.passthrough_port}" if self.passthrough_host else "",
            "last_error": self.last_error,
            "last_session": self.last_session,
        }
