from fractions import Fraction
import json
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET
import time

FOLDER_OUTPUT = Path("output_test")
PATH_LAPORAN = FOLDER_OUTPUT / "hasil_probe.json"
VIDEO_OUTPUT = FOLDER_OUTPUT / "klip_roughcut.mp4"
EDL_OUTPUT = FOLDER_OUTPUT / "roughcut.edl"
TIMEBASE_STANDAR = (
    {"label": "23.976", "fps": 24000 / 1001, "fps_edl": 24, "frame_dur": Fraction(1001, 24000)},
    {"label": "24",     "fps": 24.0,         "fps_edl": 24, "frame_dur": Fraction(1, 24)},
    {"label": "25",     "fps": 25.0,         "fps_edl": 25, "frame_dur": Fraction(1, 25)},
    {"label": "29.97",  "fps": 30000 / 1001, "fps_edl": 30, "frame_dur": Fraction(1001, 30000)},
    {"label": "30",     "fps": 30.0,         "fps_edl": 30, "frame_dur": Fraction(1, 30)},
    {"label": "50",     "fps": 50.0,         "fps_edl": 50, "frame_dur": Fraction(1, 50)},
    {"label": "59.94",  "fps": 60000 / 1001, "fps_edl": 60, "frame_dur": Fraction(1001, 60000)},
    {"label": "60",     "fps": 60.0,         "fps_edl": 60, "frame_dur": Fraction(1, 60)},
)


def _parse_rasio_fps(teks):
    """Ubah string rasio ffprobe (mis. '30000/1001') menjadi float."""
    if not teks or "/" not in str(teks):                      # abaikan nilai kosong atau tidak berformat rasio
        return 0.0
    pembilang, penyebut = str(teks).split("/", 1)             # pisahkan angka atas dan bawah
    try:
        atas = float(pembilang)                               # ubah pembilang ke float
        bawah = float(penyebut)                               # ubah penyebut ke float
        return atas / bawah if bawah > 0 else 0.0             # cegah pembagian dengan nol
    except ValueError:                                        # pengaman jika teks bukan angka
        return 0.0


def pilih_timebase_standar(fps):
    """Pilih kandidat timebase standar (termasuk 23.976/29.97/59.94) yang paling dekat."""
    if not fps or fps <= 0:                                   # fallback jika fps tidak valid
        return TIMEBASE_STANDAR[4]                            # 30 fps
    return min(                                               # pilih jarak terdekat ke daftar standar
        TIMEBASE_STANDAR,
        key=lambda item: abs(item["fps"] - fps),
    )


def snap_fps_standar(fps):
    """Pilih FPS bulat standar untuk EDL CMX 3600 (tetap kompatibel dengan skrip lama)."""
    return pilih_timebase_standar(fps)["fps_edl"]


