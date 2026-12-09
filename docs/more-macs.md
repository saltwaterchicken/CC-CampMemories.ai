# More than one Mac

The server on the NAS already holds the whole overnight queue, and every Mac worker pulls jobs from it. So any
idle Mac on the network can help: set it up exactly like the first one, and the jobs spread across them.

Each Mac takes **whole jobs**: one clip to index, or one variant of one video to edit. Nothing is split between
Macs, because moving pieces of a video over the network costs more than it saves.

## Adding a Mac

1. On the new Mac, follow **Part 2** of [install.md](install.md) (settings, ffmpeg, the app, setup) with the same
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

**Why indexing needs both models:** a clip is indexed once and the results are kept for good. A Mac without Whisper
(any Intel Mac: MLX needs Apple Silicon) would index clips with no speech, and they'd never get it. So by default
only Macs with Whisper and SigLIP index. `CAMPMEMORIES_INDEX_NEEDS` changes that (`"vision"`, or `""` for any
Mac); leave it alone unless you know you want it.

An older worker that doesn't report what it can do is treated as able to do everything, as before.

If work is waiting that no connected Mac can do (say, only an Intel Mac is on, with clips to index), the live page
says so, and what's missing.

## What helps, and what doesn't

- **Apple Silicon and memory count most.** Whisper and SigLIP run on the GPU and Neural Engine through unified
  memory. An M-series Mac with 16 GB or more does far more than an older Intel Mac.
- **An Intel Mac** can still make edits (horizontal, vertical, and with a Prompt) from clips another Mac indexed.
- **Each Mac downloads its own copy of the models** (about 2.4 GB) the first time it indexes. Allow for the disk
  space and a slow first clip.
- **Variants of one video go out one at a time,** whichever Mac takes them, so each can avoid the moments the
  earlier ones used. With two Macs and one video of five variants, the second Mac works on other videos (or
  indexing) meanwhile.
- **The link matters.** Every Mac reads originals from the NAS. Two Macs indexing 4K at once share the NAS's
  network ports; the live page shows each Mac's link separately.
- **Windows and Linux machines can't help yet.** The worker uses macOS-only pieces (VideoToolbox, Apple Vision,
  MLX Whisper). The likely first job for them would be making 540p proxies, which is most of indexing time; that
  would mean splitting indexing into two jobs, and isn't built.

## A Mac that's gone for good

An offline Mac stays on the pages, with a warning, so a crashed worker gets noticed. If it's gone for good, press
**Forget** under it on the server page (or `POST /api/workers/forget {"worker": "<name>"}`). If it reports again,
it comes back.
