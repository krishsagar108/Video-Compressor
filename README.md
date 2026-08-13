# Lecture Compressor

A desktop app for shrinking large lecture recordings (MP4, MKV, MOV, AVI…)
down to a fraction of their size while keeping slide text, handwriting,
code, and speech easy to follow. It's a GUI wrapper around **FFmpeg** —
FFmpeg does all the actual video work; this app just gives you a queue,
presets, live progress, and sane defaults.

Typical result: a 1.2 GB lecture becomes roughly 300–500 MB on the
**Balanced** preset, depending on content.

---

## 1. Install FFmpeg (required, install this first)

FFmpeg is a separate program this app calls — it is *not* installed by
`pip`. The app will detect it automatically if it's on your system PATH.

### Windows
Option A — winget (recommended, Windows 10/11):
```
winget install --id=Gyan.FFmpeg -e
```
Option B — Chocolatey:
```
choco install ffmpeg
```
Option C — manual:
1. Download a build from https://www.gyan.dev/ffmpeg/builds/ (get the
   "release essentials" or "release full" zip).
2. Extract it somewhere permanent, e.g. `C:\ffmpeg`.
3. Add `C:\ffmpeg\bin` to your `PATH` environment variable (Settings →
   System → About → Advanced system settings → Environment Variables).
4. Open a **new** terminal and confirm with `ffmpeg -version`.