def baca_info_media(path_video):
    """Baca metadata video & audio (resolusi rotasi, r_frame_rate, avg_frame_rate, durasi)."""
    cmd = [
        "ffprobe", "-v", "quiet",
        "-print_format", "json",                              # keluarkan seluruh data dalam JSON rapi
        "-show_format",                                       # sertakan durasi kontainer
        "-show_streams",                                      # sertakan detail stream video & audio
        str(path_video),
    ]
    res = subprocess.run(
        cmd, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    data = json.loads(res.stdout)                             # ubah output JSON ke dictionary Python

    streams = data.get("streams", [])                         # daftar seluruh stream dalam file
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    durasi = float(data.get("format", {}).get("duration") or v_stream.get("duration") or 0.0)
    r_fps = _parse_rasio_fps(v_stream.get("r_frame_rate"))    # FPS nominal kontainer (dipakai Resolve)
    avg_fps = _parse_rasio_fps(v_stream.get("avg_frame_rate"))  # FPS rata-rata aktual (bisa turun di VFR)

    # Prioritaskan r_frame_rate bila nilainya wajar (hindari timebase ekstrem seperti 90000/1)
    if 10.0 <= r_fps <= 240.0:
        fps_nominal = r_fps
    elif 10.0 <= avg_fps <= 240.0:
        fps_nominal = avg_fps
    else:
        fps_nominal = 30.0

    fps_rata = avg_fps if 10.0 <= avg_fps <= 240.0 else fps_nominal
    timebase = pilih_timebase_standar(fps_nominal)            # cocokkan ke timebase standar (mis. 29.97)
    fps_rasio = float(timebase["frame_dur"].denominator / timebase["frame_dur"].numerator)

    lebar = int(v_stream.get("width") or 1920)                # lebar frame asli
    tinggi = int(v_stream.get("height") or 1080)              # tinggi frame asli

    # Deteksi metadata rotasi HP agar video vertikal tidak tertulis landscape di FCPXML
    rotasi = v_stream.get("tags", {}).get("rotate")
    if rotasi is None:
        for sd in v_stream.get("side_data_list", []):
            if "rotation" in sd:
                rotasi = sd["rotation"]
                break
    try:
        if rotasi is not None and abs(round(float(rotasi))) in (90, 270):
            lebar, tinggi = tinggi, lebar                     # tukar lebar & tinggi untuk video vertikal
    except ValueError:
        pass

    # Ambil total frame asli; pakai nb_frames jika selaras dengan durasi * fps
    nb_frames_raw = v_stream.get("nb_frames")
    estimasi_frame = max(1, round(durasi * fps_rasio))
    if nb_frames_raw and str(nb_frames_raw).isdigit():
        nb_frames = int(nb_frames_raw)
        selisih = abs(nb_frames - estimasi_frame) / max(1, estimasi_frame)
        total_frames = nb_frames if selisih <= 0.1 else estimasi_frame
    else:
        total_frames = estimasi_frame

    return {
        "durasi_detik": durasi,
        "fps_nominal": fps_nominal,
        "fps_rata": fps_rata,
        "timebase": timebase,
        "lebar": lebar,
        "tinggi": tinggi,
        "total_frames": total_frames,
        "ada_audio": a_stream is not None,
        "audio_channels": int(a_stream.get("channels") or 2) if a_stream else 0,
        "audio_rate": int(a_stream.get("sample_rate") or 48000) if a_stream else 0,
    }


def baca_fps_video(path_video):
    """Kembalikan FPS nominal video (pembungkus agar kompatibel dengan skrip lama)."""
    return baca_info_media(path_video)["fps_nominal"]


def _format_waktu_fcpxml(jumlah_frame, frame_dur):
    """Ubah hitungan frame menjadi string waktu rasional FCPXML (mis. '0s' atau '7007/30000s')."""
    nilai = jumlah_frame * frame_dur                          # perkalian Fraction eksak (tanpa error desimal)
    if nilai.denominator == 1:
        return f"{nilai.numerator}s"                          # format ringkas jika angka bulat
    return f"{nilai.numerator}/{nilai.denominator}s"          # format pecahan rasional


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


def ekspor_fcpxml(segmen_keep, path_video, info_media, path_fcpxml):
    """Ekspor timeline DaVinci Resolve berformat FCPXML 1.9 dengan dukungan eksak 29.97/23.976/59.94."""
    path_sumber = Path(path_video).resolve()                  # ubah ke path absolut untuk URI file:///
    timebase = info_media["timebase"]
    frame_dur = timebase["frame_dur"]                         # Fraction, mis. 1001/30000 untuk 29.97 fps
    fps_rasio = frame_dur.denominator / frame_dur.numerator   # faktor detik -> frame
    total_frames = info_media["total_frames"]

    # Map sample rate audio ke label standar FCPXML untuk elemen <sequence>
    label_rate_seq = {48000: "48k", 44100: "44.1k", 32000: "32k", 96000: "96k"}.get(
        info_media["audio_rate"]
    )
    audio_layout = "mono" if info_media["audio_channels"] == 1 else "stereo"

    fcpxml = ET.Element("fcpxml", version="1.9")              # akar dokumen FCPXML 1.9
    resources = ET.SubElement(fcpxml, "resources")            # daftar aset & format timeline

    ET.SubElement(
        resources,
        "format",
        id="r1",
        frameDuration=f"{frame_dur.numerator}/{frame_dur.denominator}s",
        width=str(info_media["lebar"]),
        height=str(info_media["tinggi"]),
    )

    atribut_asset = {
        "id": "r2",
        "name": path_sumber.stem,
        "start": "0s",
        "duration": _format_waktu_fcpxml(total_frames, frame_dur),
        "hasVideo": "1",
        "format": "r1",
    }
    if info_media["ada_audio"]:                               # tambahkan metadata audio hanya jika ada stream audio
        atribut_asset.update({
            "hasAudio": "1",
            "audioSources": "1",
            "audioChannels": str(info_media["audio_channels"]),
            "audioRate": str(info_media["audio_rate"]),       # pada <asset>, nilai ditulis dalam Hz (mis. 48000)
        })
    asset = ET.SubElement(resources, "asset", **atribut_asset)
    ET.SubElement(asset, "media-rep", kind="original-media", src=path_sumber.as_uri())

    library = ET.SubElement(fcpxml, "library")
    event = ET.SubElement(library, "event", name="RoughCut Assistant")
    project = ET.SubElement(event, "project", name=f"{path_sumber.stem}_roughcut_ai")

    atribut_seq = {
        "format": "r1",
        "duration": "0s",                                     # diperbarui setelah seluruh klip dihitung
        "tcStart": "0s",
        "tcFormat": "NDF",                                    # Non-Drop Frame agar selaras dengan timecode Resolve
    }
    if info_media["ada_audio"]:
        atribut_seq["audioLayout"] = audio_layout
        if label_rate_seq:
            atribut_seq["audioRate"] = label_rate_seq         # pada <sequence>, nilai ditulis '48k'/'44.1k'
    sequence = ET.SubElement(project, "sequence", **atribut_seq)
    spine = ET.SubElement(sequence, "spine")                  # jalur timeline utama

    cursor_frame = 0                                          # penunjuk ujung kanan timeline dalam satuan frame
    jumlah_klip = 0
    for seg in segmen_keep:
        mulai_f = max(0, round(seg["mulai"] * fps_rasio))     # bulatkan detik mulai ke batas frame terdekat
        selesai_f = min(total_frames, round(seg["selesai"] * fps_rasio))  # kunci agar tidak lewat ujung klip
        if selesai_f <= mulai_f:                              # pengaman jika potongan berdurasi 0 frame
            continue
        durasi_f = selesai_f - mulai_f

        ET.SubElement(
            spine,
            "asset-clip",
            name=path_sumber.stem,
            ref="r2",
            offset=_format_waktu_fcpxml(cursor_frame, frame_dur),  # posisi mulai di timeline rough-cut
            start=_format_waktu_fcpxml(mulai_f, frame_dur),        # titik in di video sumber asli
            duration=_format_waktu_fcpxml(durasi_f, frame_dur),    # panjang potongan dalam kelipatan frame
            format="r1",
            tcFormat="NDF",
        )
        cursor_frame += durasi_f                              # geser jarum ujung kanan 1× per klip
        jumlah_klip += 1

    sequence.set("duration", _format_waktu_fcpxml(cursor_frame, frame_dur))  # isi total durasi timeline

    ET.indent(fcpxml, space="  ")                             # rapikan indentasi XML (Python 3.9+)
    xml_body = ET.tostring(fcpxml, encoding="unicode")
    xml_lengkap = f'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n{xml_body}\n'
    Path(path_fcpxml).write_text(xml_lengkap, encoding="utf-8")

    return {
        "timebase": timebase["label"],
        "jumlah_klip": jumlah_klip,
        "total_frame": cursor_frame,
    }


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