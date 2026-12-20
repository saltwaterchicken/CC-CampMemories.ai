# Installing CampMemories.ai from scratch

There are two parts:
- **The server** runs in Docker on the NAS. It lists the footage, keeps the pool and the queue, and wakes the Mac at night.
- **The Mac app, CC CampMemories.ai,** makes the Mac the worker. The worker indexes the clips and makes the videos. The app lives in the menu bar.

You queue videos on the server's web page, from any computer on the network.

This manual is for a Synology NAS on DSM 7.2 and an Apple Silicon Mac on macOS 14 or later. Button names are as DSM and macOS show them; a newer version may word one slightly differently. For UGREEN or Unraid, see [nas-agent/README.md](../nas-agent/README.md) for the server; the Mac part is the same.

Plan about an hour, plus the first night of indexing.

**What you need before starting:**
- A Mac with this repository (the `CC-CampMemories-ai` folder) for copying the server's files.
- The beta Mac, wired to the same network as the NAS.
- The NAS login of a DSM user who may read and write the shares below. The Mac uses this login to mount them.

**CampMemories.ai never changes your video files.** On the footage share it writes only inside hidden `.cc-index` folders beside the clips: a small proxy and the analysis for each clip. Finished videos go to a share of their own.

---

## Part 1: The NAS

### 1.1 Note the NAS's address

1. In DSM, open **Control Panel → Network → Network Interface**.
2. Select **LAN 1** (or the bond, if the two ports are bonded) and note its **IP address**, for example `192.168.1.20`.
3. **Keep that address fixed.** In your router, reserve it for the NAS (often called a "DHCP reservation"). Otherwise the Mac loses the server when the address changes.

In this manual, `<nas>` stands for that address.

### 1.2 Turn on file sharing for Macs

1. **Control Panel → File Services → SMB** tab.
2. Tick **Enable SMB service**, then **Apply**.

### 1.3 Make the shares

Make three shared folders: **Control Panel → Shared Folder → Create → Create Shared Folder**. For each one, the wizard goes like this:
- **Set up basic information:** type the **Name**, keep **Location** on Volume 1, and leave the boxes as they are. Then **Next**.
- **Encrypt this shared folder:** leave it off. **Next**.
- **Configure advanced settings:** leave everything off. **Next**.
- **Confirm settings:** **Next**.
- **Configure user permissions:** tick **Read/Write** for your user (the one the Mac will log in with). Then **Apply**.

The three shares:

| Name | What it's for |
|---|---|
| **`Footage`** | Your video files, in any folders you like, e.g. one per day or per week. Skip this one if your footage share already exists, and use its name wherever this manual says `Footage`. |
| **`CampMemories Edits`** | Where the finished videos go. The Mac writes into it. |
| **`docker`** | The server's program and data. Installing Container Manager (next step) usually makes this one by itself; make it only if it isn't in the list afterwards. |

A footage share name **without spaces** is simplest. If yours has spaces, see the note in step 1.6.

### 1.4 Install Container Manager

1. Open **Package Center**, search for **Container Manager**, and click **Install**.
2. When it asks where to put the `docker` folder, choose Volume 1.
3. Check **Control Panel → Shared Folder** now lists **`docker`**. If it doesn't, make it as in step 1.3.

### 1.5 Make the server's two folders

1. Open **File Station** and click the **docker** share.
2. **Create → Create folder**, name it **`campmemories`**. This holds the server's data: its catalog and token. Keep it backed up.
3. **Create → Create folder** again, name it **`campmemories-server`**. This holds the server's program.

### 1.6 Copy the server's files

