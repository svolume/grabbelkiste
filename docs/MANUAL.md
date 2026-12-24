# Grabbelkiste manual

How the app recognizes files and which rules it applies. For installation and an overview, see the [README](../README.md).

## Scanning

- Scanning and importing only read. Grabbelkiste moves or deletes files only when you confirm it under "Organize" or "Trash".
- The platform comes from the folder name (`snes`, `Nintendo - Game Boy Advance`, `NES 500 ROMs`), otherwise from the file extension. For `.iso` files without a matching folder, Grabbelkiste reads the identifier at the start of the disc. For `.zip`, `.7z` and `.rar` archives it looks at the table of contents to see what kind of ROM is inside; this outranks a guess by extension, and only a folder name outranks it in turn. Nothing is unpacked. If the platform is not clear, it stays open. You set folder names and extensions under "Settings → Platforms"; changes apply from the next scan.
- An unpacked PC game (a program next to its `.dll` files) counts as one game, including its subfolders.
- If a disc image only has a short name (`Some Game 2/SG2_D1.iso`), the title comes from the folder. `_D1` and `_D2` are discs of the same game; `SG2_Addon.iso` becomes "Some Game 2 - Addon".
- An installer with the same version and a longer name in the same folder counts as DLC.
- A folder with a `setup.exe` counts as one game, including its subfolders. Subfolders such as `Patches`, `Updates`, `DLC`, `Extras`, `Manuals` or `Soundtrack` are the exception.
- **Extras** are manuals, soundtracks, artbooks, wallpapers and videos. Grabbelkiste recognizes them
  - in folders such as `Extras`, `Bonus`, `Manuals`, `OST`, `Soundtrack`, `Artbook` or `Wallpapers`, and by some German names such as `Handbuch`. If the folder lies in that of a game, all of it belongs to that game. If it lies directly in a platform folder (`snes/Manuals/`), each file name tells which game the file belongs to.
  - by names such as `Comet Kart Manual.pdf` or `moon_base_soundtrack_mp3.zip`.
  - as PDFs, music and comics (`.pdf`, `.mp3`, `.flac`, `.cbz` …) right next to a game. Pictures and videos there only count as extras if they have such a name, because most of them are covers and previews.
- Every extra has a type (manual, soundtrack, artbook, wallpaper, video or other). Grabbelkiste guesses it from names and file types. You change it under "Edit", before the import as well as afterwards on the page of the game.
- Extras are never marked as outdated.
- Hidden files are read; trash folders and `@eaDir` are not. Grabbelkiste does not follow linked folders (symlinks).
- If a root folder is suddenly empty, the old results are kept: most likely a drive is just not mounted.

## Importing

- Importing only changes the database, never your files, and it can be undone.
- Entries with the same game, platform, region and edition belong together. To combine entries, select them and give them the same title under "Edit".
- Your corrections survive every scan, even if you rename or move files within the root folder.
- If an imported file is missing at the next scan, its entry stays, with the note "Files gone".
- If you remove a root folder, everything imported from it disappears too.

## Inbox

The inbox is a folder you put new files into. Grabbelkiste looks into it every minute and offers what is new under "Import". You set it up under "Settings → Root folders", one for each root folder.

- **Location:** The inbox is always inside the root folder. That way, moving a file in only renames it, which takes less than a second even for large images. If Grabbelkiste is not allowed to write there, create the folder yourself. The app then still notices new files, but it cannot sort them in.
- **Copies in progress:** A file only shows up once it has not changed for two minutes. A folder waits until everything in it is complete. This also goes for unfinished downloads, for example those ending in `.part`.
- **Sorting in with a preview:** After importing, the files are still in the inbox. The preview shows where your templates will put them. It replaces an open preview under "Organize".
- **Sorting in right away:** If you turn this on, everything goes to its place directly after the import. Nothing is overwritten here either: if the place is taken, the file stays in the inbox. You undo it in the history under "Organize".
- **Moving, hard links or copies:** Moving is the default, and the inbox is empty again afterwards. With the other two, the files also stay in the inbox. Grabbelkiste remembers them, so they are not offered again and do not count as duplicates. Files outside the inbox are always moved.
  - **Hard links** take no extra space. The inbox and the library then show the same file under two names, so a change to one also changes the other. Your disk or share has to support this. Grabbelkiste tries it when you save.
  - **Copies** take the space twice but work everywhere. Large files take a while, and you can cancel at any time.
- **Torrents:** To go on seeding, let your torrent client download into the inbox and choose hard links or copies. You can delete the files from the inbox later without losing anything in the library.
- **Undoing hard links and copies:** Grabbelkiste removes the second file if the original is still in the inbox, unchanged. If the original is gone, the file goes back to the inbox. If something else is there under that name, nothing happens.

