"""Tell the user about things that happen while nobody is looking.

Apprise knows how to reach the services; the user enters one address for each. Sending
has a thread of its own, so a slow service holds nothing up.
"""

import logging
import queue
import re
import threading
from typing import Any

import apprise
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from grabbelkiste.models import Option

log = logging.getLogger(__name__)
# Apprise logs whole addresses, which contain passwords.
logging.getLogger("apprise").setLevel(logging.CRITICAL)

OPTION = "notifications"
EVENTS = ("inbox", "problem", "task")
DEFAULTS: dict[str, Any] = {"targets": [], "events": list(EVENTS), "language": "de"}
_SHOWN = 8

_TEXTS = {
    "de": {
        "test": "Testnachricht",
        "test_body": "Benachrichtigungen kommen an.",
        "inbox_one": "1 neuer Eintrag im Eingang",
        "inbox_many": "{count} neue Einträge im Eingang",
        "wish": "von der Wunschliste",
        "more": "und {count} weitere",
        "problem": "Grabbelkiste braucht Aufmerksamkeit",
        "duplicates": "Duplikatsuche fertig",
        "duplicates_body": "{groups} Duplikate gefunden.",
        "verify": "Prüfung der Dumps fertig",
        "verify_body": "{good} einwandfrei, {other} auffällig, {unsupported} nicht prüfbar.",
        "files": "Dateien verschoben",
        "files_body": "{done} erledigt, {failed} fehlgeschlagen.",
        "root_unreachable": "Wurzelordner ist nicht erreichbar",
        "inbox_unreachable": "Eingangsordner ist nicht erreichbar",
        "scan_failed": "Der letzte Scan ist fehlgeschlagen",
        "partly_unreadable": "Einige Ordner waren nicht lesbar",
        "disk_low": "Weniger als 5 GB frei",
        "backup_failed": "Die tägliche Sicherung ist fehlgeschlagen",
        "igdb": "Der Abgleich mit IGDB ist fehlgeschlagen",
    },
    "en": {
        "test": "Test message",
        "test_body": "Notifications are working.",
        "inbox_one": "1 new entry in the inbox",
        "inbox_many": "{count} new entries in the inbox",
        "wish": "on your wishlist",
        "more": "and {count} more",
        "problem": "Grabbelkiste needs attention",
        "duplicates": "Search for duplicates finished",
        "duplicates_body": "Found {groups} duplicates.",
        "verify": "Check of the dumps finished",
        "verify_body": "{good} good, {other} worth a look, {unsupported} cannot be checked.",
        "files": "Files moved",
        "files_body": "{done} done, {failed} failed.",
        "root_unreachable": "Root folder is not reachable",
        "inbox_unreachable": "Inbox is not reachable",
        "scan_failed": "The last scan failed",
        "partly_unreadable": "Some folders could not be read",
        "disk_low": "Less than 5 GB free",
        "backup_failed": "The daily backup failed",
        "igdb": "The lookup on IGDB failed",
    },
}


class BadTarget(ValueError):
    pass


def settings(db: Session) -> dict[str, Any]:
    option = db.get(Option, OPTION)
    return DEFAULTS | (option.value if option else {})


def _service(url: str) -> apprise.NotifyBase:
    found = apprise.Apprise.instantiate(url, asset=_ASSET, suppress_exceptions=True)
    if not isinstance(found, apprise.NotifyBase):
        raise BadTarget
    return found


# Without pictures from the internet.
_ASSET = apprise.AppriseAsset(
    app_id="Grabbelkiste", app_desc="Grabbelkiste", app_url="", image_url_mask="",
    image_url_logo="", image_path_mask="",
)  # fmt: skip


def check_target(url: str) -> None:
    _service(url)


def describe(url: str) -> tuple[str, str]:
    """The name of the service, and the address without its secrets."""
    try:
        service = _service(url)
    except BadTarget:
        return "?", ""
    return str(service.service_name), _shorten(service.url(privacy=True))


def _shorten(url: str) -> str:
    """Enough to tell two addresses apart.

    Apprise hides passwords, but the name of an ntfy topic or the path of a webhook is all it
    takes to use them, so only real host names stay.
    """
    scheme, _, rest = url.split("?")[0].partition("://")
    host, *path = rest.rpartition("@")[2].split("/")
    if not re.search(r"[.:]|^localhost$", host):
        path.insert(0, host)
        host = ""
    hidden = [part if "*" in part else f"{part[:2]}…" for part in path if part]
    return f"{scheme}://" + "/".join([host, *hidden] if host else hidden)


def _deliver(url: str, title: str, body: str) -> bool:
    try:
        return bool(_service(url).notify(title=title, body=body))
    except Exception as error:  # whatever a service's plugin runs into
        log.warning("Notification failed: %s", type(error).__name__)
        return False


class Notifier:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.failed = False  # the last message did not reach everybody
        self._queue: queue.Queue[tuple[str, str, dict[str, Any], list[str]] | None] = queue.Queue()
        self._thread = threading.Thread(target=self._loop, name="notify", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._queue.put(None)
        self._thread.join(timeout=10)

    def send(
        self, event: str, text: str, values: dict[str, Any] | None = None,
        lines: list[str] | None = None,
    ) -> None:  # fmt: skip
        """`text` names the title. `lines` replace the body; "[wish]" in them is translated."""
        self._queue.put((event, text, values or {}, lines or []))

    def test(self, url: str) -> bool:
        with Session(self.engine) as db:
            texts = _TEXTS[settings(db)["language"]]
        return _deliver(url, texts["test"], texts["test_body"])

    def _loop(self) -> None:
        while (item := self._queue.get()) is not None:
            try:
                self._send(*item)
            except Exception:
                log.exception("Notification failed")

    def _send(self, event: str, text: str, values: dict[str, Any], lines: list[str]) -> None:
        with Session(self.engine) as db:
            wanted = settings(db)
        if event not in wanted["events"] or not wanted["targets"]:
            return
        texts = _TEXTS[wanted["language"]]
        if lines:
            shown = [line.replace("[wish]", texts["wish"]) for line in lines[:_SHOWN]]
            if len(lines) > _SHOWN:
                shown.append(texts["more"].format(count=len(lines) - _SHOWN))
            body = "\n".join(shown)
        else:
            body = texts[f"{text}_body"].format(**values)
        title = texts[text].format(**values)
        self.failed = not all([_deliver(t["url"], title, body) for t in wanted["targets"]])

    def send_problems(self, problems: list[tuple[str, str]]) -> None:
        with Session(self.engine) as db:
            texts = _TEXTS[settings(db)["language"]]
        lines = [
            f"{texts['igdb' if code.startswith('igdb') else code]}: {subject}"
            for code, subject in problems
            if code in texts or code.startswith("igdb")
        ]
        if lines:
            self.send("problem", "problem", lines=lines)


class ProblemWatch:
    """Report a problem once, and only if it is still there at a second look."""

    def __init__(self, notifier: Notifier, find) -> None:
        self._notifier, self._find = notifier, find
        self._before: set[tuple[str, str]] = set()
        self._reported: set[tuple[str, str]] = set()

    def look(self) -> None:
        now = {(p.code, p.subject) for p in self._find()}
        new = (now & self._before) - self._reported
        self._reported = (self._reported & now) | new
        self._before = now
        if new:
            self._notifier.send_problems(sorted(new))
