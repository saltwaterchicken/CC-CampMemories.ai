# Installing for a first real test (Synology DS420+ and the studio Mac)

This gets the whole loop running on real footage:
1. the NAS lists the footage;
2. you add folders to the pool;
3. the Mac indexes them;
4. you queue tonight's videos on the server page;
5. the Mac makes them and saves them to an edits share on the NAS.

Plan about an hour, plus the first night of indexing.

**What this version is, and isn't:**
- The edit queue runs from the server's web page. The Mac app is still the mock-up (`docs/mac-app-mockup.html`).
- Edits are cut by the current engine. It picks the best moments, gives every day its share, and keeps the night shots.
- **The prompt and description are saved** with each video and printed in its report, but they don't steer the cut yet. Reference videos aren't supported yet. There's no online AI.
- **Variants:** each video can have 1 to 5. B to E use a different seed and avoid the moments earlier variants used, so each is a different cut. If the pool is too small for that, a variant shares moments, and its report says so.
- **CampMemories.ai never changes your video files.** On the footage share it writes only inside hidden `.cc-index` folders: a small proxy and the analysis for each clip. Finished edits go to their own share.

## 1. On the NAS (DSM 7.2 or later)

1. **Package Center → install Container Manager.**
2. **Shared folders** (Control Panel → Shared Folder):
   - **Your footage share** (for example `Footage`): nothing to change.
   - **A new share for finished edits,** for example `CampMemories Edits`. The Mac writes into it; the container doesn't need it.
   - **The `docker` share:** Container Manager creates it. Make a folder `docker/campmemories` (the app's data) and a folder `docker/campmemories-server`.
3. **Copy what's inside the `nas-agent` folder** from the repository into `docker/campmemories-server`, for example over SMB from the Mac, or with File Station. `Dockerfile`, `compose.yaml`, `pyproject.toml`, `uv.lock` and `src` must sit directly in `docker/campmemories-server`, not in a `nas-agent` folder inside it. Otherwise the build fails with "unable to evaluate symlinks in Dockerfile path".
4. **Edit `docker/campmemories-server/compose.yaml`** (Text Editor package, or on the Mac before copying). Change the lines marked `CHANGE`:
   - **Footage line:** `/volume1/Footage:/footage/Footage`. The name after `/footage/` is the share's name in CampMemories.ai, and the Mac uses the same name below.
   - **Data line:** `/volume1/docker/campmemories:/data`.
   - **`TZ`:** your time zone.
   - **`CAMPMEMORIES_MAC_ADDRESS`:** the Mac's Ethernet address, for the nightly wake-up. **`CAMPMEMORIES_WAKE_AT`:** for example `23:00`.
   - **Optional, to forbid even the `.cc-index` folders** for a first look: add `:ro` to the end of the footage line. The results then stay in the catalog only.
5. **Container Manager → Project → Create:**
   - Name: `campmemories`.
   - Path: `docker/campmemories-server`.
   - Choose **"Use existing docker-compose.yml"** (the file is `compose.yaml`).
   - Then Next → Done. The first build takes a few minutes.
6. **Check it.** From the Mac, open `http://<nas-address>:8750/health`; it should answer `{"ok": true, ...}`.
7. **The token:** it's in `docker/campmemories/token.txt`. Download it to the Mac with File Station (for example to Downloads). You'll paste it into the status page once, and the Mac install copies it.

Open `http://<nas-address>:8750`, enter the token, and the page lists your footage within a minute or two.

## 2. On the Mac

1. **Install the tools:**
   - `brew install uv ffmpeg git`
   - Clone the repository (or use your checkout), then from the `prototype` folder run `uv sync --all-extras`.
   - The first index downloads about 2.4 GB of models (speech and vision).
2. **Mount the shares:**
   - Finder → Go → Connect to Server: `smb://<nas-address>/Footage`, then `smb://<nas-address>/CampMemories Edits`.
   - Tick "Remember this password in my keychain".
   - Then System Settings → General → **Login Items**: add both mounted shares, so they come back after a restart.
3. **Install the background worker.** Run this from the `prototype` folder, with your share names:

   ```bash
   uv run campmemories service install --server http://<nas-address>:8750 --token-file ~/Downloads/token.txt --share Footage=/Volumes/Footage --edits-out "/Volumes/CampMemories Edits"
   ```

   - It installs the worker into Application Support and starts it. From then on it starts at every login, and restarts if it stops.
   - It keeps the Mac awake only while a job runs.
   - It waits, instead of failing, while a share isn't mounted. The live page shows that as a problem.
   - Delete `~/Downloads/token.txt` afterwards; the install keeps its own private copy.
4. **Settings for a Mac with no screen:**
   - **Users & Groups → Automatically log in as:** your user. The worker runs in your login session. Auto-login is unavailable while FileVault is on.
   - **Energy:**
     - turn on "Wake for network access";
     - turn on "Start up automatically after a power failure";
     - use wired Ethernet.
5. **Check it:**
   - `uv run campmemories service status` shows the state and the end of the log.
   - `http://<nas-address>:8750/live` should show the Mac as **Connected** within 30 seconds.

### Permissions (not yet tried on a fresh Mac)

macOS may ask once whether the worker can use files on a network volume. On a Mac with no screen, connect with Screen Sharing and click Allow.

If `campmemories service status` shows "Operation not permitted":
1. Open System Settings → Privacy & Security → **Full Disk Access**.
2. Click +, press Cmd-Shift-G, and add `~/Library/Application Support/CampMemories/worker/venv/bin/python3`.
3. Run the install command again.

## 3. The first real test

1. **Pool one folder first.** On the server page (`:8750`), under **Add footage**, open the share with its arrow and tick one day's folder. It's added to the pool right away, subfolders included.
2. **Watch it index** on `/live`, which shows the clip, step and speeds. Note how long one long 4K clip takes. Long clips haven't been through the worker before.
3. **Queue a video** under **Videos**. Tick its source folders in the tree (or "The whole pool"); the most drone footage it may use starts at the saved default (20% until you change it):
   - a title;
   - 1 minute long;
   - 2 variants;
   - that folder as the source;
   - optionally a music track.
   Edits start once indexing is done.
4. **In the morning:** `CampMemories Edits/<date> <title>/<title> A/` holds the MP4, an `.fcpxml` for Final Cut or Resolve, `edl.json` and `report.md`. The report says which moments were used and why.

**Worth noting for the next session:**
- indexing time per hour of footage;
- any clip that failed (`/live` lists them);
- whether the `.fcpxml` opens in Resolve or Final Cut;
- what's wrong with the cuts. Edit quality is parked, but notes help.

## Updating

- **Server:** copy the new `nas-agent` folder over the old one (keep your `compose.yaml`), then Container Manager → Project → campmemories → **Action → Build**. The catalog in `docker/campmemories` is kept.
- **Mac:** pull the new code and run the same `campmemories service install` command again. The token is kept, so `--token-file` can be left out.
- **Removing the worker:** `uv run campmemories service uninstall`.

### Updating an install from before the rename (when it was called Sherpa)

Nothing is indexed again, and nothing needs renaming by hand:
- **NAS:** update as above. Your project, data folder and `compose.yaml` can keep their old names. Its `SHERPA_*` settings still work.
  - The server renames each hidden `.sherpa` folder to `.cc-index` as it scans. It renames only that folder, never a clip.
  - On a read-only share it leaves `.sherpa` alone and still reads it.
- **Mac:** pull, then run `uv sync --all-extras` and the install command with `campmemories` in place of `sherpa`.
  - It stops and removes the old Sherpa worker.
  - It moves the `CCVideoSherpa` folders (cache, catalogs, log and saved token) to `CampMemories`.
  - It builds the worker's environment again, which takes a few minutes.
- **Browser:** the server page keeps the token it remembered.

## Live status from outside

See [remote-status.md](remote-status.md) for the Cloudflare tunnel, so the team can check the page from anywhere.