## Library and wishlist

- Every game appears once, with a status per platform: "Available", "Incomplete" (discs, parts or the game itself are missing) or "Wanted".
- A wish turns into "Available" by itself when matching files are imported. If you undo the import, it is back on the wishlist.
- Other titles: Files with these names end up with the same game. When you rename or merge games, the old title is added automatically.
- Covers: Grabbelkiste uses a picture with the same name as the file (`Game.sfc`, `Game.jpg`), or a `cover.jpg`, `folder.jpg`, `front.jpg`, `boxart.jpg` or `poster.jpg` in a folder that contains only this one game. PNG and WebP work too. You can also upload one yourself.
- Games you have edited yourself stay in the library, even if all their files disappear from it.

## Collections

Collections are your own names for groups of games, for example "Couch co-op" or "Finished". A game can be in several.

- **Adding games:** Click "Select" in the library, mark some games, then click "Add to collection". "Select all" takes everything the filter currently finds. For a single game, you can also do it on its page.
- **Viewing:** Under "Collections", or through "More filters" in the library.
- A collection exists as long as there is a game in it. If you give it the name of an existing one, the two become one.
- A game in a collection stays in the library, even if you remove its last file.

## Covers and details from IGDB

This part is optional. Without an account, Grabbelkiste asks no one.

- **Setting it up:** Under "Settings → Metadata sources", enter the client ID and secret of your own Twitch application. The page lists the steps. The secret is stored unencrypted in the database under `/config`, so do not pass that file on.
- **Testing the connection:** Once IGDB is connected, you can look up a title on the same page as a test, for a certain platform if you like. For this, Grabbelkiste logs in to Twitch anew, shows the entries it finds and marks the one that would be taken over automatically. Nothing is saved. You can show the setup guide there again at any time.
- **What is sent:** only the titles of the games and the numbers of the chosen entries. Your browser loads the preview pictures in the selection directly from IGDB; covers taken over are stored on your server.
- **Matched automatically:** A game is matched only if name and platform fit, the year does not contradict and exactly one entry is left. If there is no separate entry for "… Gold Edition", that of the base game counts.
- **Entries with the same name** are narrowed down like this: entries without a platform or date, bundles and add-ons give way to the actual game. If the rest are ports of the same game, Grabbelkiste takes the one that fits your platforms. If a well-known game is left alongside entries hardly anyone has rated, it takes the well-known one. Between two different games of the same name, you still decide.
- **Nearly equal names** ("Moon Bases" instead of "Moon Base") are enough if the entry names your platform and no other comes similarly close. An appended tag such as "- AD" does not count as a typo, because it usually stands for an add-on. Mods and fan versions are never chosen automatically.
- **Longer names** ("Toy Maker: Moon Base Rescue" for "Moon Base Rescue") are enough if the title has at least two words, all of them occur in the name, and it is the only such entry on your platform.
- **If IGDB finds nothing**, Grabbelkiste asks again without hyphens and apostrophes, and without the subtitle after " - ".
- **After an update**, "Try the open ones again" under "Metadata" looks up the open games once more with the new rules.
- **You decide everything else** under "Metadata": one click on the right entry takes it over. With "None of these", the game is not looked up again.
- **Your own details come first.** What you entered yourself and covers from your folders are never overwritten. Automatic matching only fills gaps and at most improves the spelling of the title.
- IGDB has descriptions and genres in English only.
- IGDB allows four requests per second. With a thousand games, the first run therefore takes a few minutes. It runs in the background.
- Files whose year is only one off from that of the game end up with the same game.

## In addition to IGDB or instead of it: TheGamesDB

This is optional too. TheGamesDB is a second, free database maintained by volunteers. It knows some older or rare games that IGDB has nothing for.

- **Setting it up:** Request your own API key in the forum of TheGamesDB (you need an account there). Enter it under "Settings → Metadata sources". Like the IGDB access, it is stored unencrypted in the database.
- **With IGDB**, Grabbelkiste asks IGDB first. TheGamesDB is only asked about games for which IGDB has no certain entry, and about games without a cover or description. What came from IGDB stays; TheGamesDB only fills gaps.
- **Without IGDB**, TheGamesDB does it all: covers, genres, year and description.
- **Choosing yourself:** On the page of a game, "Find on TheGamesDB" lets you find the right entry, also under another name. "Remove entry" takes back a wrong one; the game is then no longer looked up there automatically.
- **Requests are limited.** A key only allows a certain number of requests per month; "Settings → Metadata sources" shows how many are left. Grabbelkiste needs about one per game. When they are used up, matching stops, and it continues the next month when you start it again.
- **What is sent:** only the titles of the games, the numbers of their platforms at TheGamesDB and the numbers of the chosen entries.
- TheGamesDB lists a game once per platform. Grabbelkiste takes the entry that has a cover and a description.