1. On the Mac with the repository, in Finder: **Go → Connect to Server…**, type `smb://<nas>/docker`, then **Connect**. Log in with your NAS user and tick **Remember this password in my keychain**.
2. In another Finder window, open the repository folder **`CC-CampMemories-ai`**, then **`nas-agent`**.
3. Press **Cmd-A** to select everything in `nas-agent`, and drag it into **`docker` → `campmemories-server`**.
   - `Dockerfile`, `compose.yaml`, `pyproject.toml`, `uv.lock` and `src` must sit **directly** in `campmemories-server`, not in a `nas-agent` folder inside it. Otherwise the build fails with "unable to evaluate symlinks in Dockerfile path".
   - Finder doesn't select hidden files, so this leaves out the Mac's own `.venv` folder, which the NAS doesn't need.
4. **Fill in `compose.yaml`**, as below.

#### Filling in compose.yaml

`compose.yaml` tells Container Manager how to run the server: which folders it may see, and a few settings. **You change at most three values, and nothing else.**

**This is what you're looking for:** the middle of the file, with the lines to change highlighted and example values filled in. The numbers on the left are line numbers, to help find your place; they aren't in the file.

![compose.yaml with the lines to change highlighted: 1 time zone, 2 the Mac's Ethernet MAC address (optional), 3 wake time, 4 the footage share's name in both places](images/compose-yaml.png)

**Before you start, have these ready:**

| What | Where to find it | Example |
|---|---|---|
| Your footage share's exact name | Control Panel → Shared Folder | `Footage` |
| Your time zone | the list in the table below | `America/Chicago` |
| Only if the Mac may sleep: its Ethernet MAC address | on that Mac: System Settings → Network → Ethernet → Details… → Hardware → **MAC Address** | `a1:b2:c3:d4:e5:f6` |

**Open the file without breaking it.** This kind of file is fussy:
- **Spaces at the start of a line matter.** Never add or remove them, and never use Tab.
- **Quotes must be plain straight quotes** (`"`), not curly ones. TextEdit makes curly quotes as you type, which breaks the file. So:
  - **Easiest:** in DSM, install **Text Editor** from Package Center. In File Station, right-click `compose.yaml` → **Open with Text Editor**.
  - **Or TextEdit on the Mac:** first turn off **Edit → Substitutions → Smart Quotes**, and check the file opened as plain text (**Format** offers **Make Rich Text**, not **Make Plain Text**).
- Text after a `#` is only a note for people. The server ignores it.

**The changes.** Each line to change has `# CHANGE` at its end. Change only the value each step names; leave the spaces before it and the note after it alone.

1. **Time zone.** Find:

   ```yaml
         TZ: America/Chicago                # CHANGE: your time zone, for the daily wake-up time
   ```

   If you're in Central time, leave it. Otherwise replace only `America/Chicago`:

   | Your time | Write |
   |---|---|
   | Eastern | `America/New_York` |
   | Central | `America/Chicago` |
   | Mountain | `America/Denver` |
   | Mountain, Arizona | `America/Phoenix` |
   | Pacific | `America/Los_Angeles` |

2. **Waking the Mac: skip this if the Mac never sleeps.** Find:

   ```yaml
         CAMPMEMORIES_MAC_ADDRESS: ""       # CHANGE: the Mac's Ethernet MAC address, e.g. a1:b2:c3:d4:e5:f6
   ```

   - **The Mac stays on all the time** (recommended; step 2.1 sets that up): leave the line exactly as it is, with nothing between the quotes. The server then never tries to wake it.
   - **The Mac may sleep:** type its Ethernet MAC address between the two quotes, e.g. `CAMPMEMORIES_MAC_ADDRESS: "a1:b2:c3:d4:e5:f6"`. The server wakes it at the time on the next line (`CAMPMEMORIES_WAKE_AT`, `"23:00"` unless you change it; for more than one time a day, separate them with commas, e.g. `"23:00, 11:00"`), and only if there's work waiting.
     - It must be the **Ethernet** address. A sleeping Mac can only be woken through its wired port.
     - An IP address won't do: a sleeping Mac doesn't answer at its IP address, so the wake-up signal is addressed to its network card's MAC address instead.

