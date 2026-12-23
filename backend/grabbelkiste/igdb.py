"""Client for IGDB, the optional source of covers and details.

Only titles and entry numbers are sent there, and only once the user has entered a key.
"""

import logging
import threading
import time
import unicodedata
from typing import Any

import httpx

log = logging.getLogger(__name__)

_FIELDS = (
    "name,url,summary,first_release_date,game_type,platforms,"
    "genres.name,cover.image_id,alternative_names.name,"
    "parent_game,version_parent,total_rating_count"
)
_INTERVAL = 0.26  # at most 4 requests per second
_ATTEMPTS = 4
_MAX_IMAGE = 20 * 1024 * 1024


class IgdbError(Exception):
    """The argument is an error code the frontend translates."""


class Igdb:
    def __init__(self, url: str, login_url: str, image_url: str) -> None:
        self._url, self._login_url, self._image_url = url, login_url, image_url
        self._http = httpx.Client(
            timeout=20, follow_redirects=True, headers={"User-Agent": "Grabbelkiste"}
        )
        self._lock = threading.Lock()  # one request at a time keeps to the limit
        self._next = 0.0
        self._token: tuple[tuple[str, str], str, float] | None = None  # for whom, token, until

    def close(self) -> None:
        self._http.close()

    # --- queries; `key` is the client ID and secret ---

    def login(self, key: tuple[str, str]) -> None:
        """Check the key. Raises IgdbError if it does not work."""
        with self._lock:
            self._token = None
            self._get_token(key)

    def search(self, key: tuple[str, str], title: str) -> list[dict[str, Any]]:
        return self._games(key, f'search "{_quoted(title)}"; fields {_FIELDS}; limit 20;')

    def by_other_name(self, key: tuple[str, str], title: str) -> list[dict[str, Any]]:
        """Games with exactly this alternative name, which the search tends to miss."""
        rows = self._query(
            key, "alternative_names", f'fields game; where name ~ "{_quoted(title)}"; limit 20;'
        )
        ids = sorted({row["game"] for row in rows if isinstance(row.get("game"), int)})
        if not ids:
            return []
        wanted = ",".join(map(str, ids))
        return self._games(key, f"fields {_FIELDS}; where id = ({wanted}); limit 20;")

    def get(self, key: tuple[str, str], igdb_id: int) -> dict[str, Any] | None:
        games = self._games(key, f"fields {_FIELDS}; where id = {int(igdb_id)};")
        return games[0] if games else None

    def image_url(self, image_id: str, size: str = "cover_big") -> str:
        return f"{self._image_url}/t_{size}/{image_id}.jpg"

    def image(self, image_id: str) -> bytes | None:
        """The cover, or None if it cannot be had."""
        try:
            with self._http.stream("GET", self.image_url(image_id, "cover_big_2x")) as response:
                response.raise_for_status()
                data = bytearray()
                for chunk in response.iter_bytes():
                    data += chunk
                    if len(data) > _MAX_IMAGE:
                        return None
                return bytes(data)
        except httpx.HTTPError as error:
            log.warning("Cannot load the cover %s: %s", image_id, type(error).__name__)
            return None

    def _games(self, key: tuple[str, str], query: str) -> list[dict[str, Any]]:
        return [g for g in self._query(key, "games", query) if g.get("id") and g.get("name")]

    # --- requests ---

    def _query(self, key: tuple[str, str], endpoint: str, query: str) -> list[dict[str, Any]]:
        with self._lock:
            for attempt in range(_ATTEMPTS):
                token = self._get_token(key)
                time.sleep(max(0.0, self._next - time.monotonic()))
                self._next = time.monotonic() + _INTERVAL
                headers = {"Client-ID": key[0], "Authorization": f"Bearer {token}"}
                try:
                    response = self._http.post(
                        f"{self._url}/{endpoint}", content=query.encode(), headers=headers
                    )
                except httpx.HTTPError as error:
                    log.warning("IGDB does not answer: %s", type(error).__name__)
                    self._next = time.monotonic() + 2**attempt
                    continue
                if response.status_code == 401:
                    self._token = None  # expired or revoked: log in again
                    continue
                if response.status_code == 429 or response.status_code >= 500:
                    self._next = time.monotonic() + 2**attempt
                    continue
                if response.status_code != 200:
                    log.error("IGDB refused a query (%s): %s", response.status_code, query)
                    raise IgdbError("igdb_failed")
                try:
                    rows = response.json()
                except ValueError:
                    raise IgdbError("igdb_failed") from None
                return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
        raise IgdbError("igdb_unreachable")

    def _get_token(self, key: tuple[str, str]) -> str:
        if self._token and self._token[0] == key and time.monotonic() < self._token[2]:
            return self._token[1]
        # In the body, not in the address, so that no proxy logs the secret.
        form = {
            "client_id": key[0],
            "client_secret": key[1],
            "grant_type": "client_credentials",
        }
        try:
            response = self._http.post(self._login_url, data=form)
        except httpx.HTTPError as error:
            log.warning("Twitch does not answer: %s", type(error).__name__)
            raise IgdbError("igdb_unreachable") from None
        if response.status_code in (400, 401, 403):
            raise IgdbError("igdb_credentials")
        try:
            response.raise_for_status()
            answer = response.json()
            token, lifetime = str(answer["access_token"]), float(answer["expires_in"])
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            raise IgdbError("igdb_unreachable") from None
        self._token = (key, token, time.monotonic() + lifetime - 60)
        return token


def _quoted(text: str) -> str:
    """Make a title safe inside the quotes of a query."""
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return " ".join(text.replace("\\", " ").replace('"', " ").split())[:200]