## Organizing

"Create preview" works out where your imported files belong according to the naming templates. This works without write access too. Files are moved only when you confirm, and exactly as the preview shows. Entries you deselect stay where they are.

**Write access:** At first, the games folder is mounted read-only. To move files, set `GAMES_MODE=rw` in `.env` and restart the container. The user from `PUID`/`PGID` must be allowed to write in the folder.

**Folder order:** The choice is yours, under "Settings → Naming". If you change it, create a new preview afterwards.

| Order | Example | Fits if |
|---|---|---|
| Game, then platform (default) | `Comet Kart/Super Nintendo/Comet Kart.sfc` | you have a game for several platforms |
| Platform, then game | `snes/Comet Kart.sfc`, `ps2/Glacier Peak/Glacier Peak.iso` | emulators or programs such as RomM read the same folder |

If the platform comes after the game, an unpacked PC game keeps its own folder inside it. If the whole root folder belongs to one platform, there is no platform folder.

**Templates:** For finer control, edit the templates there. There is one each for PC, consoles, retro on disc and other retro games.

- By default, Grabbelkiste only sorts into folders; file names stay the same.
- `{platform}` is the name of the platform. If the placeholder comes first, it is the folder in which most games of the platform already lie. If you want a different one, write it out, for example `PC/{title}/{role}`.
- For updates, patches and DLC, `{role}` is their folder (`Updates`, `Patches`, `DLC`). For extras it is `Extras` with a subfolder for their type: `Extras/Manuals`, `Extras/Soundtrack`, `Extras/Artbook`, `Extras/Wallpapers`, `Extras/Videos`. For the game itself it is empty.
- `{dat}` is the name according to the DAT file if the dump is good, otherwise the current file name. More on this under "Checking dumps".
- Brackets around empty placeholders are dropped: without a year, `{title} ({year})` becomes just the title.
- Characters that Windows does not allow are replaced.

**What Grabbelkiste takes care of:**

- Files are only moved within a root folder. Copies and hard links are only made from the inbox, and only if you chose that there. Nothing is overwritten.
- Files that belong together (`.cue` with `.bin`, installers with parts) keep their names, because they find each other by these names. The same goes for arcade games.
- Saved games and pictures with the same name move along. Other files in the folder of a game move along if the whole game moves.
- If several games lie in one folder, files with CD keys go to the game whose file name, title or abbreviation fits: `IH2CD_Key.txt` belongs to `IH2_D1.iso`. Other files then stay where they are.
- Folders such as `Crack` or `NoCD` do not count as games of their own. They move with the game they lie next to.
- Anything the next scan would recognize differently after the move stays where it is.
- "Probably a duplicate" means that a file with the same name and size is already at the target. Whether the content is the same too, you find out under "Duplicates".

Under "History" you see every run and can undo it. If the app is interrupted halfway, it carries on from there after a restart.

## Duplicates

Grabbelkiste looks for files with the same content, whatever they are called. This works without write access too.

- **How files are compared:** Only entries of the same size are considered. For large files, samples are compared first, and only what still looks the same is read in full. Only a complete match counts as a duplicate.
- **Time:** Reading large images can take hours. You can cancel the search under "Tasks". Grabbelkiste remembers the files it has finished reading until they change. While the search runs, other tasks wait.
- **Which copy stays:** The suggestion is the copy that lies where your folder order and templates put it ("Settings → Naming"). If none does, a copy in the right folder under another name comes next, then the copy in the library with the shortest path. With "Keep copies in" you set one folder for all of them; single cases can be changed in the list. If only the other copy is in the library, the one that stays takes its place.
- **Cleaning up:** The other copies go to the trash. Right before that, Grabbelkiste checks that the copy to keep is still there and unchanged. If not, nothing happens.
- **"Filed differently":** The content is the same, but the copies belong to different games or platforms, for example the same soundtrack for Windows and Linux. Such cases are not preselected.
- Grabbelkiste does not recognize the same ROM as a duplicate if one copy is packed and the other is not.

## Checking dumps

Grabbelkiste compares your ROMs and disc images with the lists of known good dumps. This needs no write access.

