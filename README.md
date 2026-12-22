# Video Rough-Cut Assistant

An offline, zero-cost Python CLI pipeline that automatically detects human speech, trims dead air, generates synced subtitles (`.srt`), strips metadata such as GPS location tags from rendered clips (`.mp4`), and exports a DaVinci Resolve-ready edit decision list (`.edl`).

Built to solve a practical limitation on real handheld recordings: rule-based volume gating breaks down under heavy background rain, cutting soft words while leaving loud silent pauses behind. Combining `faster-whisper` (`small`, CPU `int8`) with built-in AI Voice Activity Detection (VAD) and word-level timestamps preserves spoken words while reliably removing silence.

## Key Features

- **100% offline & CPU-friendly:** Runs locally with `faster-whisper` (`int8` quantization) after a one-time model download—zero API fees and no cloud uploads.
- **AI VAD + word-level timestamps:** Separates human speech from steady background noise (such as heavy rain) without clipping quiet words.
- **Frame-accurate rough-cut rendering:** Trims and concatenates kept clips via FFmpeg `filter_complex` while stripping container metadata (including GPS coordinates) from the output `.mp4`.
- **Synced `.srt` timestamp remapping:** Recalculates every subtitle cue onto the trimmed rough-cut timeline so captions stay aligned with the edited video.
- **DaVinci Resolve EDL export:** Generates CMX 3600 `.edl` (`FCM: NON-DROP FRAME`) snapped to standard editor timebases (`24`, `25`, `30`, `50`, `60` fps).
- **Single-command CLI & clean output layout:** Runs end-to-end from one command and stores artifacts in per-video subdirectories alongside a privacy-safe `ringkasan.json` summary.

## Pipeline Architecture

```text
Input Video (.mp4)
  ├─► Read duration & FPS (ffprobe) + extract 16 kHz mono PCM WAV (FFmpeg)
  ├─► Transcribe with faster-whisper + AI VAD + word_timestamps=True
  ├─► Pad (±0.12s default) & merge overlapping speech segments ──► KEEP clip list
  ├─► Remap subtitle timestamps onto rough-cut timeline        ──► subtitle_roughcut_ai.srt (+ subtitle_asli.srt)
  ├─► Snap FPS to standard timebase & write CMX 3600 EDL       ──► roughcut_ai.edl
  └─► Render trimmed MP4 (metadata stripped)                   ──► <stem>_roughcut_ai.mp4 + ringkasan.json
```

## How It Works (Core Algorithms)

- **Padding & merging (`gabung_segmen_dengan_padding`):** Expands each Whisper speech segment left and right by `--padding` seconds (clamped to `[0, total_duration]`), then merges overlapping or adjacent intervals so speech transitions stay natural without choppy micro-cuts.
- **Timeline remapping (`petakan_subtitle_ke_roughcut`):** Tracks a running `cursor_baru` pointer on the trimmed timeline, intersects each original subtitle against its parent `KEEP` clip, shifts timestamps relative to `cursor_baru`, and advances `cursor_baru` once per `KEEP` clip (avoiding drift when a single clip contains multiple subtitle cues).
- **EDL timebase snapping (`snap_fps_standar`):** Maps detected frame rates (including non-integer handheld averages like `28.85 fps`) to the nearest standard DaVinci Resolve timebase (`24`, `25`, `30`, `50`, or `60` fps).

## Project Structure

```text
video-roughcut-assistant/
├── src/
│   ├── pipeline.py            # Main single-command CLI orchestrator
│   ├── audio_probe.py         # Baseline FFmpeg rule-based silence detection
│   ├── transcribe_srt.py      # faster-whisper transcription & SRT writer
│   ├── build_ai_roughcut.py   # Segment padding, merging & SRT timestamp remapping
│   └── export_roughcut.py     # FFmpeg render, FPS snapping & CMX 3600 EDL export
├── requirements.txt
├── .gitignore
└── README.md
```

_Local directories `sample_videos/`, `output_test/`, and `.venv/` are excluded via `.gitignore` so raw footage containing GPS metadata and generated media never enter version control._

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

```powershell
.\.venv\Scripts\python.exe src/pipeline.py sample_videos/your_video.mp4 --model small --lang id
```

