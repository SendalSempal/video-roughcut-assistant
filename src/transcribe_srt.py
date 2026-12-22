import json
from pathlib import Path
import time

from faster_whisper import WhisperModel

FOLDER_OUTPUT = Path("output_test")
AUDIO_WAV = FOLDER_OUTPUT / "audio_16k.wav"
PATH_PROBE = FOLDER_OUTPUT / "hasil_probe.json"
SRT_OUTPUT = FOLDER_OUTPUT / "subtitle_asli.srt"
JSON_OUTPUT = FOLDER_OUTPUT / "hasil_whisper.json"

MODEL_SIZE = "small"
BAHASA = "id"

def detik_ke_srt(detik):
    total_ms = max(0, int(round(detik * 1000)))
    ms = total_ms % 1000
    total_detik = total_ms // 1000

    ss = total_detik % 60
    mm = (total_detik // 60) % 60
    hh = total_detik // 3600 

    return f"{hh:02d}:{mm:02d}:{ss:02d},{ms:03d}"

def ubah_ke_daftar_segmen(raw_segments):
    hasil = []

    for seg in raw_segments:
        teks = seg.text.strip()
        if not teks:
            continue

        mulai =  round(seg.start, 3)
        selesai = round(seg.end, 3)
        durasi = round(selesai - mulai, 3)

        hasil.append({
            "mulai" : mulai,
            "selesai" : selesai,
            "durasi" : durasi,
            "teks" : teks
        })

    return hasil


def simpan_srt(segmen_list, path_srt):

    blok = []
    for i, seg in enumerate(segmen_list, start=1):
        mulai = detik_ke_srt(seg["mulai"])
        selesai = detik_ke_srt(seg["selesai"])
        blok.append(f"{i}\n{mulai} --> {selesai}\n{seg['teks']}\n")
    path_srt.write_text("\n".join(blok), encoding="utf-8")

def main():
    if not AUDIO_WAV.exists():
        print(f"File '{AUDIO_WAV}' belum ada. Jalankan src/audio_probe.py dulu.")
        return

    print(f"Memuat model Whisper '{MODEL_SIZE}' (CPU int8, unduh sekali saat run pertama)...")
    t_load = time.perf_counter()
    model = WhisperModel(MODEL_SIZE, device="cpu", compute_type="int8")
    waktu_load = round(time.perf_counter() - t_load, 2)

    print(f"Menjalankan transkripsi + AI VAD pada '{AUDIO_WAV}'...")
    t_trans = time.perf_counter()
    segments_gen, info = model.transcribe(
        str(AUDIO_WAV),
        language=BAHASA,
        vad_filter=True,
        word_timestamps=True,
    )
    raw_segments = list(segments_gen)
    waktu_trans = round(time.perf_counter() - t_trans, 2)

    print("\n=== CEK TIMESTAMP PER KATA (0s - 10s) ===")
    for seg in raw_segments:                     
        if not seg.words:                       
            continue                            
        for kata in seg.words:                    
            if kata.end <= 10.0:                  
                print(f"  [{kata.start:.2f}s -> {kata.end:.2f}s] {kata.word}")  

    hasil_segmen = ubah_ke_daftar_segmen(raw_segments)
    simpan_srt(hasil_segmen, SRT_OUTPUT)

    total_vad = round(sum(s["durasi"] for s in hasil_segmen), 2)
    laporan = {
        "model": MODEL_SIZE,
        "compute_type": "int8",
        "bahasa_terdeteksi": info.language,
        "keyakinan_bahasa": round(info.language_probability, 3),
        "durasi_audio": round(info.duration, 2),
        "waktu_load_detik": waktu_load,
        "waktu_transkripsi_detik": waktu_trans,
        "segmen_whisper_vad": hasil_segmen,
    }
    JSON_OUTPUT.write_text(json.dumps(laporan, indent=2, ensure_ascii=False), encoding="utf-8")

    print("\n=== HASIL WHISPER + VAD ===")
    print(f"  Bahasa terdeteksi : {info.language} (keyakinan: {info.language_probability:.2f})")
    print(f"  Waktu load model  : {waktu_load:.2f}s | Waktu transkripsi: {waktu_trans:.2f}s")
    print(f"  Jumlah segmen     : {len(hasil_segmen)} | Total durasi: {total_vad:.2f}s dari {info.duration:.2f}s")

    for i, s in enumerate(hasil_segmen, start=1):
        print(f"  #{i} [{s['mulai']:.2f}s -> {s['selesai']:.2f}s] {s['teks']}")

    if PATH_PROBE.exists():
        probe = json.loads(PATH_PROBE.read_text(encoding="utf-8"))
        ffmpeg_seg = probe.get("segmen_bicara", [])
        total_ffmpeg = round(sum(x["durasi"] for x in ffmpeg_seg), 2)
        print("\n=== PERBANDINGAN: FFmpeg (Rule-Based) vs. Whisper+VAD (AI) ===")
        print(f"  FFmpeg bandpass+afftdn : {len(ffmpeg_seg)} segmen | {total_ffmpeg:.2f}s tersimpan")
        print(f"  Whisper + AI VAD       : {len(hasil_segmen)} segmen | {total_vad:.2f}s tersimpan")

    print(f"\nTersimpan: {SRT_OUTPUT} & {JSON_OUTPUT}")


if __name__ == "__main__":
    main()