1. Get the DAT files for your platforms. You find cartridges at [No-Intro](https://datomatic.no-intro.org/) and discs at [Redump](http://redump.org/downloads/). Grabbelkiste downloads nothing itself.
2. Add them under "Check dumps", one by one or as a ZIP archive. If an archive contains several, Grabbelkiste only takes those for platforms you have something for. A newer edition replaces the older one.
3. Start the check. After a scan has found new files, check them the same way.

- **Platform:** It follows from the name of the DAT file. If it is wrong, choose another. A platform can have several DAT files.
- **Time:** Only files whose size fits a known dump and that the search for duplicates has not read yet are read. Cartridges are done quickly; many large images can take hours. After a cancellation, the next check carries on from there.
- **Good dump:** The content is exactly that of a known dump. The name does not matter. Grabbelkiste checks ZIP, 7z and RAR archives from the inside without unpacking them, and headers in front (NES, SNES) or a different byte order (Nintendo 64) are no problem.
- **Not listed:** The content is in no DAT file. This is also the case for fan translations and hacks, so it does not mean that the file is broken.
- **Incomplete:** For a game made of several files, only some match. Cue sheets do not count, because everyone writes them differently.
- **Cannot be checked:** CHD, RVZ, CSO and unpacked folders do not contain the original data unchanged. Grabbelkiste cannot read archives with a password or archives split into several parts.
- **Time for 7z and RAR:** A "solid" archive has to be read through up to the file in question. Large solid archives therefore take longer than ZIP files.
- **Other name:** Under "Settings → Naming", set the file name for retro games to `{dat}`, and good dumps get the name from the DAT file. All others keep theirs.
- **Missing games:** You have a game if you have any version of it. Prototypes, demos and unlicensed games are left out. A game that has a completely different name in your collection can still show up here as long as its dump is not recognized.

## Trash

- The trash takes files that a newer version has replaced, duplicates, and files from the import list. To put current files of the library there, first take them out of it with "Undo import".
- The trash is the folder `.grabbelkiste-trash` in the root folder. It therefore keeps taking up space until you empty it. It never empties itself.
- "Put back" returns files to their old place, in the library too.
- If you remove a root folder from Grabbelkiste, the app forgets what was in its trash. The files stay in the folder `.grabbelkiste-trash`.

## Versions and patch chains

- Grabbelkiste marks older versions as "Outdated". Nothing is deleted.
- **Newest version only:** The newest game and the newest update count. This applies automatically as long as there are no patches.
- **Base and patch chain:** All patches count, in the order shown. This applies automatically as soon as there is a patch. If a patch in between is missing, the game is "Incomplete". Grabbelkiste only detects gaps for patches whose name states the version they start from (`patch_game_1.0_(1)_to_1.1_(2).exe`).
- If two versions cannot be compared, or the newer one lacks a language, nothing is marked as outdated.
- On the page of the game you can change the rule, correct versions and set files to "Always keep".

## Settings

Everything you set up once is under "Settings":

- **Root folders:** where your games are, and an inbox for each.
- **Naming:** folder order and naming templates for "Organize".
- **Platforms:** which folder names and extensions belong to which platform.
- **Metadata sources:** the access to IGDB and TheGamesDB. Matching itself, and the choice when it is unclear, are under "Metadata".
- **Notifications** and **Access** (API key), see below.

### Notifications

Grabbelkiste tells you when there is something new in the inbox, when something is wrong, and when a task of more than five minutes is done. You choose which of these you want to hear about.

- For each service, enter an address, for example `ntfy://my-topic` or `discord://…`. What it looks like is explained by [Apprise](https://appriseit.com/services/), which delivers the messages.
- Without an address, nothing is sent. With one, game titles and, if there are problems, folder paths go to that service.
- The address can contain credentials. Grabbelkiste only shows it shortened, but stores it readably in the database and therefore in the backups too.
- Grabbelkiste reports a problem once, as soon as it has lasted a quarter of an hour.

### Access

- **API key:** Other programs use it to access the API, in the header `X-Api-Key`. The key allows everything you may do yourself, including deleting files. Only a checksum is stored, so you see the key exactly once.

## System

- **Health:** This tells you when a root folder or inbox is not reachable, the last scan had problems, less than 5 GB is free, or the access to IGDB or TheGamesDB no longer works. A red mark then appears in the menu.

### Backups

- Grabbelkiste backs up its database every day, before an update changes the database, and before restoring. This also happens while other tasks are running. The last seven daily backups are kept, and three of each other automatic kind. Only you delete your own backups.
- They contain the library, collections, settings and history, but neither covers nor games. The backups are in `config/backups` and therefore on the same disk, so download one now and then.
- A backup contains your credentials for IGDB and TheGamesDB, the addresses for notifications and the checksum of your password. Do not pass it on.
- **Restoring** works as long as no task is running. Your files stay as they are, and a new scan follows. Your password and the API key stay as they are today. What went to the trash since the backup is still in `.grabbelkiste-trash`, but is no longer shown.
- **Moving to a new server:** Put the downloaded file into `config/backups` there. It then appears in the list. If the covers should come along, stop the container and copy the whole folder `config/` instead.

## Statistics and export

Under "Statistics" you see how much space each platform takes, and how much goes to outdated files and the trash. From there you export the library: as CSV for a spreadsheet, with one row per game and platform, or as JSON with all files.
