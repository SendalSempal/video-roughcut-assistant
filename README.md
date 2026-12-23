# Video Rough-Cut Assistant

An offline, zero-cost Python CLI pipeline that automatically detects human speech, trims dead air, generates synced subtitles (`.srt`), strips metadata such as GPS location tags from rendered clips (`.mp4`), and exports DaVinci Resolve-ready timelines (`.fcpxml` and `.edl`). Supports both single-file runs and batch-folder processing with one-time model loading.

Built to solve a practical limitation on real handheld recordings: rule-based volume gating breaks down under heavy background rain, cutting soft words while leaving loud silent pauses behind. Combining `faster-whisper` (`small`, CPU `int8`) with built-in AI Voice Activity Detection (VAD) and word-level timestamps preserves spoken words while reliably removing silence.

## Key Features

- **100% offline & CPU-friendly:** Runs locally with `faster-whisper` (`int8` quantization) after a one-time model download—zero API fees and no cloud uploads.
- **Batch-folder processing (v1.1):** Pass a directory instead of a single file to process multiple clips sequentially while loading the Whisper model into RAM **only once**. Automatically skips previously rendered `*_roughcut_ai.mp4` files and isolates per-file errors.
- **AI VAD + word-level timestamps:** Separates human speech from steady background noise (such as heavy rain) without clipping quiet words.
- **DaVinci Resolve FCPXML 1.9 & EDL exports:** Exports `.fcpxml` with direct `file:///` media links and exact rational frame rates (`23.976`, `29.97`, `59.94`, etc.), plus CMX 3600 `.edl` (`FCM: NON-DROP FRAME`) snapped to standard editor timebases.
- **Frame-accurate rough-cut rendering:** Trims and concatenates kept clips via FFmpeg `filter_complex` while stripping container metadata (including GPS coordinates) from output `.mp4` files.
- **Fast iteration mode (`--skip-render`):** Generate `.srt`, `.edl`, `.fcpxml`, and `ringkasan.json` in seconds without waiting for FFmpeg video rendering.
- **Synced `.srt` timestamp remapping:** Recalculates every subtitle cue onto the trimmed rough-cut timeline so captions stay aligned with the edited video.

## Pipeline Architecture

```text
Input: Single Video (.mp4/.mov/.mkv/...) OR Folder (batch mode)
  ├─► Load WhisperModel ('small', CPU int8) once per run
  └─► For each video:
        ├─► Read metadata (ffprobe: r_frame_rate, avg_frame_rate, rotation, audio) + extract 16 kHz mono WAV
        ├─► Transcribe with faster-whisper + AI VAD + word_timestamps=True
        ├─► Pad (±0.12s default) & merge overlapping speech segments ──► KEEP clip list
        ├─► Remap subtitle timestamps onto rough-cut timeline        ──► subtitle_roughcut_ai.srt (+ subtitle_asli.srt)
        ├─► Export DaVinci Resolve timelines                         ──► roughcut_ai.fcpxml + roughcut_ai.edl
        └─► Render trimmed MP4 (unless --skip-render)                ──► <stem>_roughcut_ai.mp4 + ringkasan.json
```

## How It Works (Core Algorithms)

- **Padding & merging (`gabung_segmen_dengan_padding`):** Expands each Whisper speech segment left and right by `--padding` seconds (clamped to `[0, total_duration]`), then merges overlapping or adjacent intervals so speech transitions stay natural without choppy micro-cuts.
- **Timeline remapping (`petakan_subtitle_ke_roughcut`):** Tracks a running `cursor_baru` pointer on the trimmed timeline, intersects each original subtitle against its parent `KEEP` clip, shifts timestamps relative to `cursor_baru`, and advances `cursor_baru` once per `KEEP` clip (avoiding drift when a single clip contains multiple subtitle cues).
- **Nominal timebase & rotation handling (`baca_info_media`):** Prioritizes `r_frame_rate` over `avg_frame_rate` so handheld VFR recordings align with DaVinci Resolve's nominal timebase (`29.970`/`30` fps), accounts for smartphone rotation metadata (so vertical `1080x1920` footage stays vertical in FCPXML), and maps exact rational `frameDuration` values (`Fraction(1001, 30000)` for `29.97`, etc.).
- **EDL timebase snapping (`snap_fps_standar`):** Maps detected frame rates to the nearest integer CMX 3600 timebase (`24`, `25`, `30`, `50`, or `60` fps) for legacy EDL compatibility.

## Project Structure

```text
video-roughcut-assistant/
├── src/
│   ├── pipeline.py            # Main CLI orchestrator (single-file & batch mode)
│   ├── audio_probe.py         # Baseline FFmpeg rule-based silence detection
│   ├── transcribe_srt.py      # faster-whisper transcription & SRT writer
│   ├── build_ai_roughcut.py   # Segment padding, merging & SRT timestamp remapping
│   └── export_roughcut.py     # FFmpeg render, FCPXML 1.9 & CMX 3600 EDL export
├── requirements.txt
├── .gitignore
└── README.md
```

