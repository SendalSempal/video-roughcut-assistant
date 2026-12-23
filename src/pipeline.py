import argparse
import json
from pathlib import Path
import subprocess
import time

from faster_whisper import WhisperModel

from build_ai_roughcut import (
    gabung_segmen_dengan_padding,
    petakan_subtitle_ke_roughcut,
)
from export_roughcut import baca_info_media, ekspor_edl, ekspor_fcpxml, render_roughcut
from transcribe_srt import simpan_srt, ubah_ke_daftar_segmen

EKSTENSI_VIDEO = (".mp4", ".mov", ".mkv", ".avi", ".webm")


def baca_argumen():
    """Baca parameter yang diketik user di terminal (CLI)."""
    parser = argparse.ArgumentParser(
        description="Pipeline offline video rough-cut, SRT, EDL, dan FCPXML (file tunggal atau folder)."
    )
    parser.add_argument(
        "video",
        help="Path ke file video ATAU folder berisi beberapa video (mis. sample_videos/)",
    )
    parser.add_argument(
        "--model",
        default="small",
        help="Model Whisper: tiny, base, small (default: small)",
    )
    parser.add_argument(
        "--lang",
        default=None,
        help="Kode bahasa, mis. id atau en (default: deteksi otomatis)",
    )
    parser.add_argument(
        "--padding",
        type=float,
        default=0.12,
        help="Padding detik kiri/kanan tiap segmen (default: 0.12)",
    )
    parser.add_argument(
        "--out-dir",
        default="output_test",
        help="Folder induk output (default: output_test)",
    )
    parser.add_argument(
        "--initial-prompt",
        default=None,
        help="Opsional: kalimat pendek berisi istilah teknis/Inggris untuk memandu ejaan Whisper",
    )
    parser.add_argument(
        "--skip-render",
        action="store_true",
        help="Hanya buat SRT, EDL, FCPXML, dan JSON tanpa merender ulang video MP4",
    )
    return parser.parse_args()


def kumpulkan_daftar_video(target):
    """Kembalikan list file video dari path file tunggal atau isi folder."""
    path_target = Path(target)
    if path_target.is_file():
        return [path_target]
    if path_target.is_dir():
        return sorted(
            p for p in path_target.iterdir()
            if p.is_file()
            and p.suffix.lower() in EKSTENSI_VIDEO
            and not p.stem.endswith("_roughcut_ai")
        )
    return []


def ekstrak_audio_16k(path_video, path_wav):
    """Ekstrak audio mono 16 kHz PCM (format ideal untuk Whisper)."""
    cmd = [
        "ffmpeg", "-y",
        "-i", str(path_video),
        "-vn",
        "-ac", "1",
        "-ar", "16000",
        "-c:a", "pcm_s16le",
        str(path_wav),
    ]
    try:
        subprocess.run(
            cmd, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace"
        )
    except subprocess.CalledProcessError as e:
        ekor = "\n".join(e.stderr.splitlines()[-15:])
        raise RuntimeError(f"FFmpeg gagal ekstrak audio:\n{ekor}") from e


