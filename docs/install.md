# Installing CampMemories.ai

Two parts:
- **The server** runs in Docker on the NAS. It lists the footage, keeps the pool and the queue, and wakes the Mac.
- **The Mac app, CC CampMemories.ai,** sets the Mac up as the worker. The worker indexes the clips and makes the edits overnight. The app lives in the menu bar.

You queue videos on the server's web page, from any computer.

This guide is for a Synology NAS (DSM 7.2 or later). For UGREEN or Unraid, see [nas-agent/README.md](../nas-agent/README.md); the Mac part is the same. Plan about an hour, plus the first night of indexing.

**CampMemories.ai never changes your video files.** On the footage share it writes only inside hidden `.cc-index` folders beside the clips: a small proxy and the analysis for each clip. Finished videos go to their own share.

## Starting over from the old "Sherpa" install

Skip this on a NAS and Mac that never had it.
- **NAS:**
  - In Container Manager → Project, select `sherpa`, then **Action → Stop** and **Delete**. Delete its image under **Image**.
  - Delete the folders `docker/sherpa` and `docker/sherpa-server`. The old catalog and token go with them.
  - **The hidden `.sherpa` folders** beside your clips hold the old proxies and analysis:
    - **Keep them** (recommended): the new server renames each to `.cc-index` and reuses it, so those clips aren't indexed again.
    - **To start completely fresh**, delete them. File Station shows them once "Show hidden files" is on in its settings.
  - The old edits share can stay, or be renamed to `CampMemories Edits` (Control Panel → Shared Folder → Edit).
- **Mac:** nothing to do. The app removes the old Sherpa background worker when it installs its own, and moves the old cache, so clips indexed before aren't redone.

## 1. On the NAS

1. **Package Center:** install **Container Manager**.
2. **Control Panel → Shared Folder:**
   - **Your footage share** (for example `Footage`): nothing to change.
   - **A share for finished videos:** create `CampMemories Edits`. The Mac writes into it; the container doesn't need it.
   - **The `docker` share** (Container Manager creates it): make two folders, `docker/campmemories` for the app's data and `docker/campmemories-server` for its program.
3. **Copy what's inside the repository's `nas-agent` folder into `docker/campmemories-server`.** Use File Station, or SMB from the Mac.
   - `Dockerfile`, `compose.yaml`, `pyproject.toml`, `uv.lock` and `src` must sit directly in `docker/campmemories-server`.
   - If they end up in a `nas-agent` folder inside it, the build fails with "unable to evaluate symlinks in Dockerfile path".
4. **Edit `docker/campmemories-server/compose.yaml`** (Text Editor package, or on the Mac before copying). Change the lines marked `CHANGE`:
   - **Footage line:** `/volume1/Footage:/footage/Footage`. The name after `/footage/` is the share's name in CampMemories.ai. Use the NAS share's own name, so the Mac app can mount it by that name.
   - **Data line:** `/volume1/docker/campmemories:/data`.
   - **`TZ`:** your time zone.
   - **`CAMPMEMORIES_MAC_ADDRESS`:** the Mac's Ethernet address, for the nightly wake-up (System Settings → Network → Ethernet → Details → Hardware).
   - **`CAMPMEMORIES_WAKE_AT`:** when to wake the Mac if there's work, for example `23:00`.
5. **Container Manager → Project → Create:**
   - Name: `campmemories`.
   - Path: `docker/campmemories-server`.
   - Choose **"Use existing docker-compose.yml"** (the file is `compose.yaml`), then Next → Done. The first build takes a few minutes.
6. **Check it:** open `http://<nas-address>:8750/health` in a browser. It should answer `{"ok": true, ...}`.
7. **The token:** it's in `docker/campmemories/token.txt`. Download it to the Mac with File Station (for example to Downloads). The Mac app reads it, and the server page asks for it once in each browser.

Open `http://<nas-address>:8750`, enter the token, and the page lists your footage within a minute or two.

## 2. On the Mac (Apple Silicon, macOS 14 or later)