_Local directories `sample_videos/`, `output_test/`, `.venv/`, and media/timeline artifacts (`_.mp4`, `_.wav`, `_.srt`, `_.edl`, `_.fcpxml`) are excluded via `.gitignore`so raw footage containing GPS metadata and local`file:///` paths never enter version control.\*

## Prerequisites & Setup

1. **System tools:** Install **FFmpeg** (including **`ffprobe`**) and ensure both binaries are available on your system `PATH`.
2. **Python virtual environment:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```
   _(If PowerShell blocks `Activate.ps1`, call the virtual environment executables directly via `.\.venv\Scripts\pip.exe` and `.\.venv\Scripts\python.exe`.)_

## Usage

**Single file (full render + subtitles + timelines):**

```powershell
.\.venv\Scripts\python.exe src/pipeline.py sample_videos/your_video.mp4 --model small --lang id
```

**Batch folder (fast timeline/subtitle-only preview):**

```powershell
.\.venv\Scripts\python.exe src/pipeline.py sample_videos --model small --lang id --skip-render
```

### CLI Options

| Flag / Argument    |    Default    | Description                                                                                        |
| :----------------- | :-----------: | :------------------------------------------------------------------------------------------------- |
| `video`            | _(required)_  | Path to a video file **or** a folder of videos (`.mp4`, `.mov`, `.mkv`, `.avi`, `.webm`).          |
| `--model`          |    `small`    | Whisper model size (`tiny`, `base`, or `small`).                                                   |
| `--lang`           |  auto-detect  | Spoken language code (e.g., `id` or `en`). Locking language reduces transcription time.            |
| `--padding`        |    `0.12`     | Safety padding (in seconds) added to the start and end of each kept speech segment.                |
| `--out-dir`        | `output_test` | Parent output directory. Results are written to `<out-dir>/<video_stem>/`.                         |
| `--initial-prompt` |    `None`     | Experimental: short vocabulary hint passed to Whisper. See _Engineering Notes_ below before using. |
| `--skip-render`    |    `False`    | Skip FFmpeg MP4 rendering; generate `.srt`, `.edl`, `.fcpxml`, and JSON outputs only.              |

### Generated Output Files

Each run creates `<out-dir>/<video_stem>/` containing:

| File                           | Description                                                                               |
| :----------------------------- | :---------------------------------------------------------------------------------------- |
| `audio_16k.wav`                | Extracted 16 kHz mono PCM audio used as Whisper input.                                    |
| `hasil_whisper.json`           | Model metadata, detected language, timings, and raw VAD speech segments.                  |
| `subtitle_asli.srt`            | Subtitles aligned to the original uncut video timeline.                                   |
| `subtitle_roughcut_ai.srt`     | Subtitles remapped and synced to the trimmed rough-cut video.                             |
| `roughcut_ai.fcpxml`           | FCPXML 1.9 timeline with direct source URI linking and exact rational frame rates.        |
| `roughcut_ai.edl`              | CMX 3600 edit decision list referencing original source timecodes.                        |
| `<video_stem>_roughcut_ai.mp4` | Rendered rough-cut video with container metadata stripped (omitted with `--skip-render`). |
| `ringkasan.json`               | Privacy-safe run summary (durations, clip counts, resolution, FPS, and processing times). |

## Benchmarks

**Test environment:** Windows 11 · AMD Ryzen 5 4600H with Radeon Graphics · 15.4 GB RAM · CPU-only (`device="cpu"`, `compute_type="int8"`).

### 1. Noisy Rain Stress Test (`klip_tes.mp4`, Indonesian Speech)

Evaluated against two manually confirmed ground-truth events in a heavy-rain handheld recording (`28.44s` duration).

**Metric convention:** `Positive = silent pause detected and trimmed` — cutting a spoken word counts as a **False Positive (FP)**, while failing to cut a real silent pause counts as a **False Negative (FN)**.

| Method                                                |      Kept Duration      |     Transcribe Time      |      Soft Word `"hujan"` (`~5.24s–5.76s`)      |         2s Pause (`~20.01s–21.95s`)         |
| :---------------------------------------------------- | :---------------------: | :----------------------: | :--------------------------------------------: | :-----------------------------------------: |
| FFmpeg `bandpass + afftdn` (`-20dB`, `max_gap=0.15s`) |   `18.86s` (`7` seg)    |          `< 1s`          |   Cut (**FP**) — inside `4.697s–8.610s` gap    | Missed (**FN**) — inside `18.208s–27.946s`  |
| Whisper `base` + AI VAD (auto `id`)                   |   `18.00s` (`12` seg)   |   `3.29s` (`~8.6×` RT)   |  Cut (**FP**) — absent between `#2` and `#3`   |      Caught (**TP**) — `20.19s–22.19s`      |
| Whisper `small` + AI VAD (auto `id`)                  |   `20.65s` (`11` seg)   |   `8.79s` (`~3.2×` RT)   | Kept (**TN**) — wide (`2.85s`, `5.34s–8.19s`)  |      Caught (**TP**) — `20.19s–22.19s`      |
| **Whisper `small` (`--lang id` + `word_timestamps`)** | **`19.82s` (`9` KEEP)** | **`6.19s` (`~4.6×` RT)** | **Kept (TN) — exact (`0.52s`, `5.24s–5.76s`)** | **Caught (TP) — `1.94s` (`20.01s–21.95s`)** |

