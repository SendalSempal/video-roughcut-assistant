import csv
import json
from pathlib import Path
import re
import subprocess

VIDEO_INPUT = Path("sample_videos/klip_tes.mp4")
FOLDER_OUTPUT = Path("output_test")
AUDIO_WAV = FOLDER_OUTPUT / "audio_16k.wav"

FILTER_MODE = "bandpass_afftdn"
NOISE_DB = -20
MIN_DURASI = 0.5
MAX_GAP_DETIK = 0.15
PADDING_DETIK = 0.12
MIN_CELAH_BICARA = 0.05

FILTER_PRESETS = {
    "raw" : [],
    "bandpass" : ["highpass=f=200", "lowpass=f=3000"],
    "bandpass_afftdn": ["highpass=f=200", "lowpass=f=3000", "afftdn"],
}


def jalankan_perintah(cmd):
    return subprocess.run(
        cmd,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def baca_metadata_video(path_video):
    cmd = [
        "ffprobe", "-v", "quiet",
        "-print_format", "json",
        "-show_format", "-show_streams",
        str(path_video),
    ]
    data = json.loads(jalankan_perintah(cmd).stdout)
    fmt = data.get("format", {})
    video_stream = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    audio_stream = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), {})

    return {
        "nama_file": path_video.name,
        "durasi_detik": round(float(fmt.get("duration", 0)), 3),
        "ukuran_mb": round(int(fmt.get("size", 0)) / (1024 * 1024), 2),
        "resolusi": f"{video_stream.get('width')}x{video_stream.get('height')}",
        "video_codec": video_stream.get("codec_name"),
        "audio_codec": audio_stream.get("codec_name"),
        "audio_sample_rate": audio_stream.get("sample_rate"),
    }


def ekstrak_audio_16k(path_video, path_wav):
    path_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y",
        "-i", str(path_video),
        "-vn",
        "-acodec", "pcm_s16le",
        "-ar", "16000",
        "-ac", "1",
        str(path_wav),
    ]
    jalankan_perintah(cmd)
    return round(path_wav.stat().st_size / 1024, 1)


def cek_volume(path_wav):
    cmd = ["ffmpeg", "-i", str(path_wav), "-af", "volumedetect", "-f", "null", "-"]
    log = jalankan_perintah(cmd).stderr

    mean_match = re.search(r"mean_volume:\s*(-?[0-9.]+)\s*dB", log)
    max_match = re.search(r"max_volume:\s*(-?[0-9.]+)\s*dB", log)

    return {
        "mean_db": float(mean_match.group(1)) if mean_match else None,
        "max_db": float(max_match.group(1)) if max_match else None
    }


def deteksi_hening(path_wav, noise_db=NOISE_DB, min_durasi=MIN_DURASI, total_durasi=None, filter_mode=FILTER_MODE):
    rantai_filter = list(FILTER_PRESETS[filter_mode])
    rantai_filter.append(f"silencedetect=noise={noise_db}dB:d={min_durasi}")
    filter_arg = ",".join(rantai_filter)

    cmd = ["ffmpeg", "-i", str(path_wav), "-af", filter_arg, "-f", "null", "-"]
    log = jalankan_perintah(cmd).stderr

    hasil = []
    mulai_aktif = None

    for baris in log.splitlines():
        m_start = re.search(r"silence_start:\s*(-?[0-9.eE+-]+)", baris)
        if m_start:
            mulai_aktif = max(0.0, float(m_start.group(1)))
            continue

        m_end = re.search(r"silence_end:\s*([0-9.eE+-]+)\s*\|\s*silence_duration:\s*([0-9.eE+-]+)", baris)
        if m_end and mulai_aktif is not None:
            selesai = float(m_end.group(1))
            durasi = float(m_end.group(2))
            hasil.append({
                "mulai" : round(mulai_aktif, 3),
                "selesai" : round(selesai, 3),
                "durasi" : round(durasi, 3)
            })
            mulai_aktif = None

    if mulai_aktif is not None and total_durasi is not None and total_durasi > mulai_aktif:
        hasil.append({
            "mulai": round(mulai_aktif, 3),
            "selesai": round(total_durasi, 3),
            "durasi": round(total_durasi - mulai_aktif, 3),
        })

    return hasil


def gabung_celah_pendek(daftar_hening, max_gap=MAX_GAP_DETIK):
    if not daftar_hening:
        return[]

    urut = sorted(daftar_hening, key=lambda x: x["mulai"])
    hasil = [dict(urut[0])]

    for item in urut[1:]:
        prev = hasil[-1]
        if item["mulai"] - prev["selesai"] <= max_gap:
            prev["selesai"] = max(prev["selesai"], item["selesai"])
            prev["durasi"] = round(prev["selesai"] - prev["mulai"], 3)
        else:
            hasil.append(dict(item))

    return hasil