1. **ffmpeg, for now:** install Homebrew from [brew.sh](https://brew.sh), then run `brew install ffmpeg` in Terminal. A later version of the app carries its own.
2. **Get the app:**
   - **Download it:** on GitHub, open the repository's **Actions** tab and the latest green run, then download **CC CampMemories.ai** under Artifacts (you need to be signed in to GitHub). Unzip it twice; the second zip holds the app.
   - **Or build it** on a Mac with Xcode: `mac-app/CampMemories/build.sh --zip` from the repository. It lands in `mac-app/build`.
3. **Drag CC CampMemories.ai into Applications.** The first time, right-click it → **Open** → **Open**. It isn't signed with an Apple Developer account, so macOS asks once.
4. **The setup window** opens by itself:
   1. **Server:** type the NAS address (for example `192.168.1.20`), then **Choose token.txt…** and **Connect**. It lists the footage shares the server watches.
   2. **Footage shares:** **Mount from the NAS** for each one. macOS asks for your NAS login; tick **Remember this password in my keychain**.
   3. **Where finished videos go:** check the share name (`CampMemories Edits`) and **Mount from the NAS**. You can also **Choose folder…** inside it.
   4. **This Mac:** its name on the server. Leave the suggested one unless you have more than one Mac.
   5. **Install and start.** The first time it downloads Python and the worker's packages (a few GB), which takes several minutes. Leave **Open at login** on: the app keeps the shares mounted.
   - When it says the worker is running, close the window and delete `token.txt` from Downloads.
5. **For a Mac with no screen:**
   - **Users & Groups → Automatically log in as:** your user. The worker runs in your login session. This isn't available while FileVault is on.
   - **Energy:** turn on "Wake for network access" and "Start up automatically after a power failure". Use wired Ethernet.
6. **Check it:** the menu-bar icon (mountains) should say **Idle** or what it's working on. `http://<nas-address>:8750/live` should show the Mac as **Connected** within 30 seconds.

**The menu bar:**
- **Mountains, outlined:** idle. **Filled:** working, with the clip, the step, and the export %.
- **Warning triangle:** something needs a look, such as a share that isn't mounted, the server out of reach, or the worker stopped.
- **Pause / Resume the worker:** pausing stops it at once. A job it had goes back to the queue.
- **Open server page / Open live page.** **Show the worker's log.** **Setup…** to change anything.
- **Quitting the app doesn't stop the worker.** It only stops the menu and the remounting of shares.

**If macOS blocks the worker from a folder:** the log (menu → Show the worker's log) shows "Operation not permitted". Open System Settings → Privacy & Security → **Full Disk Access**, click +, press Cmd-Shift-G, and add `~/Library/Application Support/CampMemories/worker/venv/bin/python3`. Then choose Setup… → **Save and restart the worker**.

## 3. The first real test

1. **Pool one folder first.** On the server page, under **Add footage**, open the share with its arrow and tick one day's folder. It's added to the pool right away, subfolders included.
2. **Watch it index** on the menu or on `/live`. The first clip also downloads the speech and vision models (about 2.4 GB).
3. **Queue a video** under **Videos**:
   - a title, a length (for example 1 minute) and 1 to 5 variants;
   - its source folders in the tree;
   - the most drone footage it may use (20% unless you change the default);
   - optionally a music track.

   Edits start once indexing is done.
4. **In the morning:** `CampMemories Edits/<date> <title>/<title> A/` holds the MP4, an `.fcpxml` for Final Cut or Resolve, `edl.json` and `report.md`. The report says which moments were used and why.

The prompt and description are saved with each video, but they don't steer the cut yet.

## Updating

- **Server:** copy the new `nas-agent` files over the old ones in `docker/campmemories-server` (keep your `compose.yaml`). Then Container Manager → Project → `campmemories` → **Action → Build**. The catalog in `docker/campmemories` is kept.
- **Mac:** quit the app (menu → Quit), replace it in Applications with the new one, and open it. It updates the worker by itself, keeping every setting.

## Removing it from a Mac

1. Turn off **Open at login** in the menu, then quit the app and delete it.
2. Remove the background worker with this Terminal command:
   `~/Library/Application\ Support/CampMemories/worker/venv/bin/campmemories service uninstall`
3. Optionally delete `~/Library/Application Support/CampMemories` and `~/Library/Caches/CampMemories` (the analysis cache).

## Live status from outside

See [remote-status.md](remote-status.md) for the Cloudflare tunnel, so the team can check the live page from anywhere.