def proses_satu_video(path_video, model, args, waktu_load):
    """Jalankan seluruh pipeline untuk satu file video menggunakan model yang sudah dimuat."""
    folder_hasil = Path(args.out_dir) / path_video.stem
    folder_hasil.mkdir(parents=True, exist_ok=True)

    path_wav = folder_hasil / "audio_16k.wav"
    path_whisper_json = folder_hasil / "hasil_whisper.json"
    path_srt_asli = folder_hasil / "subtitle_asli.srt"
    path_srt_cut = folder_hasil / "subtitle_roughcut_ai.srt"
    path_edl = folder_hasil / "roughcut_ai.edl"
    path_fcpxml = folder_hasil / "roughcut_ai.fcpxml"
    path_video_out = folder_hasil / f"{path_video.stem}_roughcut_ai.mp4"
    path_ringkasan = folder_hasil / "ringkasan.json"

    # --- Langkah 1: Metadata & Ekstrak Audio ---
    print(f"[1/4] Ekstrak audio & baca metadata: {path_video.name}")
    info_media = baca_info_media(path_video)
    total_durasi = info_media["durasi_detik"]
    fps_asli = info_media["fps_nominal"]
    fps_rata = info_media["fps_rata"]
    ekstrak_audio_16k(path_video, path_wav)

    # --- Langkah 2: Transkripsi Whisper + AI VAD ---
    status_prompt = "aktif" if args.initial_prompt else "kosong"
    print(f"[2/4] Jalankan Whisper '{args.model}' (lang={args.lang or 'auto'}, prompt={status_prompt})...")
    t_trans = time.perf_counter()
    segments_gen, info = model.transcribe(
        str(path_wav),
        language=args.lang,
        vad_filter=True,
        word_timestamps=True,
        initial_prompt=args.initial_prompt,
    )
    raw_segments = list(segments_gen)
    waktu_trans = round(time.perf_counter() - t_trans, 2)

    segmen_whisper = ubah_ke_daftar_segmen(raw_segments)
    if not segmen_whisper:
        print(f"Lewati '{path_video.name}': tidak ada ucapan terdeteksi oleh Whisper + VAD.")
        return None

    simpan_srt(segmen_whisper, path_srt_asli)
    data_whisper = {
        "model": args.model,
        "bahasa": info.language,
        "keyakinan_bahasa": round(info.language_probability, 3),
        "initial_prompt": args.initial_prompt,
        "waktu_load_detik": waktu_load,
        "waktu_transkripsi_detik": waktu_trans,
        "segmen_whisper_vad": segmen_whisper,
    }
    path_whisper_json.write_text(
        json.dumps(data_whisper, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    # --- Langkah 3: Gabung Klip & Sinkronisasi Subtitle ---
    print(f"[3/4] Hitung potongan (padding={args.padding}s) & geser timestamp SRT...")
    segmen_keep = gabung_segmen_dengan_padding(segmen_whisper, total_durasi, args.padding)
    srt_baru = petakan_subtitle_ke_roughcut(segmen_whisper, segmen_keep)
    simpan_srt(srt_baru, path_srt_cut)

    # --- Langkah 4: Ekspor EDL, FCPXML & Render MP4 Bersih ---
    fps_edl = ekspor_edl(segmen_keep, path_video.name, fps_asli, path_edl)
    info_fcpxml = ekspor_fcpxml(segmen_keep, path_video, info_media, path_fcpxml)
    if args.skip_render:
        print(f"[4/4] Lewati render MP4 (--skip-render) | EDL {fps_edl} fps | FCPXML {info_fcpxml['timebase']} fps...")
        waktu_render = 0.0
    else:
        print(f"[4/4] Render video bersih (metadata GPS dihapus) | EDL {fps_edl} fps | FCPXML {info_fcpxml['timebase']} fps...")
        waktu_render = render_roughcut(path_video, segmen_keep, path_video_out)

    durasi_akhir = round(sum(x["durasi"] for x in segmen_keep), 2)
    hemat = round(total_durasi - durasi_akhir, 2)
    persen = round((hemat / total_durasi) * 100, 1) if total_durasi else 0.0

    # Ringkasan bebas metadata sensitif (aman untuk dokumentasi benchmark)
    ringkasan = {
        "nama_file": path_video.name,
        "model": args.model,
        "bahasa": info.language,
        "initial_prompt": args.initial_prompt,
        "skip_render": args.skip_render,
        "fps_asli": round(fps_asli, 3),
        "fps_rata": round(fps_rata, 3),
        "fps_edl": fps_edl,
        "timebase_fcpxml": info_fcpxml["timebase"],
        "resolusi": f"{info_media['lebar']}x{info_media['tinggi']}",
        "durasi_asli_detik": round(total_durasi, 2),
        "durasi_roughcut_detik": durasi_akhir,
        "pangkas_detik": hemat,
        "pangkas_persen": persen,
        "jumlah_segmen_whisper": len(segmen_whisper),
        "jumlah_klip_keep": len(segmen_keep),
        "waktu_load_detik": waktu_load,
        "waktu_transkripsi_detik": waktu_trans,
        "waktu_render_detik": waktu_render,
    }
    path_ringkasan.write_text(json.dumps(ringkasan, indent=2), encoding="utf-8")

    info_render = "dilewati" if args.skip_render else f"{waktu_render:.2f}s"
    print("\n=== PIPELINE SELESAI ===")
    print(f"  Folder output : {folder_hasil}")
    print(f"  Bahasa        : {info.language} (keyakinan: {info.language_probability:.2f})")
    print(f"  Durasi        : {total_durasi:.2f}s -> {durasi_akhir:.2f}s (pangkas {hemat:.2f}s / {persen:.1f}%)")
    print(f"  Segmen / Klip : {len(segmen_whisper)} segmen -> {len(segmen_keep)} klip KEEP")
    print(f"  Resolusi      : {info_media['lebar']}x{info_media['tinggi']} (total {info_media['total_frames']} frame)")
    print(f"  FPS           : nominal {fps_asli:.3f} (avg {fps_rata:.2f}) -> EDL {fps_edl} | FCPXML {info_fcpxml['timebase']} fps")
    print(f"  Waktu proses  : load {waktu_load:.2f}s | transkripsi {waktu_trans:.2f}s | render {info_render}")
    return ringkasan


def main():
    args = baca_argumen()
    daftar_video = kumpulkan_daftar_video(args.video)

    if not daftar_video:
        print(f"Error: tidak ada file video yang ditemukan di '{args.video}'.")
        return

    print(f"Ditemukan {len(daftar_video)} video. Memuat model Whisper '{args.model}' (sekali untuk seluruh antrean)...")
    t_load = time.perf_counter()
    model = WhisperModel(args.model, device="cpu", compute_type="int8")
    waktu_load = round(time.perf_counter() - t_load, 2)

    hasil_sukses = []
    hasil_gagal = []

    for idx, path_video in enumerate(daftar_video, start=1):
        if len(daftar_video) > 1:
            print(f"\n[{idx}/{len(daftar_video)}] === {path_video.name} ===")
        try:
            ringkasan = proses_satu_video(path_video, model, args, waktu_load)
            if ringkasan:
                hasil_sukses.append(ringkasan)
            else:
                hasil_gagal.append((path_video.name, "tidak ada ucapan terdeteksi"))
        except Exception as err:
            print(f"Error memproses '{path_video.name}': {err}")
            hasil_gagal.append((path_video.name, str(err)))

    if len(daftar_video) > 1:
        total_asli = sum(r["durasi_asli_detik"] for r in hasil_sukses)
        total_akhir = sum(r["durasi_roughcut_detik"] for r in hasil_sukses)
        total_hemat = round(total_asli - total_akhir, 2)
        total_trans = round(sum(r["waktu_transkripsi_detik"] for r in hasil_sukses), 2)
        print("\n=== RINGKASAN BATCH ===")
        print(f"  Berhasil / Gagal : {len(hasil_sukses)} / {len(hasil_gagal)}")
        print(f"  Total durasi     : {total_asli:.2f}s -> {total_akhir:.2f}s (pangkas {total_hemat:.2f}s)")
        print(f"  Total waktu AI   : load {waktu_load:.2f}s (1x) | transkripsi {total_trans:.2f}s")
        if hasil_gagal:
            print("  Daftar gagal/dilewati:")
            for nama, alasan in hasil_gagal:
                print(f"    - {nama}: {alasan}")


if __name__ == "__main__":
    main()