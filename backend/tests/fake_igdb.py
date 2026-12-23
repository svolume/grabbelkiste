"""A small stand-in for IGDB and Twitch. All games are invented.

Also runs by itself, to try the app without a key:  python tests/fake_igdb.py 9199
"""

import io
import json
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image

SECRET = "right-secret"


def game(igdb_id, name, year=None, platforms=(6,), others=(), **extra):
    return {
        "id": igdb_id,
        "name": name,
        "url": f"https://www.igdb.com/games/{igdb_id}",
        "platforms": list(platforms),
        "cover": {"id": igdb_id, "image_id": f"co{igdb_id}"},
        "genres": [{"id": 1, "name": "Adventure"}],
        "summary": f"About {name}.",
        "game_type": 0,
        # The first of July of that year, about
        **({"first_release_date": int((year - 1970 + 0.5) * 31556952)} if year else {}),
        **({"alternative_names": [{"id": 1, "name": n} for n in others]} if others else {}),
        **extra,
    }


class FakeIgdb:
    def __init__(self, port=0):
        self.games = []
        self.queries = []  # (endpoint, body)
        self.failures = []  # status codes to answer with first
        self.logins = 0
        self.images = True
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
                if not fake.images:
                    return self.reply(404, b"")
                number = int(re.search(r"co(\d+)\.jpg", self.path)[1])
                output = io.BytesIO()
                color = tuple(60 + number * step % 140 for step in (37, 71, 113))
                Image.new("RGB", (264, 352), color).save(output, "JPEG")
                self.reply(200, output.getvalue(), "image/jpeg")

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"])).decode()
                if self.path == "/login":
                    if f"client_secret={SECRET}" not in body:
                        return self.reply(403, {"message": "invalid client secret"})
                    fake.logins += 1
                    token = f"token{fake.logins}"
                    return self.reply(200, {"access_token": token, "expires_in": 5000})
                if self.headers["Authorization"] != f"Bearer token{fake.logins}":
                    return self.reply(401, {})
                if fake.failures:
                    return self.reply(fake.failures.pop(0), {})
                endpoint = self.path.split("/")[-1]
                fake.queries.append((endpoint, body))
                self.reply(200, fake.answer(endpoint, body))

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def answer(self, endpoint, body):
        if endpoint == "alternative_names":
            name = re.search(r'name ~ "(.*?)"', body)[1].lower()
            return [
                {"id": 1, "game": g["id"]}
                for g in self.games
                if name in (n["name"].lower() for n in g.get("alternative_names", []))
            ]
        if match := re.search(r"id = \(?([\d,]+)", body):
            ids = {int(i) for i in match[1].split(",")}
            return [g for g in self.games if g["id"] in ids]
        words = set(re.findall(r"\w+", re.search(r'search "(.*?)"', body)[1].lower()))
        return [g for g in self.games if words & set(re.findall(r"\w+", g["name"].lower()))]

    def start(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


if __name__ == "__main__":
    fake = FakeIgdb(int(sys.argv[1]))
    fake.games = json.load(open(sys.argv[2])) if len(sys.argv) > 2 else [game(1, "Moss Runner")]
    print(fake.url)
    fake.server.serve_forever()
