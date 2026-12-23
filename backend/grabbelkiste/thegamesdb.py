"""Client for TheGamesDB, a second optional source of covers and details.

A key comes with a monthly allowance of requests, so every answer says how much is left.
TheGamesDB has one entry per game and platform. Only titles and entry numbers are sent.
"""

import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

log = logging.getLogger(__name__)

_INTERVAL = 0.5
_ATTEMPTS = 3
_MAX_IMAGE = 20 * 1024 * 1024
_FIELDS = "overview,genres,alternates"


class TgdbError(Exception):
    """The argument is an error code the frontend translates."""


@dataclass
class Found:
    games: list[dict[str, Any]]
    covers: dict[int, str]  # entry -> address of its front cover


class TheGamesDb:
    def __init__(self, url: str) -> None:
        self._url = url.rstrip("/")
        self._http = httpx.Client(
            timeout=20, follow_redirects=True, headers={"User-Agent": "Grabbelkiste"}
        )
        self._lock = threading.Lock()
        self._next = 0.0
        self.allowance: int | None = None  # requests left this month, as last told

    def close(self) -> None:
        self._http.close()

    # --- queries ---

    def genres(self, key: str) -> dict[int, str]:
        """All genres. Also tells whether the key works."""
        data = self._get(key, "/v1/Genres", {}, checking=True)["data"]
        return {
            int(g["id"]): str(g["name"])
            for g in _values(data.get("genres"))
            if isinstance(g, dict) and "id" in g and g.get("name")
        }

    def platforms(self, key: str) -> dict[int, str]:
        data = self._get(key, "/v1/Platforms", {})["data"]
        return {
            int(p["id"]): f"{p.get('name', '')}|{p.get('alias', '')}"
            for p in _values(data.get("platforms"))
            if isinstance(p, dict) and "id" in p
        }

    def search(self, key: str, title: str, platforms: list[int]) -> Found:
        params = {"name": title[:200], "fields": _FIELDS, "include": "boxart"}
        if platforms:
            params["filter[platform]"] = ",".join(map(str, sorted(platforms)))
        return self._found(self._get(key, "/v1.1/Games/ByGameName", params))

    def get(self, key: str, entry_id: int) -> Found:
        params = {"id": str(int(entry_id)), "fields": _FIELDS, "include": "boxart"}
        return self._found(self._get(key, "/v1/Games/ByGameID", params))

    def image(self, url: str) -> bytes | None:
        """The cover, or None if it cannot be had."""
        try:
            with self._http.stream("GET", url) as response:
                response.raise_for_status()
                data = bytearray()
                for chunk in response.iter_bytes():
                    data += chunk
                    if len(data) > _MAX_IMAGE:
                        return None
                return bytes(data)
        except httpx.HTTPError as error:
            log.warning("Cannot load the cover %s: %s", url, type(error).__name__)
            return None

    def _found(self, answer: dict[str, Any]) -> Found:
        games = [
            g
            for g in (answer["data"].get("games") or [])
            if isinstance(g, dict) and isinstance(g.get("id"), int) and g.get("game_title")
        ]
        boxart = (answer.get("include") or {}).get("boxart") or {}
        base = (boxart.get("base_url") or {}).get("large") or ""
        covers = {}
        for game_id, images in (boxart.get("data") or {}).items():
            fronts = [i for i in images or [] if isinstance(i, dict) and i.get("side") == "front"]
            if fronts and base and str(game_id).isdecimal():
                covers[int(game_id)] = base + str(fronts[0]["filename"]).lstrip("/")
        return Found(games, covers)

    # --- requests ---

    def _get(
        self, key: str, path: str, params: dict[str, str], checking: bool = False
    ) -> dict[str, Any]:
        with self._lock:
            for attempt in range(_ATTEMPTS):
                time.sleep(max(0.0, self._next - time.monotonic()))
                self._next = time.monotonic() + _INTERVAL
                try:
                    # The key has to go in the address; it is never written to the log.
                    response = self._http.get(self._url + path, params={"apikey": key, **params})
                except httpx.HTTPError as error:
                    log.warning("TheGamesDB does not answer: %s", type(error).__name__)
                    self._next = time.monotonic() + 2**attempt
                    continue
                if response.status_code == 429 or response.status_code >= 500:
                    self._next = time.monotonic() + 2**attempt
                    continue
                answer = _json(response)
                self._note_allowance(answer)
                if response.status_code == 403:
                    used_up = self.allowance == 0 or re.search(
                        r"allowance|limit", str(answer.get("status", "")), re.I
                    )
                    raise TgdbError(
                        "tgdb_allowance" if used_up and not checking else "tgdb_credentials"
                    )
                if response.status_code != 200 or not isinstance(answer.get("data"), dict):
                    log.error("TheGamesDB refused a query (%s) to %s", response.status_code, path)
                    raise TgdbError("tgdb_failed")
                return answer
        raise TgdbError("tgdb_unreachable")

    def _note_allowance(self, answer: dict[str, Any]) -> None:
        left = answer.get("remaining_monthly_allowance")
        if isinstance(left, int):
            extra = answer.get("extra_allowance")
            self.allowance = left + (extra if isinstance(extra, int) else 0)


def _json(response: httpx.Response) -> dict[str, Any]:
    try:
        answer = response.json()
    except ValueError:
        return {}
    return answer if isinstance(answer, dict) else {}


def _values(items: Any) -> list[Any]:
    """Lists come as objects keyed by their number."""
    if isinstance(items, dict):
        return list(items.values())
    return items if isinstance(items, list) else []


def as_seconds(entry: dict[str, Any]) -> int | None:
    """The release date as IGDB gives it, in seconds since 1970."""
    try:
        day = datetime.strptime(str(entry.get("release_date")), "%Y-%m-%d")
    except ValueError:
        return None
    return int(day.replace(tzinfo=UTC).timestamp()) if 1950 <= day.year <= 2100 else None


def page_url(entry_id: int) -> str:
    return f"https://thegamesdb.net/game.php?id={int(entry_id)}"