3. **The footage share.** Further down, under `volumes:`, find:

   ```yaml
         - /volume1/Footage:/footage/Footage
   ```

   **The share's name appears twice in this line: once after `/volume1/` and once after `/footage/`. Change both to your share's exact name.**

   - **Share called `Footage`:** leave the line as it is.
   - **Share called `Camp2027`:** `- /volume1/Camp2027:/footage/Camp2027`
   - **A name with spaces, e.g. `Camp Footage`:** also put quotes around everything after the dash: `- "/volume1/Camp Footage:/footage/Camp Footage"`
   - **More than one footage share:** add a line for each, starting with the same spaces and `- `.

   Capital letters must match the share's name exactly.
   - Why twice: `/volume1/Camp2027` says where the share is on the NAS. `/footage/Camp2027` is the name the server shows it under, and the Mac app mounts the share by that name, so the two must match.

**Leave everything else as it is**, including:
- the data line, `- /volume1/docker/campmemories:/data`, which already matches the folder from step 1.5;
- the edits line, `- "/volume1/CampMemories Edits:/edits:ro"`, which matches the share from step 1.3 (on Unraid: `/mnt/user/CampMemories Edits`);
- `CAMPMEMORIES_VIEW_PORT`;
- the `cloudflared` part at the bottom, whose lines all start with `#`.

**When you're done,** the middle of the file looks like this, with your own values:

```yaml
    environment:
      TZ: America/Chicago                # CHANGE: your time zone, for the daily wake-up time
      CAMPMEMORIES_MAC_ADDRESS: ""       # CHANGE: the Mac's Ethernet MAC address, e.g. a1:b2:c3:d4:e5:f6
      CAMPMEMORIES_WAKE_AT: "23:00"      # when to wake the Macs if jobs are waiting; several: "23:00, 11:00" ("" = never)
      ...
    volumes:
      ...
      - /volume1/Footage:/footage/Footage
      ...
      - /volume1/docker/campmemories:/data
```

Save the file (Cmd-S). If TextEdit asks about the file ending, keep `.yaml`.

**If you get it wrong,** step 1.7 stops with an error that names the line. Copy `compose.yaml` from the repository again and redo the changes.

### 1.7 Build and start the server

1. Open **Container Manager → Project → Create**.
2. **Project name:** `campmemories`.
3. **Path:** click **Set Path** and choose **docker → campmemories-server**.
4. **Source:** choose **Use existing docker-compose.yml**. It finds `compose.yaml`. Then **Next**.
5. **Web portal settings:** leave **Set up web portal via Web Station** off. **Next**.
6. **Summary:** tick **Start the project once it is created**, then **Done**.

The first build takes a few minutes. When the project shows **Running** with a green dot, it's up.

### 1.8 Check it

1. In a browser on any computer, open `http://<nas>:8750/health`. It should answer with a line starting `{"ok": true`.
2. If it doesn't, open **Container Manager → Container → campmemories-server → Details → Log** and send me a screenshot.

### 1.9 Get the token

The token is the server's password. The Mac and the web page need it.
1. In **File Station**, open **docker → campmemories**. The server made **`token.txt`** there when it first started.
2. Right-click it → **Download**, and save it to the beta Mac (or move it there later, for example by AirDrop). You'll choose it in the Mac app.
3. Open `http://<nas>:8750` in a browser, paste the token's text, and click **Open**. Within a minute or two the **Add footage** tab lists your footage. The browser remembers the token.

The NAS is done.

---

## Part 2: The beta Mac

### 2.1 Settings for a Mac that runs on its own

In **System Settings**:
- **Users & Groups → Automatically log in as:** your user. The worker runs in your login session.
  - This isn't offered while FileVault is on (**Privacy & Security → FileVault**).
- **Energy** (on some Macs, **Battery → Options**):
  - **Wake for network access:** on.
  - **Start up automatically after a power failure:** on.
  - **Prevent automatic sleeping when the display is off:** on.
- Use **wired Ethernet**.

### 2.2 ffmpeg

