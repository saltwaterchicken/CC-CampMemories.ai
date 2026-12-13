# Live status from anywhere (Cloudflare Tunnel)

The Mac and the NAS run headless, day and night. The **live page** shows how things stand, and it refreshes every 5 seconds:
- **Mac:** whether it is connected, what it's working on and at which step, its last check-in, and its free disk space.
- **Mac ↔ server link:** response time, download and upload speed, footage read speed and proxy upload speed, with graphs of the last 6 hours.
- **Ingest:** how many pool clips are indexed, what's waiting, and what's indexing now.
- **Edits and renders:** what's waiting and what's being made now.
- **Server (Docker):** whether the container is running, how long it has been up, its version, the last folder scan, and free disk space.
- **Recently finished** jobs, with any failures.
- **Problems at the top:** for example, the Mac stopped reporting, jobs that failed twice, unreadable files, a share that isn't mapped, or low disk space.

The team opens one link, such as `https://memories.example.com`, from anywhere. Cloudflare Access asks for their email and sends them a one-time code. Nobody installs anything. The page can only be viewed: it can't change anything, and it never shows tokens or file contents.

## How it fits together

```
phone / laptop ──https──▶ Cloudflare Access (email code) ──▶ Cloudflare tunnel ──▶ NAS: cloudflared container
                                                                                   │
                                                                                   ▼
                                                    CampMemories.ai server, view-only port 8751 (127.0.0.1 only)
Mac worker ──LAN, every 30 s──▶ CampMemories.ai server, port 8750 (token): status, job and link measurements
```

- **Port 8750** is the full API and the admin status page. It needs the token, and it stays on your LAN (and on Tailscale, for you).
- **Port 8751** is the view-only port. It serves only the mesh view (its front page), the live page and their data, with no token. It listens on `127.0.0.1`, so only the NAS itself can reach it, and therefore only the tunnel. **Never publish port 8751 without Access in front of it.**
- **The tunnel** connects outward from the NAS to Cloudflare. No router ports are opened.

**Limit:** if the NAS, the CampMemories.ai container or the tunnel is down, the link doesn't load at all. Cloudflare then shows an error page, and that error is itself the alert. If the Mac is down, the page still loads and says when the Mac last reported.

## What you need

- A domain on Cloudflare. Its DNS must be managed by Cloudflare; the free plan is enough.
- A Cloudflare Zero Trust account. The free plan covers up to 50 people.
- The CampMemories.ai server already running on the NAS (see `nas-agent/README.md`).

## 1. Make the tunnel

1. In the Cloudflare dashboard, open **Zero Trust → Networks → Tunnels → Create a tunnel**. Choose **Cloudflared** and name it, for example `campmemories-nas`.
2. On the install screen, choose **Docker**. The command it shows ends in a long token after `--token`. Copy only that token and keep it private, because anyone with it can run your tunnel. Don't run the command itself: the compose file does that.
3. Add the route. Newer dashboards call this **Published application routes**; older ones call it **Public hostname**.
   - **Subdomain:** `memories` (or anything you like), with your domain.
   - **Service:** type `HTTP`, URL `localhost:8751`.
4. Save.

## 2. Put Access in front, before anyone uses the link

1. **Zero Trust → Access → Applications → Add an application → Self-hosted.**
2. Name it `CampMemories.ai Live` and enter the same hostname as the tunnel, for example `memories.example.com`.
3. Add a policy:
   - **Action:** Allow.
   - **Include → Emails:** each team member's email (or **Emails ending in** with your organization's domain).
4. Login methods: **One-time PIN** is on by default. That's the emailed code.
5. **Session duration:** how long a login lasts, for example 1 week, so phones don't ask every time.
6. Save. Then open the link in a private browser window: it should ask for an email before showing anything.

## 3. Turn on the tunnel container on the NAS

In `nas-agent/compose.yaml`:

1. Check that `CAMPMEMORIES_VIEW_PORT: "8751"` is set for `campmemories-server` (it is by default).
2. Remove the `#` from each line of the `cloudflared:` block at the bottom.
3. Paste the tunnel token in place of `paste-your-tunnel-token-here`.

Then apply it:
- **Synology DS420+ (Container Manager):** Project → select the CampMemories.ai project → **Action → Stop**, then **Edit** (paste the changed file) → **Build** / **Start**. Container Manager pulls `cloudflare/cloudflared` on the first start.
- **UGREEN:** Docker → Project → edit the project and redeploy it.
- **Unraid:** Docker → Compose → edit the stack → Compose Up.

After a minute or so, the tunnel shows as **Healthy** in Zero Trust → Networks → Tunnels. Then open the link.

**Keep the token out of git.** The repository is public. Change the token only in the copy of `compose.yaml` on the NAS, or set `TUNNEL_TOKEN` in Container Manager's environment screen instead.

## 4. The Mac side

The live page fills in once the Mac worker is running. It reports every 30 seconds:

```bash
uv run campmemories worker --server http://<nas-address>:8750 --token-file <token.txt> --share Footage=/Volumes/Footage --watch
```

- Every 15 minutes, it runs a 32 MB speed test each way.
- It measures footage read speed and proxy upload speed on real clips while indexing.
- When it is stopped (Ctrl-C, or its service is stopped), it tells the server, and the page shows **Offline**.
- If the Mac crashes or loses the network, the page shows it as offline after 90 seconds.
- Speed history is kept for 7 days in the catalog.

## Checking it without the tunnel

- On the LAN, `http://<nas-address>:8750/mesh` is the mesh view (what the menu bar's **Open live page** opens) and `http://<nas-address>:8750/live` the live page with every number. It asks for the token once, because port 8750 is the full API.
- The admin status page at `http://<nas-address>:8750` links to it.
- On the test NAS on this Mac, the view-only page is at `http://localhost:8751`.

## Settings

| Variable | Default | What it does |
|---|---|---|
| `CAMPMEMORIES_VIEW_PORT` | off (`8751` in `compose.yaml`) | The view-only live page for the tunnel |
| `CAMPMEMORIES_VIEW_HOST` | `127.0.0.1` | Who can reach that port. Leave it, so that only the tunnel on the NAS can reach it |
