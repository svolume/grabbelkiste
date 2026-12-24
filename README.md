# <img src="frontend/public/favicon.svg" alt="" width="32"> Grabbelkiste

Grabbelkiste manages your video game installation files: PC installers, console dumps and retro ROMs. Every game appears once, with all the platforms you have it for or still want it for. It runs on your own server and takes after Sonarr and Radarr. The name is German for a bargain bin, the kind you rummage through.

![Library with covers and the status of each platform](docs/screenshots/library.webp)

## What it does

- **Reads the folders you have:** Title, platform, version, region and languages come from file and folder names. It knows the naming schemes of No-Intro, Redump, Switch dumps and GOG, among others.
- **Keeps together what belongs together:** Several discs, split archives, and installers with their companion files count as one entry.
- **Asks before it imports:** New files land in an import list, where you correct what was recognized.
- **Watches an inbox:** Grabbelkiste notices what you put into a folder of your choice and sorts it in once you confirm. It moves the files, or uses hard links or copies so that torrents keep seeding. If you like, it sends you a message, for example through ntfy or Discord.
- **Keeps track of versions:** Older versions are marked as outdated. For patch chains you see the order and any missing patches.
- **Wishlist per platform:** When you import matching files later, the wish is fulfilled by itself.
- **Organizes with a preview:** Files are sorted by game or by platform. Nothing is overwritten, and you can undo it. Outdated files go to a trash folder.
- **Collections and statistics:** Group games as you like and see how much space each platform takes. The library can be exported as CSV or JSON.
- **Finds duplicates:** It compares contents, not names. One copy always stays.
- **Verifies dumps:** With the DAT files of No-Intro and Redump you see which ROMs and images are good and which games are missing. It looks inside ZIP, 7z and RAR archives without unpacking them.
- **Covers and details from IGDB and TheGamesDB, if you want:** Both are optional and complement each other. Without an account of your own, the app looks nothing up online. Covers then come from your folders, or you upload them.

At first, Grabbelkiste can only read your game files. It can move and delete them only after you give it write access, and then only when you confirm. It contains no games, downloads none and runs none.

| Patch chain with a gap | Import list |
|---|---|
| ![Detail page: the patch to version 1.2 is missing from the chain](docs/screenshots/patch-chain.webp) | ![Import list with recognized games](docs/screenshots/import.webp) |

The games in the pictures are made up. The interface comes in English and German, light and dark.

## Getting started

You need Docker or Podman with Compose. The ready-made image is for x86-64; on other machines, [build it yourself](#building-the-image-yourself).

1. Put [docker-compose.yml](docker-compose.yml) into a folder of its own, and next to it a file `.env` that names your games folder:

   ```
   GAMES_DIR=/path/to/your/games
   ```

2. Start the app. With Podman, read the section below first.

   ```bash
   docker compose pull && docker compose up -d
   ```

3. Open http://localhost:8789 and create your account. Do this right after starting, because whoever opens the page first sets up the account.

4. Under "Settings → Root folders", add the folder `/data/games`. That is your games folder as the container sees it. The recognized games then show up under "Import".

### Rootless Podman

Add two lines to `.env`. User 0 in the container is then your own user on the server, not root. With the default of 1000, the app might not be able to read private folders.

```
PUID=0
PGID=0
```

`podman compose` needs the Podman service. On a server with systemd, enable it once:

```bash
systemctl --user enable --now podman.socket
```

Without systemd, for example under WSL, start it after every reboot:

```bash
mkdir -p "$XDG_RUNTIME_DIR/podman" && (setsid podman system service --time=0 >/dev/null 2>&1 &)
```

Then:

```bash
podman compose pull && podman compose up -d
```

### Settings

You can set these values in `.env`:

| Variable | Default | Meaning |
|---|---|---|
| `GAMES_DIR` | `/mnt/data/games` | Games folder on the server, `/data/games` in the container |
| `GAMES_MODE` | `ro` | `rw` lets Grabbelkiste organize and delete files |
| `PORT` | `8789` | Port the app is reached at |
| `PUID` / `PGID` | `1000` | User and group the app runs as; `0` with rootless Podman |
| `UMASK` | `022` | Permissions of new folders; `000` if everyone on the network should be able to write to them |
| `TZ` | `Europe/Berlin` | Time zone |

To turn off the login, set `GRABBELKISTE_AUTH_ENABLED=false` in `docker-compose.yml`. Only do this on a network you trust. Grabbelkiste is made for your home network and speaks plain HTTP. To reach it from outside, use a VPN or a reverse proxy with HTTPS.

### Backing up and updating

The database and covers are in the folder `config/` next to `docker-compose.yml`. Grabbelkiste backs up the database to `config/backups` every day; you can download and restore backups under "System". For a full backup including covers, stop the container and copy the whole folder.

To update, fetch the new image and restart. The database is upgraded when the app starts. The app makes a backup first, because that is the only way back to an older version.

```bash
docker compose pull && docker compose up -d
```

### Building the image yourself

Clone the repository, create `.env` there as described above, and run:

```bash
docker compose up -d --build
```

## Documentation

The [manual](docs/MANUAL.md) explains how files are recognized and which rules apply.

The API is documented in the running app at `/api/docs`.

## Development

You need [uv](https://docs.astral.sh/uv/), Node 22 and the system library libarchive (`libarchive13t64` on Debian and Ubuntu).

Backend on port 8789, with its data in `backend/config`:

```bash
cd backend && uv run python -m grabbelkiste
```

Frontend with live reload, which passes `/api` on to the backend:

```bash
cd frontend && npm install && npm run dev
```

Tests and style check:

```bash
cd backend && uv run pytest && uv run ruff check
```

The backend is written in Python with FastAPI and SQLite, the frontend in React with Mantine. Changes to `models.py` need a migration in `backend/grabbelkiste/migrations/versions/`; a test checks that models and migrations match.

Grabbelkiste is young. Bug reports are welcome as [issues](https://github.com/svolume/grabbelkiste/issues). Please leave out keys, addresses and private paths.

To publish a version, raise it in `backend/pyproject.toml` and `frontend/package.json`, update both lock files, and push a tag such as `v1.2.3`. GitHub then runs the tests and builds the image.

## License

[GNU General Public License, version 3](LICENSE). Grabbelkiste is not affiliated with IGDB, Twitch, TheGamesDB, No-Intro, Redump or any game publisher.
