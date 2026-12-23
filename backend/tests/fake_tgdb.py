"""A small stand-in for TheGamesDB. All games are invented."""

import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from PIL import Image

KEY = "right-key"
PLATFORMS = {
    1: ("PC", "pc"), 7: ("Nintendo Entertainment System (NES)", "nes"),
    6: ("Super Nintendo (SNES)", "super-nintendo-snes"),
    11: ("Sony Playstation 2", "sony-playstation-2"),
    18: ("Sega Genesis", "sega-genesis"), 36: ("Sega Mega Drive", "sega-mega-drive"),
    4911: ("Nintendo Game Boy Advance", "nintendo-gameboy-advance"),
    9999: ("Something Nobody Has", "something"),
}  # fmt: skip
GENRES = {1: "Action", 2: "Adventure", 8: "Platform"}


def entry(tgdb_id, title, platform=1, date=None, overview=None, genres=(2,), others=()):
    return {
        "id": tgdb_id, "game_title": title, "platform": platform, "release_date": date,
        "overview": overview if overview is not None else f"About {title}.",
        "genres": list(genres), "alternates": list(others) or None,
    }  # fmt: skip


class FakeTgdb:
    def __init__(self):
        self.games = []
        self.boxart = set()  # entries with a front cover
        self.requests = []  # (path, parameters)
        self.allowance = 1000
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, body, kind="application/json"):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                url = urlparse(self.path)
                if url.path.startswith("/cdn/"):
                    output = io.BytesIO()
                    Image.new("RGB", (200, 280), (90, 140, 60)).save(output, "JPEG")
                    return self.reply(200, output.getvalue(), "image/jpeg")
                params = {k: v[0] for k, v in parse_qs(url.query).items()}
                if params.get("apikey") != KEY:
                    return self.reply(403, {"code": 403, "status": "Invalid API key"})
                if fake.allowance <= 0:
                    return self.reply(
                        403, {"code": 403, "status": "This key has no allowance left",
                              "remaining_monthly_allowance": 0, "extra_allowance": 0},
                    )  # fmt: skip
                fake.allowance -= 1
                fake.requests.append((url.path, params))
                self.reply(200, fake.answer(url.path, params))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def answer(self, path, params):
        data = {}
        found = []
        if path == "/v1/Genres":
            data = {"genres": {str(i): {"id": i, "name": n} for i, n in GENRES.items()}}
        elif path == "/v1/Platforms":
            data = {
                "platforms": {
                    str(i): {"id": i, "name": n, "alias": a} for i, (n, a) in PLATFORMS.items()
                }
            }
        elif path == "/v1.1/Games/ByGameName":
            words = set(params["name"].lower().split())
            wanted = {int(p) for p in params.get("filter[platform]", "").split(",") if p}
            found = [
                g
                for g in self.games
                if words & set(g["game_title"].lower().split())
                and (not wanted or g["platform"] in wanted)
            ]
        elif path == "/v1/Games/ByGameID":
            found = [g for g in self.games if g["id"] == int(params["id"])]
        if path.startswith(("/v1.1/Games", "/v1/Games")):
            data = {"count": len(found), "games": found}
        answer = {
            "code": 200, "status": "Success", "data": data,
            "remaining_monthly_allowance": self.allowance, "extra_allowance": 0,
        }  # fmt: skip
        if "boxart" in params.get("include", ""):
            answer["include"] = {
                "boxart": {
                    "base_url": {"large": f"{self.url}/cdn/large/"},
                    "data": {
                        str(g["id"]): [
                            {"id": 1, "type": "boxart", "side": "back", "filename": "b.jpg"},
                            {
                                "id": 2,
                                "type": "boxart",
                                "side": "front",
                                "filename": f"boxart/front/{g['id']}-1.jpg",
                            },
                        ]  # fmt: skip
                        for g in found
                        if g["id"] in self.boxart
                    },
                }
            }
        return answer

    def start(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
