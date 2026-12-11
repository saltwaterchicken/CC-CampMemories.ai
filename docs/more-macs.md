# More than one Mac

The server on the NAS already holds the whole overnight queue, and every Mac worker pulls jobs from it. So any
idle Mac on the network can help: set it up exactly like the first one, and the jobs spread across them.

Each Mac takes **whole jobs**: one clip to index, or one variant of one video to edit. Nothing is split between
Macs, because moving pieces of a video over the network costs more than it saves.

## Adding a Mac

1. On the new Mac, follow **Part 2** of [install.md](install.md) (settings, the app, setup; ffmpeg comes with the app) with the same
   server address and token.
2. Give it **its own worker name** in the setup window. The name comes from the Mac's computer name, so two Macs
   with the same name (two "Mac mini"s, say) must be renamed, or they'd take over each other's jobs.
3. Mount the same shares under the same names (`/Volumes/Footage`, and the edits share). Edits and the
   Premiere XML point at `/Volumes/<share>/...`, so the same name on every Mac keeps them linking.
4. Optional, for Wake-on-LAN: add its Ethernet MAC address to `CAMPMEMORIES_MAC_ADDRESS` in `compose.yaml`,
   separated by a comma, and rebuild the container:
   `CAMPMEMORIES_MAC_ADDRESS: "a1:b2:c3:d4:e5:f6, a1:b2:c3:d4:e5:f7"`. At the wake time every listed Mac is woken
   when work is waiting; one that finds nothing it can do goes back to sleep.

The **Macs** card on the server page and the live page then list each Mac, with its chip and memory, and what work
it takes.

## Which Mac gets which job

Each worker tells the server what it can do, every time it asks for a job:

| It has | Needed for |
| --- | --- |
| Speech to text (Whisper, MLX) | indexing |
| Picture search (SigLIP) | indexing, and edits with a Prompt |
| Apple Vision (finding people) | vertical edits, and "Export both" |
| An edits folder (`--edits-out`) | any edit |

The server hands each Mac the first waiting job it can do **in full**, so indexing still goes before edits, but a
Mac that can't index picks up an edit instead of sitting idle.

**Why indexing needs all three models:** a clip is indexed once and the results are kept for good. A Mac without
Whisper or the describer (any Intel Mac: MLX needs Apple Silicon) would index clips with no speech or no shot
descriptions, and they'd never get them. So by default only Macs with Whisper, SigLIP and Qwen3-VL (describing) index.
`CAMPMEMORIES_INDEX_NEEDS` changes that (`"speech,vision"` to index without descriptions, or `""` for any Mac); leave
it alone unless you know you want it.

An older worker that doesn't report what it can do is treated as able to do everything, as before.

If work is waiting that no connected Mac can do (say, only an Intel Mac is on, with clips to index), the live page
says so, and what's missing.

## What helps, and what doesn't

- **Apple Silicon and memory count most.** Whisper, SigLIP and the describer run on the GPU and Neural Engine
  through unified memory; the describer alone uses about 7 GB while it runs. An M-series Mac with 16 GB or more does far more than an older Intel Mac.
- **An Intel Mac** can still make edits (horizontal, vertical, and with a Prompt) from clips another Mac indexed.
- **Each Mac downloads its own copy of the models** (about 8 GB: Whisper, SigLIP and the 5.8 GB describer) the
  first time it indexes. Allow for the disk
  space and a slow first clip.
- **Variants of one video go out one at a time,** whichever Mac takes them, so each can avoid the moments the
  earlier ones used. With two Macs and one video of five variants, the second Mac works on other videos (or
  indexing) meanwhile.
- **The link matters.** Every Mac reads originals from the NAS. Two Macs indexing 4K at once share the NAS's
  network ports; the live page shows each Mac's link separately.
- **Windows and Linux machines can't help yet.** The worker uses macOS-only pieces (VideoToolbox, Apple Vision,
  MLX Whisper). The likely first job for them would be making 540p proxies, which is most of indexing time; that
  would mean splitting indexing into two jobs, and isn't built.

## A Mac that's stuck, or goes off in the night

- **A Mac that goes off, sleeps or loses the network** stops checking in. After **10 minutes** its job goes back to the
  queue and the next Mac takes it (`CAMPMEMORIES_LEASE`, in seconds).
- **A Mac that's on but stuck** (a hung network share, say) keeps checking in, so it also says how far it got: steps
  done, video encoded, clips gathered, and its own working time. If that doesn't move for **15 minutes**, the job goes to
  another Mac, and the stuck Mac drops it as soon as it hears (`CAMPMEMORIES_STALL`, in seconds; `0` turns this off).
  A slow Mac is not stuck: any progress at all resets the clock.
- A job isn't given back to a Mac it got stuck on while another connected Mac can take it. If none can, it goes back
  rather than waiting forever. After 3 stalls it's held under **Needs a look**.
- **Hand to another Mac,** beside a video that's being made on the server page, does the same at once.
- **Run on** (a video setting) keeps a video on one Mac: only that Mac makes it, and it waits for that Mac. Handing it
  on then means **Start again** on the same Mac. Leave it on **Any Mac** so a stuck Mac is replaced.

## A Mac that's gone for good

An offline Mac stays on the pages, with a warning, so a crashed worker gets noticed. If it's gone for good, press
**Forget** under it on the server page (or `POST /api/workers/forget {"worker": "<name>"}`). If it reports again,
it comes back.
