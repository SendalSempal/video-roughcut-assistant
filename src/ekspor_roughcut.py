import json
from pathlib import Path
import subprocess
import time

FOLDER_OUTPUT = Path("output_test")
PATH_LAPORAN = FOLDER_OUTPUT / "hasil_probe.json"
VIDEO_OUTPUT = FOLDER_OUTPUT / "klip_roughcut.mp4"
EDL_OUTPUT = FOLDER_OUTPUT / "roughcut.edl"
FPS_STANDAR = (24, 25, 30, 50, 60)


def snap_fps_standar(fps):
    if not fps or fps <= 0:                           
        return 30                                      
    return min(                                       
        FPS_STANDAR,                                   
        key=lambda kandidat: abs(kandidat - fps),
    )


def parse_fps(teks_fps):
    if not teks_fps:
        return 0.0
    if "/" in teks_fps:
        num, den = teks_fps.split("/", 1)
        num, den = float(num), float(den)
        return num / den if den else 0.0
    return float(teks_fps)


def baca_fps_video(path_video):
    cmd = [
        "ffprobe", "-v", "quiet",
        "-select_streams", "v:0",
        "-show_entries", "stream=avg_frame_rate,r_frame_rate",
        "-print_format", "json",
        str(path_video),
    ]
    res = subprocess.run(cmd, check=True, capture_output=True, text=True, encoding="utf-8")
    streams = json.loads(res.stdout).get("streams", [])
    if not streams:
        return 30.0

    for key in ("avg_frame_rate", "r_frame_rate"):
        fps = parse_fps(streams[0].get(key, ""))
        if 0 < fps < 240:
            return fps
    return 30.0


def frame_ke_timecode(total_frames, fps_int):
    ff = total_frames % fps_int
    total_detik = total_frames // fps_int
    ss = total_detik % 60
    mm = (total_detik // 60) % 60
    hh = total_detik // 3600
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def ekspor_edl(segmen_bicara, nama_file, fps, path_edl):
    fps_int = snap_fps_standar(fps)
    cursor_rec = fps_int * 3600  # mulai timeline di 01:00:00:00 (default Resolve)
    judul = Path(nama_file).stem[:32]

    baris = [
        f"TITLE: {judul}_roughcut",
        "FCM: NON-DROP FRAME",
        "",
    ]

    for i, seg in enumerate(segmen_bicara, start=1):
        src_in_f = int(round(seg["mulai"] * fps_int))
        src_out_f = int(round(seg["selesai"] * fps_int))
        dur_f = max(1, src_out_f - src_in_f)
        src_out_f = src_in_f + dur_f

        rec_in_f = cursor_rec
        rec_out_f = cursor_rec + dur_f
        cursor_rec = rec_out_f

        tc_src_in = frame_ke_timecode(src_in_f, fps_int)
        tc_src_out = frame_ke_timecode(src_out_f, fps_int)
        tc_rec_in = frame_ke_timecode(rec_in_f, fps_int)
        tc_rec_out = frame_ke_timecode(rec_out_f, fps_int)

        baris.append(f"{i:03d}  AX       AA/V  C        {tc_src_in} {tc_src_out} {tc_rec_in} {tc_rec_out}")
        baris.append(f"* FROM CLIP NAME: {nama_file}")
        baris.append("")

    path_edl.write_text("\n".join(baris), encoding="utf-8")
    return fps_int


def bangun_filter_concat(segmen_bicara):
    bagian = []
    pasangan_input = []

    for i, seg in enumerate(segmen_bicara):
        m = seg["mulai"]
        s = seg["selesai"]
        bagian.append(f"[0:v]trim=start={m:.3f}:end={s:.3f},setpts=PTS-STARTPTS[v{i}]")
        bagian.append(f"[0:a]atrim=start={m:.3f}:end={s:.3f},asetpts=PTS-STARTPTS[a{i}]")
        pasangan_input.append(f"[v{i}][a{i}]")

    bagian.append(f"{''.join(pasangan_input)}concat=n={len(segmen_bicara)}:v=1:a=1[outv][outa]")
    return ";".join(bagian)


def render_roughcut(path_video, segmen_bicara, path_output):
    filter_complex = bangun_filter_concat(segmen_bicara)
    cmd = [
        "ffmpeg", "-y",
        "-i", str(path_video),
        "-filter_complex", filter_complex,
        "-map", "[outv]",
        "-map", "[outa]",
        "-map_metadata", "-1",
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "20",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "192k",
        "-movflags", "+faststart",
        str(path_output),
    ]

    mulai = time.perf_counter()
    try:
        subprocess.run(
            cmd,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except subprocess.CalledProcessError as e:
        ekor = "\n".join(e.stderr.splitlines()[-15:])
        raise RuntimeError(f"FFmpeg gagal saat render:\n{ekor}") from e

    return round(time.perf_counter() - mulai, 2)


def main():
    if not PATH_LAPORAN.exists():
        print(f"File '{PATH_LAPORAN}' belum ada. Jalankan src/audio_probe.py dulu.")
        return

    laporan = json.loads(PATH_LAPORAN.read_text(encoding="utf-8"))
    nama_file = laporan["metadata"]["nama_file"]
    segmen_bicara = laporan.get("segmen_bicara", [])
    path_video = Path("sample_videos") / nama_file

    if not path_video.exists():
        print(f"Video sumber '{path_video}' tidak ditemukan.")
        return
    if not segmen_bicara:
        print("Daftar segmen_bicara kosong — tidak ada yang bisa dirender.")
        return

    fps = baca_fps_video(path_video)
    fps_int = ekspor_edl(segmen_bicara, nama_file, fps, EDL_OUTPUT)
    print(f"EDL tersimpan: {EDL_OUTPUT} ({len(segmen_bicara)} potongan, timebase {fps_int} fps)")

    print(f"Merender {VIDEO_OUTPUT} dari {len(segmen_bicara)} segmen bicara...")
    waktu_render = render_roughcut(path_video, segmen_bicara, VIDEO_OUTPUT)
    ukuran_mb = round(VIDEO_OUTPUT.stat().st_size / (1024 * 1024), 2)

    print("=== HASIL ROUGH-CUT ===")
    print(f"  Video output : {VIDEO_OUTPUT} ({ukuran_mb} MB)")
    print(f"  Waktu render : {waktu_render:.2f} detik")
    print(f"  Durasi asli  : {laporan['metadata']['durasi_detik']:.2f}s")
    print(f"  Estimasi cut : {sum(x['durasi'] for x in segmen_bicara):.2f}s")


if __name__ == "__main__":
    main()