def buat_segmen_bicara(daftar_hening, total_durasi, padding=PADDING_DETIK, min_celah=MIN_CELAH_BICARA):
    if not daftar_hening:
        return[{"mulai": 0.0, "selesai": round(total_durasi, 3), "durasi": round(total_durasi, 3)}]

    bicara_mentah = []
    kursor = 0.0
    for h in sorted(daftar_hening, key=lambda x: x["mulai"]):
        if h["mulai"] - kursor > min_celah:
            bicara_mentah.append((kursor, h["mulai"]))
        kursor = max(kursor, h["selesai"])
    if total_durasi - kursor > min_celah:
        bicara_mentah.append((kursor, total_durasi))

    if not bicara_mentah:
        return []

    diperluas = [
        (max(0.0, m - padding), min(total_durasi, s + padding))
        for m, s in bicara_mentah
    ]

    hasil = [[diperluas[0][0], diperluas[0][1]]]
    for m, s in diperluas[1:]:
        if m <= hasil[-1][1]:
            hasil[-1][1] = max(hasil[-1][1], s)
        else:
            hasil.append([m, s])

    return [
        {"mulai": round(m, 3), "selesai": round(s, 3), "durasi": round(s - m, 3)}
        for m, s in hasil
    ]


def simpan_csv(daftar_segmen, path_csv):
    with open(path_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["segmen", "mulai", "selesai", "durasi"])
        writer.writeheader()
        for i, item in enumerate(daftar_segmen, start=1):
            writer.writerow({"segmen": i, **item})

def main():
    if not VIDEO_INPUT.exists():
        print(f"File '{VIDEO_INPUT}' tidak ditemukan.")
        return

    meta = baca_metadata_video(VIDEO_INPUT)
    ukuran_wav_kb = ekstrak_audio_16k(VIDEO_INPUT, AUDIO_WAV)
    vol = cek_volume(AUDIO_WAV)

    print("=== METADATA VIDEO (BERSIH TANPA GPS) ===")
    for k, v in meta.items():
        print(f"  {k}: {v}")
    print(f"  audio_wav_kb: {ukuran_wav_kb} KiB")
    print(f"  volume: mean={vol['mean_db']} dB | max={vol['max_db']} dB")

    print(f"\n=== PERBANDINGAN FILTER (noise={NOISE_DB}dB, min={MIN_DURASI}s, max_gap={MAX_GAP_DETIK}s) ===")
    for mode in FILTER_PRESETS:
        mentah_m = deteksi_hening(AUDIO_WAV, NOISE_DB, MIN_DURASI, meta["durasi_detik"], filter_mode=mode)
        gabung_m = gabung_celah_pendek(mentah_m, MAX_GAP_DETIK)
        total_m = sum(x["durasi"] for x in gabung_m)
        print(f"  {mode:16s}: {len(mentah_m)} -> {len(gabung_m)} jeda (setelah merge) | total hening: {total_m:.2f}s")

    hening_mentah = deteksi_hening(AUDIO_WAV, NOISE_DB, MIN_DURASI, meta["durasi_detik"], filter_mode=FILTER_MODE)
    hening_gabung = gabung_celah_pendek(hening_mentah, MAX_GAP_DETIK)
    segmen_bicara = buat_segmen_bicara(hening_gabung, meta["durasi_detik"], PADDING_DETIK)

    print(f"\n=== JEDA HENING SETELAH MERGE ({FILTER_MODE}) ===")
    for i, item in enumerate(hening_gabung, start=1):
        print(f"  #{i}: {item['mulai']:.3f}s -> {item['selesai']:.3f}s ({item['durasi']:.3f}s)")

    print(f"\n=== SEGMEN BICARA / KEEP (padding={PADDING_DETIK}s) ===")
    for i, item in enumerate(segmen_bicara, start=1):
        print(f"  #{i}: {item['mulai']:.3f}s -> {item['selesai']:.3f}s ({item['durasi']:.3f}s)")

    total_simpan = sum(x["durasi"] for x in segmen_bicara)
    hemat = meta["durasi_detik"] - total_simpan
    persen_hemat = (hemat / meta["durasi_detik"]) * 100 if meta["durasi_detik"] else 0
    print(f"  Estimasi durasi akhir: {total_simpan:.2f}s (pangkas {hemat:.2f}s / {persen_hemat:.1f}%)")

    laporan = {
        "metadata": meta,
        "volume": vol,
        "pengaturan": {
            "filter_mode": FILTER_MODE,
            "noise_db": NOISE_DB,
            "min_durasi": MIN_DURASI,
            "max_gap_detik": MAX_GAP_DETIK,
            "padding_detik": PADDING_DETIK,
        },
        "segmen_hening_mentah": hening_mentah,
        "segmen_hening_gabung": hening_gabung,
        "segmen_bicara": segmen_bicara,
    }
    with open(FOLDER_OUTPUT / "hasil_probe.json", "w", encoding="utf-8") as f:
        json.dump(laporan, f, indent=2)
    simpan_csv(segmen_bicara, FOLDER_OUTPUT / "segmen_bicara.csv")
    print(f"\nTersimpan: {FOLDER_OUTPUT / 'hasil_probe.json'} & {FOLDER_OUTPUT / 'segmen_bicara.csv'}")


if __name__ == "__main__":
    main()