_Notes: First-time model runs download weights once from Hugging Face (~`298.94s` initial download); subsequent offline runs load from local cache in `~2.36s–2.88s` (warm cache)._

### 2. Clean Baseline Test (`klip_bersih.mp4`, Indonesian Speech)

A quiet-room recording over 2 minutes long (`30.00` fps constant), run end-to-end with `--model small --lang id`.

| Metric                      | Value                                                                               |
| :-------------------------- | :---------------------------------------------------------------------------------- |
| Duration                    | `131.19s` → `105.04s` (`26.15s` / `19.9%` trimmed)                                  |
| Segments → KEEP Clips       | `54` segments → `19` KEEP clips                                                     |
| FPS → EDL / FCPXML Timebase | `30.00` → `30` fps                                                                  |
| Processing Time             | Load `2.88s` · Transcribe `33.90s` (`~3.9×` RT) · Render `68.21s` (`104.99s` total) |

### 3. Batch-Folder Mode (v1.1, `sample_videos/`, `--skip-render`)

Processed both `klip_tes.mp4` and `klip_bersih.mp4` in a single CLI command with one model load:

| Metric                   | Value                                              |
| :----------------------- | :------------------------------------------------- |
| Succeeded / Failed       | `2 / 0`                                            |
| Combined Duration        | `159.63s` → `124.86s` (`34.77s` / `21.8%` trimmed) |
| Model Load Time          | `2.48s` (loaded once for the entire queue)         |
| Total Transcription Time | `39.00s` (`~4.1×` RT across both clips)            |

## DaVinci Resolve Workflow & Troubleshooting

- **Recommended: `.fcpxml` import (`File → Import → Timeline...`)**  
  FCPXML 1.9 links directly to the original source file via `<media-rep src="file:///..."/>`, preserves vertical rotation dimensions (`1080x1920`), and carries exact rational timebases (`1001/30000s` for `29.97` fps). Verified in DaVinci Resolve with automatic video + audio waveform relinking and zero offline-media warnings.
- **Alternative: `.edl` import**
  1. Import the **original raw source clip** (e.g., `klip_tes.mp4`) into the Media Pool first—never the trimmed `<stem>_roughcut_ai.mp4`, which causes _"timecode extents do not match"_ errors on trailing cuts.
  2. Match the Resolve project timeline frame rate to the source clip (e.g., `29.97 fps`) before importing `roughcut_ai.edl`.
- **VFR frame rate mismatch on smartphones:**  
  Variable frame rate (VFR) recordings can report a lower `avg_frame_rate` (`28.85` fps on `klip_tes.mp4`) than their container's nominal rate (`30.000` fps via `r_frame_rate`, `29.970` fps in Resolve across `852` frames vs. `820` stream `nb_frames`). Prioritizing `r_frame_rate` keeps exports aligned on short clips.

## Engineering Notes & Known Limitations

- **Why `--initial-prompt` is experimental for code-switching:** A/B testing `--initial-prompt` on bilingual Indonesian–English speech (`klip_bersih.mp4`) fixed target English spellings (e.g., `Motion Graphics`, `Basic-Basic Editing`), **but** caused unintended side effects: joint text-and-timestamp decoding shifted `word_timestamps` and `KEEP` cut boundaries (leading to `6–10s` cumulative drift in `subtitle_roughcut_ai.srt`), and style leakage degraded previously accurate Indonesian lines (compounded by Whisper's default `condition_on_previous_text=True`). Prefer running without `--initial-prompt` until a deterministic post-processing glossary is added.
- **Long VFR recordings:** For multi-minute VFR footage, converting to constant frame rate (CFR) before timeline export avoids minor cumulative frame drift between `29.97` and `30` fps.
- **Windows symlink warning:** Hugging Face Hub may print a `UserWarning` about symlinks when Windows Developer Mode is disabled. Offline caching still works; suppress it per session with `$env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"`.

## Privacy & Repository Hygiene

- Raw media (`sample_videos/`), outputs (`output_test/`), `.venv/`, media extensions (`*.mp4`, `*.mov`, `*.mkv`, `*.wav`, `*.srt`), and timeline exports (`*.edl`, `*.fcpxml`, which contain local `file:///` paths) are ignored in `.gitignore`.
- Rendered `_roughcut_ai.mp4` videos strip container metadata (including smartphone GPS coordinates).
- `ringkasan.json` records only non-sensitive timing, resolution, FPS, and duration metrics.

## Possible Next Improvements

- Add a deterministic `--glossary` JSON post-processor to fix recurring bilingual spelling mistakes in `.srt` without shifting Whisper timestamps or cut boundaries.
- Add optional `condition_on_previous_text=False` experimentation flag for prompt-guided runs.
- Tighten VFR frame-count clamping for clips where container `nb_frames` trails `duration * nominal_fps`.
- Add a _before–after_ visual/GIF demo from `klip_bersih.mp4` at the top of the repository.
