# Mac app: night setup options

These are the options the user sets when queueing the night's run. Each one maps to a setting that the prototype already supports, so the Swift app only needs to pass it through.

| Option in the app | Default | What it does | Prototype setting |
|---|---|---|---|
| ☑ **Crop timecodes automatically if detected** | On | Finds burned-in timecode/filename strips (and letterbox bars) that stay put through a file, and crops them out of the rendered edit. The remaining picture is snapped to a standard shape, for example a 1920×1200 stringout with a 120 px strip becomes 1920×1080. The morning report lists every file that was cropped and by how much. | `crop_burnins` in `config.py`; `--no-crop-burnins` turns it off |

## How detection works (prototype)

- It samples 40 frames spread across the file's proxy.
- A row counts as part of a bar if either:
  - it is near-black in at least 70% of samples (thin text is allowed), or
  - it never changes across the file and is at least 30% black (thick text or logos).
- The band has to start at the top or bottom edge and be between 2% and 20% of the frame height. Anything else is left alone.
- The original files are never changed. The crop only happens in the render.

## Known limits

- The FCPXML export still references the full, uncropped frame. If you finish the edit in Final Cut or Resolve, crop it there. Adding the crop to the FCPXML is a follow-up.
- A locked-off night shot whose bottom rows are very dark *and* completely static could be mistaken for a bar. The 20% cap limits the damage, and the morning report makes it visible.