### macOS
```
brew install ffmpeg
```
(No Homebrew? Install it from https://brew.sh first.)

### Linux
```
sudo apt install ffmpeg        # Debian / Ubuntu
sudo dnf install ffmpeg        # Fedora
sudo pacman -S ffmpeg          # Arch
```

If FFmpeg genuinely can't be put on PATH on your machine, that's fine —
the app has a **Settings → Locate FFmpeg…** dialog where you can point it
directly at the `ffmpeg`/`ffprobe` binaries.

---

## 2. Install Python dependencies

You need **Python 3.9+**. Check your version:
```
python3 --version        # macOS/Linux
python --version         # Windows
```

From inside the `lecture-compressor` folder:

**Windows:**
```
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

**macOS / Linux:**
```
python3 -m venv venv
source venv/bin/activate
pip3 install -r requirements.txt
```

Using a virtual environment (`venv`) is optional but recommended — it
keeps this app's dependencies separate from anything else on your system.

> If `tkinterdnd2` (drag-and-drop) fails to install on your platform,
> that's OK — delete/comment out that line in `requirements.txt` and
> reinstall. The app runs fully without it; you'll just use the
> **Add Files** / **Add Folder** buttons instead of dragging files in.

---

## 3. Run the application

With your virtual environment active:
```
python main.py       # Windows
python3 main.py       # macOS/Linux
```

That's it — the app window should open. If FFmpeg wasn't found, a dialog
will explain how to install it or let you locate it manually.

---

## 4. Using the app

1. **Add videos** — click *Add Files* (multi-select supported), *Add
   Folder* (recurses into subfolders), or drag video files straight into
   the queue area.
2. **Pick a preset** — *Balanced* is selected by default and is right for
   most lectures. Hover/read the description under the dropdown for what
   each preset trades off.
3. Optionally open **Advanced Settings** to manually control codec, CRF,
   resolution, FPS, audio bitrate, and encoder speed.
4. Choose your **output folder** (defaults to `~/Compressed Lectures`).
   Original files are never touched — outputs are saved as
   `<name>_compressed.mp4` (with `(1)`, `(2)`… appended automatically if
   that name is already taken, so nothing is ever overwritten).
5. Click **Start Compression**. Each file's progress, speed, ETA, and
   size reduction updates live in the table; an overall progress bar
   tracks the whole queue.
6. **Cancel** stops the current file and skips the rest of the queue.
   If a single file fails (corrupt file, codec issue, etc.), the app
   logs the error against that row and automatically continues with the
   next file.
7. When the queue finishes, a summary dialog shows how many succeeded/
   failed, and your total space saved.

Click any file in the queue to see its duration, resolution, FPS, codecs,
size, and bitrate in the panel below the table.

---

## 5. How the presets work

Every preset controls three things: the encoder's **CRF** (quality
level), the **audio bitrate**, and encoder **speed**. None of the
built-in presets reduce resolution — lecture text/handwriting gets hard
to read if you downscale, so resolution changes are opt-in only, under
Advanced Settings, and the app only ever offers to *downscale* (never
upscale) based on the source video's actual resolution.

| Preset | What it does | CRF (H.264 / H.265) | Audio |
|---|---|---|---|
| Very High Quality | Minimal compression, close to source | 18 / 20 | 192 kbps |
| High Quality | Light compression, little visible loss | 21 / 23 | 160 kbps |
| **Balanced (default)** | Recommended for most lectures | 23 / 26 | 128 kbps |
| Small Size | Noticeably smaller, small quality drop | 27 / 30 | 112 kbps |
| Very Small | Maximum savings, some softness on motion | 31 / 34 | 96 kbps |

**CRF** (Constant Rate Factor) is FFmpeg's standard quality dial: lower
number = higher quality + bigger file, higher number = smaller file +
more compression artifacts. It targets consistent *perceived* quality
throughout the video rather than a fixed bitrate, which is why it works
well for lectures that mix static slides with more complex screen
capture or camera footage.

**H.265/HEVC** compresses noticeably better than H.264 at the same
visual quality (usually 30–40% smaller), at the cost of slightly slower
encoding and marginally less universal playback support (very old
devices/software may not play it). H.264 is selected by default for
maximum compatibility; switch to H.265 in Advanced Settings if you want
smaller files and don't need to play them on older hardware.

---

## 6. Hardware acceleration

On startup the app checks which hardware encoders your FFmpeg build
actually supports, and offers them in the **Hardware Acceleration**
dropdown:

- **NVIDIA NVENC** (`h264_nvenc` / `hevc_nvenc`)
- **Intel Quick Sync** (`h264_qsv` / `hevc_qsv`)
- **AMD AMF** (`h264_amf` / `hevc_amf`)
- **Apple VideoToolbox** (`h264_videotoolbox` / `hevc_videotoolbox`, macOS only)

"Auto (recommended)" picks the first available hardware encoder for the
selected codec; "Software (CPU) only" always uses `libx264`/`libx265`.
If no hardware encoder is available (or detection fails), the app
automatically falls back to software encoding — you don't need to do
anything.

Hardware encoding is much faster but, at a given file size, software
(`libx264`/`libx265`) generally produces slightly better quality. For
long lecture batches, hardware acceleration is usually the better
trade-off.

---

## 7. Example FFmpeg commands used internally

For reference, here's roughly what the app runs under the hood for the
**Balanced** preset on H.264, software encoding, keeping source
resolution:

```
ffmpeg -y -hide_banner -loglevel error -i "input.mp4" \
  -c:v libx264 -crf 23 -preset medium \
  -pix_fmt yuv420p \
  -c:a aac -b:a 128k \
  -movflags +faststart \
  -progress pipe:1 -nostats \
  "output_compressed.mp4"
```

With NVIDIA hardware acceleration instead:
```
ffmpeg -y -hide_banner -loglevel error -i "input.mp4" \
  -c:v h264_nvenc -rc vbr -cq 23 -b:v 0 \
  -pix_fmt yuv420p \
  -c:a aac -b:a 128k \
  -movflags +faststart \
  -progress pipe:1 -nostats \
  "output_compressed.mp4"
```

With an optional downscale to 720p:
```
ffmpeg -y -hide_banner -loglevel error -i "input.mp4" \
  -vf "scale=-2:'min(720,ih)'" \
  -c:v libx264 -crf 23 -preset medium \
  -pix_fmt yuv420p \
  -c:a aac -b:a 128k \
  -movflags +faststart \
  -progress pipe:1 -nostats \
  "output_compressed.mp4"
```

The app never runs FFmpeg through a shell string — it always passes
arguments as a list, so file paths containing spaces or special
characters work correctly without manual quoting.

---

## 8. Packaging into a standalone app (with FFmpeg included)

You don't need Python installed on the target machine if you package
with **PyInstaller** (already listed in `requirements.txt`). You can
also bundle FFmpeg itself into the package, so the person you give it
to doesn't need to install anything at all — this section shows how.

The app already knows how to find a bundled copy automatically (see
`_find_bundled_binary` in `app/ffmpeg.py`) — you just need to put the
binaries in the right folder before you build.

### Step 1 — Get a portable copy of FFmpeg to bundle

You need `ffmpeg.exe`/`ffmpeg` and `ffprobe.exe`/`ffprobe` as standalone
files (not an installer) — a **static build**, meaning it has no
external DLL/library dependencies, so it'll run on the other person's
machine with nothing else installed.

- **Windows**: download the "release essentials" zip from
  https://www.gyan.dev/ffmpeg/builds/ and extract it. You'll find
  `ffmpeg.exe` and `ffprobe.exe` inside its `bin` folder.
- **macOS**: `brew install ffmpeg` gives you a working copy at
  `$(brew --prefix)/bin/ffmpeg` — copy that file and `ffprobe` from the
  same folder. (Homebrew builds are dynamically linked to Homebrew's
  libraries, so this only reliably works if the *other* Mac also has
  the same Homebrew libraries — for guaranteed portability on macOS,
  building/downloading a fully static binary is more reliable, but this
  is fine for sharing between your own machines or ones with Homebrew.)
- **Linux**: a static build from https://johnvansickle.com/ffmpeg/ is
  the most portable option.

### Step 2 — Put them in `ffmpeg_bin/`

Inside your `lecture-compressor` folder, create a folder named exactly
`ffmpeg_bin` and put both binaries in it:
```
lecture-compressor/
├── ffmpeg_bin/
│   ├── ffmpeg.exe      (or 'ffmpeg' with no extension on macOS/Linux)
│   └── ffprobe.exe     (or 'ffprobe')
├── main.py
├── app/
...
```

### Step 3 — Build, including that folder as data

**Windows → `.exe`:**
```
pyinstaller --noconsole --onefile --name "LectureCompressor" ^
  --collect-all customtkinter ^
  --add-data "ffmpeg_bin;ffmpeg_bin" ^
  main.py
```

**macOS → `.app`:**
```
pyinstaller --windowed --onefile --name "LectureCompressor" \
  --collect-all customtkinter \
  --add-data "ffmpeg_bin:ffmpeg_bin" \
  main.py
```

Note the separator in `--add-data` differs: `;` on Windows, `:` on
macOS/Linux. Everything else is the same as before.

The output (`dist\LectureCompressor.exe` or `dist/LectureCompressor.app`)
is now fully self-contained — copy that single file/app to another
machine and it works immediately, no FFmpeg install, no PATH setup, no
"Locate FFmpeg" dialog needed. The startup confirmation dialog will
show the bundled copy's path (inside a temp folder — that's expected
and correct for `--onefile` builds).

> **A note on FFmpeg's license**: FFmpeg is free and open source, but
> redistributing a *build* of it (which is what you're doing here)
> means complying with its license (LGPL or GPL depending on which
> build you use — the gyan.dev "essentials" builds are GPL). For
> personal use or sharing with a few people this is rarely an issue,
> but if you're distributing more broadly, use an LGPL build and check
> https://ffmpeg.org/legal.html.

### Windows → `.exe` (without bundling FFmpeg)

If you'd rather keep the exe smaller and have the recipient install
FFmpeg themselves (Section 1), skip `--add-data` and just run:
```
pyinstaller --noconsole --onefile --name "LectureCompressor" ^
  --collect-all customtkinter ^
  main.py
```

### macOS → `.app` (without bundling FFmpeg)

```
pyinstaller --windowed --onefile --name "LectureCompressor" \
  --collect-all customtkinter \
  main.py
```

> First run on macOS: since the app isn't notarized/signed, Gatekeeper
> may block it. Right-click the app → **Open** → **Open** to allow it
> once, or run `xattr -cr dist/LectureCompressor.app` to clear the
> quarantine flag.

### Notes on packaging
- If you enabled drag-and-drop (`tkinterdnd2`), add
  `--collect-all tkinterdnd2` to the command too.
- `--onefile` produces a single portable executable but has a slightly
  slower startup (it unpacks to a temp folder each launch, including
  the bundled FFmpeg). Use `--onedir` instead of `--onefile` if you
  prefer faster startup over a single file — the app finds bundled
  FFmpeg correctly in both modes.
- Antivirus software occasionally flags freshly-built PyInstaller
  executables as suspicious (a known false-positive pattern with this
  tool, not something specific to this app) — this usually clears up
  once the file has some reputation, or you can code-sign the binary.

---

## Project structure

```
lecture-compressor/
│
├── main.py                Entry point — run this
├── requirements.txt
├── README.md
│
├── app/
│   ├── __init__.py
│   ├── gui.py              CustomTkinter interface
│   ├── compressor.py       Background job queue / engine
│   ├── ffmpeg.py           FFmpeg discovery, hw-encoder detection, execution
│   ├── video_info.py       ffprobe-based video info + resolution logic
│   ├── presets.py          Compression presets
│   └── utils.py            Formatting / filesystem helpers
│
└── assets/
```

## Troubleshooting

- **"FFmpeg is not available" / startup dialog** — see Section 1. You
  can also use **Locate FFmpeg…** in that dialog to point the app at a
  manually-installed copy.
- **A specific file fails but others succeed** — the queue keeps going;
  check the error text in that row's Status column. Common causes:
  corrupted/incomplete download, an unusual codec inside an
  oddly-named container, or a permissions issue on that specific file.
- **"Not enough free disk space"** — free up space in (or change) the
  output folder; the app pre-checks this before starting each file.
- **Window feels sluggish during compression** — this shouldn't happen;
  all encoding runs on a background thread. If you do see this, please
  note your OS/Python version when reporting it.
- **Drag-and-drop doesn't work** — `tkinterdnd2` is optional; either
  install it (`pip install tkinterdnd2`) or just use *Add Files* /
  *Add Folder*.