### CLI Options

| Flag / Argument |    Default    | Description                                                                             |
| :-------------- | :-----------: | :-------------------------------------------------------------------------------------- |
| `video`         | _(required)_  | Path to input video file (e.g., `sample_videos/klip_tes.mp4`).                          |
| `--model`       |    `small`    | Whisper model size (`tiny`, `base`, or `small`).                                        |
| `--lang`        |  auto-detect  | Spoken language code (e.g., `id` or `en`). Locking language reduces transcription time. |
| `--padding`     |    `0.12`     | Safety padding (in seconds) added to the start and end of each kept speech segment.     |
| `--out-dir`     | `output_test` | Parent output directory. Results are written to `<out-dir>/<video_stem>/`.              |

### Generated Output Files

Each run creates `<out-dir>/<video_stem>/` containing:

| File                           | Description                                                                   |
| :----------------------------- | :---------------------------------------------------------------------------- |
| `audio_16k.wav`                | Extracted 16 kHz mono PCM audio used as Whisper input.                        |
| `hasil_whisper.json`           | Model metadata, detected language, timings, and raw VAD speech segments.      |
| `subtitle_asli.srt`            | Subtitles aligned to the original uncut video timeline.                       |
| `subtitle_roughcut_ai.srt`     | Subtitles remapped and synced to the trimmed rough-cut video.                 |
| `roughcut_ai.edl`              | CMX 3600 edit decision list referencing original source timecodes.            |
| `<video_stem>_roughcut_ai.mp4` | Rendered rough-cut video with container metadata stripped.                    |
| `ringkasan.json`               | Privacy-safe run summary (durations, clip counts, FPS, and processing times). |

## Benchmarks

**Test environment:** Windows 11 · AMD Ryzen 5 4600H with Radeon Graphics · 15.4 GB RAM · CPU-only (`device="cpu"`, `compute_type="int8"`).

### 1. Noisy Rain Stress Test (`klip_tes.mp4`, Indonesian Speech)

Evaluated against two manually confirmed ground-truth events in a heavy-rain handheld recording (`28.44s` container duration / `28.42s` extracted WAV).

**Metric convention:** `Positive = silent pause detected and trimmed` — cutting a spoken word counts as a **False Positive (FP)**, while failing to cut a real silent pause counts as a **False Negative (FN)**.

| Method                                                |      Kept Duration      |     Transcribe Time      |      Soft Word `"hujan"` (`~5.24s–5.76s`)      |         2s Pause (`~20.01s–21.95s`)         |
| :---------------------------------------------------- | :---------------------: | :----------------------: | :--------------------------------------------: | :-----------------------------------------: |
| FFmpeg `bandpass + afftdn` (`-20dB`, `max_gap=0.15s`) |   `18.86s` (`7` seg)    |          `< 1s`          |   Cut (**FP**) — inside `4.697s–8.610s` gap    | Missed (**FN**) — inside `18.208s–27.946s`  |
| Whisper `base` + AI VAD (auto `id`)                   |   `18.00s` (`12` seg)   |   `3.29s` (`~8.6×` RT)   |  Cut (**FP**) — absent between `#2` and `#3`   |      Caught (**TP**) — `20.19s–22.19s`      |
| Whisper `small` + AI VAD (auto `id`)                  |   `20.65s` (`11` seg)   |   `8.79s` (`~3.2×` RT)   | Kept (**TN**) — wide (`2.85s`, `5.34s–8.19s`)  |      Caught (**TP**) — `20.19s–22.19s`      |
| **Whisper `small` (`--lang id` + `word_timestamps`)** | **`19.82s` (`9` KEEP)** | **`6.19s` (`~4.6×` RT)** | **Kept (TN) — exact (`0.52s`, `5.24s–5.76s`)** | **Caught (TP) — `1.94s` (`20.01s–21.95s`)** |

_Notes:_