Nothing to do. The app uses ffmpeg to read and write video, and it carries its own (an LGPL build; its licence is in
the app under `Contents/Resources/licenses/ffmpeg`). No Homebrew or Terminal is needed.
- A Mac set up with an older version of the app may still have Homebrew's ffmpeg. It can stay; the worker uses the
  app's copy first. To remove it: `brew uninstall ffmpeg`.

### 2.3 Get the app

1. On GitHub, open the repository's **Actions** tab and click the most recent run with a green tick. You need to be signed in to GitHub.
2. At the bottom of the run's page, under **Artifacts**, click **CC CampMemories.ai** to download it.
3. Unzip it twice: double-click the download, then the **CC CampMemories.ai.zip** inside.
4. Drag **CC CampMemories.ai** into **Applications**.
5. **The first time**, right-click it → **Open**, then **Open** again in the dialog. macOS asks this once, because the app isn't signed with an Apple Developer account.

To build it instead, on a Mac with Xcode: `mac-app/CampMemories/build.sh --zip` from the repository. The app lands in `mac-app/build`.

### 2.4 Set it up

The **CC CampMemories.ai Setup** window opens by itself. Work down its five sections.

**1. The server on the NAS**
1. **Address:** type `<nas>`, for example `192.168.1.20`. Port 8750 is added for you.
2. **Choose token.txt…** and pick the file from step 1.9. You can also paste the token into **Token**.
3. Click **Connect**. It should say **Connected. The server watches: Footage.**

**2. Footage shares**
- For each share listed, click **Mount from the NAS**.
- The first time, macOS asks for the NAS login. Enter your DSM user and password, and tick **Remember this password in my keychain**.
- The row turns green and shows where it's mounted, for example `/Volumes/Footage`.

**3. Where finished videos go**
- **Share name on the NAS** should say `CampMemories Edits`. Click **Mount from the NAS**.
- To keep the videos in a folder inside that share, click **Choose folder…** after mounting and pick or create it.

**4. This Mac**
- **This Mac's name on the server:** keep the suggested name, or give it a clear one such as `beta-mac`. This is how it shows on the live page.
- It should say **ffmpeg included**.

**5. Install**
1. Leave **Open CC CampMemories.ai at login** on. The app keeps the shares mounted.
2. Click **Install and start.** The log below it shows the progress.
   - The first time it downloads Python and the worker's packages, a few GB. Allow several minutes.
3. When it says **The worker is running**, close the window.
4. Delete `token.txt` from Downloads. The app keeps its own private copy.

### 2.5 Check it

- **The menu bar** shows the app's mountains icon. Click it: it should say **Idle**, or what it's working on.
- **The live page:** open `http://<nas>:8750/live` (menu → **Open page** opens the mesh view; its **Details** button goes to the live page). Within 30 seconds the Mac should show as **Connected**.

---

## Part 3: The first test

1. **Pool one folder first.** On the server page (menu → **Open page**, then click the NAS), under **Add footage**, open the share with its arrow and tick one day's folder. It's added to the pool right away, subfolders included.
2. **Watch it index** in the menu or on the live page.
   - The first clip also downloads the speech, picture and describing models, about 8 GB.
   - Note roughly how long one long clip takes.
3. **Queue a video** under **Videos**:
   - a title, a length (for example 1 minute) and 1 to 5 variants;
   - its source folders, ticked in the tree;
   - the most drone footage it may use (20% unless you change the default);
   - optionally, a music track.

   Videos start once all indexing is done.
4. **In the morning:** `CampMemories Edits/<date> <title>/<title> A/` holds:
   - the MP4;
   - an `.fcpxml` for Final Cut or Resolve;
   - `edl.json`;
   - `report.md`, which says which moments were used and why.

   **On a phone or tablet,** open the server page's **Videos** and tap **Save MP4** beside a finished variant: no shares to mount. Away from camp it works through Tailscale too. On an iPhone over `http://` the video goes to **Files** (Downloads); open it there, tap Share, then **Save Video** to put it in Photos. Over `https://` (Tailscale's HTTPS address) the share sheet opens straight away. A link lasts about six hours; the page always shows fresh ones. This needs the edits share line in `compose.yaml` (below the data line); a NAS set up before 2026-12-20 should add it from the repository's `compose.yaml`.

