"""Async Spotify Web API & Spotify Connect playback control client.

Supports either:
- Direct `access_token` (quick setup via SPOTIFY_ACCESS_TOKEN), OR
- Long-lived unattended operation with automatic OAuth refresh via
  `client_id` + `client_secret` + `refresh_token` (auto-refreshes on HTTP 401).
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Any

import httpx

DEFAULT_SPOTIFY_API_URL = "https://api.spotify.com/v1"
DEFAULT_SPOTIFY_TOKEN_URL = "https://accounts.spotify.com/api/token"


class SpotifyAPIError(RuntimeError):
    """Structured error from Spotify Web API or Connect device resolution."""

    def __init__(self, code: str, message: str, *, status_code: int = 0) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class SpotifyDevice:
    device_id: str
    name: str
    device_type: str = ""
    is_active: bool = False
    is_restricted: bool = False
    volume_percent: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "name": self.name,
            "type": self.device_type,
            "is_active": self.is_active,
            "volume_percent": self.volume_percent,
        }


@dataclass(frozen=True)
class SpotifyItem:
    uri: str
    name: str
    item_type: str  # "track" | "playlist" | "album" | "artist"
    artists: tuple[str, ...] = ()
    album: str = ""
    owner: str = ""
    duration_ms: int = 0

    @property
    def subtitle(self) -> str:
        if self.artists:
            return ", ".join(self.artists)
        if self.owner:
            return f"Playlist by {self.owner}"
        return self.item_type.title()

    def to_dict(self) -> dict[str, Any]:
        return {
            "uri": self.uri,
            "name": self.name,
            "type": self.item_type,
            "artists": list(self.artists),
            "album": self.album,
            "owner": self.owner,
            "subtitle": self.subtitle,
        }


class SpotifyConnectClient:
    """Async client for searching Spotify and controlling playback on a Spotify Connect device."""

    def __init__(
        self,
        *,
        access_token: str = "",
        device_name: str = "",
        device_id: str = "",
        client_id: str = "",
        client_secret: str = "",
        refresh_token: str = "",
        api_base_url: str = DEFAULT_SPOTIFY_API_URL,
        token_url: str = DEFAULT_SPOTIFY_TOKEN_URL,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._access_token = access_token.strip()
        self.device_name = device_name.strip()
        self.device_id = device_id.strip()
        self._last_matched_device_id = ""
        self._client_id = client_id.strip()
        self._client_secret = client_secret.strip()
        self._refresh_token = refresh_token.strip()
        self.api_base_url = api_base_url.rstrip("/")
        self.token_url = token_url
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=12.0)

    @property
    def is_configured(self) -> bool:
        return bool(self._access_token or (self._client_id and self._client_secret and self._refresh_token))

    @property
    def can_refresh(self) -> bool:
        return bool(self._client_id and self._client_secret and self._refresh_token)

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def refresh_access_token(self) -> str:
        """Exchange SPOTIFY_REFRESH_TOKEN for a fresh 1-hour access token."""
        if not self.can_refresh:
            raise SpotifyAPIError(
                "token_expired",
                "Spotify access token expired and SPOTIFY_CLIENT_ID / SPOTIFY_CLIENT_SECRET / SPOTIFY_REFRESH_TOKEN are not configured.",
                status_code=401,
            )
        basic = base64.b64encode(f"{self._client_id}:{self._client_secret}".encode("utf-8")).decode("ascii")
        resp = await self._client.post(
            self.token_url,
            headers={
                "Authorization": f"Basic {basic}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={
                "grant_type": "refresh_token",
                "refresh_token": self._refresh_token,
            },
        )
        if resp.status_code != 200:
            raise SpotifyAPIError(
                "token_refresh_failed",
                f"Spotify token refresh failed (HTTP {resp.status_code}): {resp.text[:180]}",
                status_code=resp.status_code,
            )
        body = resp.json()
        tok = str(body.get("access_token") or "").strip()
        if not tok:
            raise SpotifyAPIError("token_refresh_failed", "Spotify token refresh returned no access_token.")
        self._access_token = tok
        if body.get("refresh_token"):
            self._refresh_token = str(body["refresh_token"]).strip()
        return tok

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        if not self.is_configured:
            raise SpotifyAPIError(
                "not_configured",
                "Spotify is not configured yet. Set SPOTIFY_ACCESS_TOKEN and SPOTIFY_DEVICE_NAME in .env.",
            )
        if not self._access_token and self.can_refresh:
            await self.refresh_access_token()

        url = f"{self.api_base_url}/{path.lstrip('/')}"
        for attempt in range(2):
            headers = {"Authorization": f"Bearer {self._access_token}"}
            resp = await self._client.request(method, url, headers=headers, params=params, json=json_body)
            if resp.status_code == 401 and attempt == 0 and self.can_refresh:
                await self.refresh_access_token()
                continue
            if resp.status_code == 401:
                raise SpotifyAPIError(
                    "token_expired",
                    "Spotify API access token is invalid or expired. Update SPOTIFY_ACCESS_TOKEN (or configure refresh token) in .env.",
                    status_code=401,
                )
            if resp.status_code == 403:
                raise SpotifyAPIError(
                    "premium_or_scope_required",
                    f"Spotify denied playback control (HTTP 403). Ensure Spotify Premium & playback scopes are granted: {resp.text[:180]}",
                    status_code=403,
                )
            if resp.status_code == 404:
                raise SpotifyAPIError(
                    "device_not_found",
                    "Target Spotify Connect device was not found or is asleep. Wake/open Spotify on the speaker/device.",
                    status_code=404,
                )
            if resp.status_code >= 400:
                raise SpotifyAPIError(
                    "http_error",
                    f"Spotify API error HTTP {resp.status_code}: {resp.text[:200]}",
                    status_code=resp.status_code,
                )
            if resp.status_code == 204 or not resp.content or not resp.content.strip():
                return None
            ctype = (resp.headers.get("content-type") or "").lower()
            if "json" not in ctype:
                return None
            try:
                return resp.json()
            except ValueError:
                return None
        return None

    async def list_devices(self) -> list[SpotifyDevice]:
        data = await self._request("GET", "/me/player/devices")
        out: list[SpotifyDevice] = []
        for raw in (data or {}).get("devices") or []:
            did = str(raw.get("id") or "").strip()
            if not did:
                continue
            out.append(
                SpotifyDevice(
                    device_id=did,
                    name=str(raw.get("name") or "Spotify Device"),
                    device_type=str(raw.get("type") or ""),
                    is_active=bool(raw.get("is_active", False)),
                    is_restricted=bool(raw.get("is_restricted", False)),
                    volume_percent=int(raw["volume_percent"]) if raw.get("volume_percent") is not None else None,
                )
            )
        return out

    async def resolve_device(self, device_name_override: str = "") -> SpotifyDevice:
        """Resolve the target Spotify Connect device by configured name/ID or active fallback."""
        devices = [d for d in await self.list_devices() if not d.is_restricted]
        if not devices:
            raise SpotifyAPIError(
                "no_devices_online",
                "No online Spotify Connect devices were found. Open Spotify or wake the target speaker/device first.",
            )

        wanted_name = (device_name_override or self.device_name).strip().lower()
        if wanted_name:
            for d in devices:
                if d.name.strip().lower() == wanted_name:
                    if not device_name_override:
                        self._last_matched_device_id = d.device_id
                    return d
            for d in devices:
                if wanted_name in d.name.strip().lower() or d.name.strip().lower() in wanted_name:
                    if not device_name_override:
                        self._last_matched_device_id = d.device_id
                    return d
            # Fallback for AVR/hardware Spotify Connect streamers whose API `name` intermittently
            # reverts to their raw hex `device_id` while online/active.
            if not device_name_override:
                fallback_id = self.device_id or self._last_matched_device_id
                if fallback_id:
                    for d in devices:
                        if d.device_id == fallback_id:
                            return d
            available = ", ".join(d.name for d in devices)
            raise SpotifyAPIError(
                "device_not_found",
                f"Spotify Connect device '{device_name_override or self.device_name}' is not online. Available devices: {available}.",
            )

        if self.device_id:
            for d in devices:
                if d.device_id == self.device_id:
                    return d

        for d in devices:
            if d.is_active:
                return d
        return devices[0]

    async def search(self, query: str, *, item_type: str = "track", limit: int = 5) -> list[SpotifyItem]:
        """Search Spotify catalog for tracks, playlists, albums, or artists."""
        clean_type = item_type.strip().lower()
        if clean_type not in ("track", "playlist", "album", "artist"):
            clean_type = "track"
        lim = max(1, min(10, int(limit)))
        data = await self._request(
            "GET",
            "/search",
            params={"q": query.strip(), "type": clean_type, "limit": lim},
        )
        plural_key = f"{clean_type}s"
        raw_items = ((data or {}).get(plural_key) or {}).get("items") or []
        results: list[SpotifyItem] = []
        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            uri = str(raw.get("uri") or "").strip()
            name = str(raw.get("name") or "").strip()
            if not uri or not name:
                continue
            artists = tuple(
                str(a.get("name") or "").strip()
                for a in (raw.get("artists") or [])
                if isinstance(a, dict) and a.get("name")
            )
            album_name = str((raw.get("album") or {}).get("name") or "").strip() if isinstance(raw.get("album"), dict) else ""
            owner_name = str((raw.get("owner") or {}).get("display_name") or "").strip() if isinstance(raw.get("owner"), dict) else ""
            results.append(
                SpotifyItem(
                    uri=uri,
                    name=name,
                    item_type=clean_type,
                    artists=artists,
                    album=album_name,
                    owner=owner_name,
                    duration_ms=int(raw.get("duration_ms") or 0),
                )
            )
        return results

    async def play_uri(self, uri: str, *, device_id: str) -> None:
        """Start playback of a track URI or playlist/album/artist context URI on device_id."""
        body: dict[str, Any] = {"uris": [uri]} if ":track:" in uri else {"context_uri": uri}
        await self._request("PUT", "/me/player/play", params={"device_id": device_id}, json_body=body)

    async def queue_track(self, uri: str, *, device_id: str) -> None:
        """Add a Spotify track URI to the device's up-next playback queue."""
        await self._request("POST", "/me/player/queue", params={"uri": uri, "device_id": device_id})

    async def pause(self, *, device_id: str) -> None:
        await self._request("PUT", "/me/player/pause", params={"device_id": device_id})

    async def resume(self, *, device_id: str) -> None:
        await self._request("PUT", "/me/player/play", params={"device_id": device_id})

    async def next_track(self, *, device_id: str) -> None:
        await self._request("POST", "/me/player/next", params={"device_id": device_id})

    async def previous_track(self, *, device_id: str) -> None:
        await self._request("POST", "/me/player/previous", params={"device_id": device_id})

    async def set_volume(self, volume_percent: int, *, device_id: str) -> int:
        vol = max(0, min(100, int(volume_percent)))
        await self._request("PUT", "/me/player/volume", params={"volume_percent": vol, "device_id": device_id})
        return vol

    async def get_now_playing(self) -> dict[str, Any] | None:
        data = await self._request("GET", "/me/player/currently-playing")
        if not data or not isinstance(data.get("item"), dict):
            return None
        it = data["item"]
        artists = [str(a.get("name") or "") for a in (it.get("artists") or []) if isinstance(a, dict) and a.get("name")]
        return {
            "is_playing": bool(data.get("is_playing", False)),
            "name": str(it.get("name") or ""),
            "artists": artists,
            "uri": str(it.get("uri") or ""),
            "album": str((it.get("album") or {}).get("name") or "") if isinstance(it.get("album"), dict) else "",
        }