- _`RT` = speed relative to real-time playback duration._
- _For the final `small` (`--lang id` + `word_timestamps`) configuration, raw speech totaled `17.66s` across `11` segments before `0.12s` padding expanded it to `19.82s` across `9` KEEP clips (`8.62s` / `30.3%` trimmed, `13.54s` FFmpeg render in `pipeline.py`)._
- _The first-ever model run downloads weights once from Hugging Face (~`298.94s` load time recorded on initial download). Subsequent runs load locally offline (`2.68s–2.88s` warm cache, `38.46s` observed on a cold OS cache run)._
- _In noisy rain, Whisper `small` substantially outperformed `base` on casual Indonesian phrasing while still keeping ~`4.6×` RT speed when `--lang id` is locked (down from `8.79s` auto-detect to `6.19s–6.22s`)._

### 2. Clean Baseline Test (`klip_bersih.mp4`, Indonesian Speech)

A quiet-room recording over 2 minutes long (`30.00` fps constant), run end-to-end via `src/pipeline.py` with `--model small --lang id`.

| Metric                | Value                                                 |
| :-------------------- | :---------------------------------------------------- |
| Duration              | `131.19s` → `105.04s` (`26.15s` / `19.9%` trimmed)    |
| Segments → KEEP Clips | `54` segments → `19` KEEP clips                       |
| FPS → EDL Timebase    | `30.00` → `30` fps                                    |
| Model Load Time       | `2.88s` (offline local cache)                         |
| Transcription Time    | `33.90s` (`~3.9×` RT)                                 |
| Render Time (FFmpeg)  | `68.21s`                                              |
| Total End-to-End Time | `104.99s` (faster than the `131.19s` source duration) |

_Speech density was higher in the clean clip (`80.1%` kept vs. `69.7%` in the rain clip), explaining the slight shift from `~4.6×` to `~3.9×` RT transcription speed._

## DaVinci Resolve EDL Workflow & Troubleshooting

1. **Import the original source clip into the Media Pool first.**  
   `roughcut_ai.edl` references timecodes from the raw uncut video (e.g., `sample_videos/klip_tes.mp4`, `00:00:00:00`–`00:00:28:12`), **not** the rendered `<stem>_roughcut_ai.mp4`. If only the trimmed clip is in the Media Pool, trailing events fail with _"timecode extents do not match any clip in the Media Pool"_.
2. **Match your project timeline frame rate to the source clip.**  
   When prompted on import (for example, switching a project timeline to **`29.97 fps`** for handheld smartphone footage whose container nominal rate is `29.970 fps` across `852` frames), accept the change before importing the `.edl` via **File → Import → Timeline...**.
3. **Why Python may report a different FPS than Resolve on smartphone clips:**  
   Variable frame rate (VFR) recordings can have a lower average frame rate (`avg_frame_rate = 28.85 fps` on `klip_tes.mp4`) than their container's nominal rate (`29.970 fps` in Resolve). `snap_fps_standar()` snaps `28.85` to `30` fps with `FCM: NON-DROP FRAME`, which aligns cleanly on short clips.

## Privacy & Repository Hygiene

- Raw media (`sample_videos/`), generated artifacts (`output_test/`), `.venv/`, and media extensions (`*.mp4`, `*.mov`, `*.mkv`, `*.wav`, `*.srt`, `*.edl`) are ignored in `.gitignore`.
- Rendered `_roughcut_ai.mp4` videos strip container metadata (such as smartphone GPS coordinates).
- `ringkasan.json` records only non-sensitive timing and duration metrics suitable for benchmarking.

## Known Limitations

- **Mixed-language (code-switching) captions:** Locking `--lang id` can spell embedded English terms phonetically in Indonesian. Brief manual `.srt` spot-editing is recommended before publishing bilingual videos.
- **Long VFR recordings:** On multi-minute variable-frame-rate footage, converting to constant frame rate (CFR) prior to EDL export helps avoid minor cumulative frame drift between `29.97` and `30` fps.
- **Windows symlink warning:** Hugging Face Hub may print a `UserWarning` about symlinks when Windows Developer Mode is disabled. Caching still works offline; to suppress the warning for your current PowerShell session, run:
  ```powershell
  $env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"
  ```

## Possible Next Improvements

- Add an optional `--initial-prompt` CLI flag to guide Whisper spelling on bilingual/technical vocabulary.
- Support FCPXML (`.fcpxml`) export and explicit `29.97` drop/non-drop handling alongside CMX 3600 `.edl` for longer VFR timelines.
- Add batch-folder processing to run multiple clips sequentially from a single command.