---

## Using it day to day

**The menu-bar icon:**
- **Outlined mountains:** idle.
- **Filled mountains:** working. The menu shows the clip, the step and the export %.
- **Warning triangle:** something needs a look, such as a share that isn't mounted, the server out of reach, or the worker stopped. The menu says which.

**The menu:**
- **Pause the worker / Resume the worker:** pausing stops it at once. A job it had goes back to the queue within 10 minutes, for any Mac.
- **Open page** (the mesh view, which links to the server page and live page), **Show the worker's log**.
- **Settings…**: the licence key (entered once, kept on the NAS for every Mac) and phone alerts through ntfy (the NAS sends them; subscribe to the topic in the ntfy iPhone app).
- **Setup…:** change the server, shares, edits folder or name, then **Save and restart the worker**.
- **Quit:** the worker keeps running. Only the menu, and remounting the shares, stop.

**If macOS blocks the worker from a folder:** the log shows "Operation not permitted".
1. Open **System Settings → Privacy & Security → Full Disk Access** and click **+**.
2. Press **Cmd-Shift-G** and paste `~/Library/Application Support/CampMemories/worker/venv/bin/python3`, then **Open**.
3. In the app: **Setup… → Save and restart the worker**.

---

## Updating

- **Server:**
  1. Copy the new `nas-agent` files over the old ones in `docker/campmemories-server`. **Keep your `compose.yaml`**: don't copy that one over.
  2. **Container Manager → Project → campmemories → Action → Stop**, then **Action → Clean** (this removes only the container).
  3. **Image:** select **campmemories-campmemories-server** and **Delete** it. Without this step, Build can restart the container on the old image and nothing changes.
  4. **Project → campmemories → Action → Build.** It builds a new image from the files, which takes a minute or two, and starts it.

  The catalog, token and music in `docker/campmemories` are kept. To check it worked, the live page's **Server (Docker) → Up for** should show minutes, and new options should appear on the server page.
- **Mac:** quit the app from its menu, replace it in Applications with the new one, and open it. It updates the worker by itself and keeps every setting.

### Is everything on the latest version?

Open the live page (`http://<nas>:8750/live`):
- **Each Mac → Build** shows the commit its app was built from, for example `d783819, built 2026-12-10`. It's the same
  short code GitHub shows beside each commit, so every Mac should show the newest one. The app's menu shows it too
  (**Build …**, near the bottom). "+ local changes" means the app was built from a checkout with uncommitted changes.
- **Server (Docker) → Code** is a fingerprint of the server's code. **matches the Macs' build** means the NAS runs the
  server code from the same commit as the Macs; **differs from …** means the NAS (or that Mac) still needs updating.
  The server page shows the same code at the top, and warns beside any Mac whose build expects different server code.
- **Each Mac → AI models** lists the models it uses (Whisper, SigLIP) with a ✓ once downloaded. They download with
  the first clip a Mac indexes.

Macs on an app from before 2026-12-10 show only **Worker version 0.1.0**: they need the new app.

## Removing it from a Mac

1. In the menu, turn off **Open at login**, quit the app, and delete it from Applications.
2. In Terminal, remove the background worker:
   `~/Library/Application\ Support/CampMemories/worker/venv/bin/campmemories service uninstall`
3. Optionally, delete `~/Library/Application Support/CampMemories` and `~/Library/Caches/CampMemories` (the analysis cache).

## Adding more Macs

Any idle Mac on the network can take jobs too: set it up with Part 2 and the same token, with its own worker name. See [More than one Mac](more-macs.md).

## Live status from outside

See [remote-status.md](remote-status.md) for the Cloudflare tunnel, so the team can check the live page from anywhere.
