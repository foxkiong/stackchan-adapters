"""METMalaysia official Open API (data.gov.my) weather alert client & stdlib RSS feed parser."""

from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any

import httpx

DEFAULT_MET_WARNING_URL = "https://api.data.gov.my/weather/warning/"


@dataclass(frozen=True)
class WeatherAlert:
    warning_id: str
    heading: str
    summary: str
    severity: str  # "WARN" or "CRITICAL"
    matched_regions: tuple[str, ...]
    valid_from: str = ""
    valid_to: str = ""


@dataclass(frozen=True)
class NewsItem:
    item_id: str
    title: str
    summary: str
    link: str
    published: str = ""
    source: str = ""


def parse_metmalaysia_warnings(
    records: list[dict[str, Any]],
    *,
    target_regions: tuple[str, ...] | None = None,
) -> list[WeatherAlert]:
    """Parse data.gov.my METMalaysia warning JSON, optionally filtering to specific regions.

    When ``target_regions`` is omitted or empty, all valid warnings are returned nationwide.
    """
    alerts: list[WeatherAlert] = []
    targets_lower = tuple(r.lower() for r in (target_regions or ()) if r and r.strip())

    for rec in records:
        heading_en = str(rec.get("heading_en") or rec.get("heading_bm") or "").strip()
        text_en = str(rec.get("text_en") or rec.get("text_bm") or "").strip()
        instruction = str(rec.get("instruction_en") or "").strip()
        blob = f"{heading_en} {text_en} {instruction}".lower()

        if targets_lower:
            matched = tuple(r for r in targets_lower if r in blob)
            if not matched:
                continue
        else:
            matched = ()

        valid_from = str(rec.get("valid_from") or rec.get("warning_issue", {}).get("issued") or "")
        valid_to = str(rec.get("valid_to") or "")
        raw_id = str(rec.get("id") or hashlib.sha1(f"{heading_en}|{text_en}|{valid_from}".encode("utf-8")).hexdigest()[:12])

        severe_terms = ("thunderstorm", "heavy rain", "strong wind", "rough sea", "riba", "ribut", "angin kencang", "laut bergelora")
        severity = "CRITICAL" if any(t in blob for t in severe_terms) else "WARN"

        alerts.append(
            WeatherAlert(
                warning_id=raw_id,
                heading=heading_en or "METMalaysia Weather Alert",
                summary=text_en[:240],
                severity=severity,
                matched_regions=matched,
                valid_from=valid_from,
                valid_to=valid_to,
            )
        )
    return alerts


def parse_rss_feed(xml_text: str, *, source: str = "rss") -> list[NewsItem]:
    """Parse standard RSS 2.0 or Atom XML using Python stdlib only (zero third-party dependency)."""
    if not xml_text or not xml_text.strip():
        return []
    root = ET.fromstring(xml_text.strip())
    items: list[NewsItem] = []

    # RSS 2.0 <channel><item>
    for el in root.findall(".//item"):
        title = (el.findtext("title") or "").strip()
        desc = (el.findtext("description") or "").strip()
        link = (el.findtext("link") or "").strip()
        guid = (el.findtext("guid") or "").strip()
        pub = (el.findtext("pubDate") or "").strip()
        if not title:
            continue
        item_id = guid or hashlib.sha1(f"{source}|{title}|{link}".encode("utf-8")).hexdigest()[:12]
        items.append(NewsItem(item_id=item_id, title=title, summary=desc[:260], link=link, published=pub, source=source))

    # Atom <entry>
    if not items:
        for el in root.findall(".//{http://www.w3.org/2005/Atom}entry"):
            title = (el.findtext("{http://www.w3.org/2005/Atom}title") or "").strip()
            summary = (el.findtext("{http://www.w3.org/2005/Atom}summary") or "").strip()
            link_el = el.find("{http://www.w3.org/2005/Atom}link")
            link = (link_el.attrib.get("href", "") if link_el is not None else "").strip()
            uid = (el.findtext("{http://www.w3.org/2005/Atom}id") or "").strip()
            pub = (el.findtext("{http://www.w3.org/2005/Atom}updated") or "").strip()
            if not title:
                continue
            item_id = uid or hashlib.sha1(f"{source}|{title}|{link}".encode("utf-8")).hexdigest()[:12]
            items.append(NewsItem(item_id=item_id, title=title, summary=summary[:260], link=link, published=pub, source=source))

    return items


class MetMalaysiaClient:
    """Async client for Malaysia official Open Data weather warnings."""

    def __init__(
        self,
        *,
        warning_url: str = DEFAULT_MET_WARNING_URL,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.warning_url = warning_url
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=8.0, follow_redirects=True)

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def fetch_warnings(
        self,
        *,
        target_regions: tuple[str, ...] | None = None,
    ) -> list[WeatherAlert]:
        resp = await self._client.get(self.warning_url)
        resp.raise_for_status()
        data = resp.json()
        records = data if isinstance(data, list) else data.get("data", [])
        return parse_metmalaysia_warnings(records, target_regions=target_regions)
