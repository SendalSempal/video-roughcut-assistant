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
from ekspor_roughcut import baca_fps_video, ekspor_edl, render_roughcut
from transcribe_srt import simpan_srt, ubah_ke_daftar_segmen


def baca_argumen():

    parser = argparse.ArgumentParser(                               
        description="Pipeline offline video rough-cut, EDL, dan SRT sinkron."
    )
    parser.add_argument(                                            
        "video",
        help="Path ke file video (mis. sample_videos/klip_tes.mp4)",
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
    return parser.parse_args()                                    


def baca_durasi_video(path_video):
    cmd = [
        "ffprobe", "-v", "quiet",
        "-show_entries", "format=duration",                         
        "-of", "default=noprint_wrappers=1:nokey=1",               
        str(path_video),
    ]
    res = subprocess.run(cmd, check=True, capture_output=True, text=True, encoding="utf-8")
    return float(res.stdout.strip())                              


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


def main():
    args = baca_argumen()                                           
    path_video = Path(args.video)                                  

    if not path_video.exists():                                    
        print(f"Error: video '{path_video}' tidak ditemukan.")
        return

    folder_hasil = Path(args.out_dir) / path_video.stem            
    folder_hasil.mkdir(parents=True, exist_ok=True)                

    path_wav = folder_hasil / "audio_16k.wav"                     
    path_whisper_json = folder_hasil / "hasil_whisper.json"
    path_srt_asli = folder_hasil / "subtitle_asli.srt"
    path_srt_cut = folder_hasil / "subtitle_roughcut_ai.srt"
    path_edl = folder_hasil / "roughcut_ai.edl"
    path_video_out = folder_hasil / f"{path_video.stem}_roughcut_ai.mp4"
    path_ringkasan = folder_hasil / "ringkasan.json"

    # --- Langkah 1: Metadata & Ekstrak Audio ---
    print(f"[1/4] Ekstrak audio & baca metadata: {path_video.name}")
    total_durasi = baca_durasi_video(path_video)                   
    fps_asli = baca_fps_video(path_video)                         
    ekstrak_audio_16k(path_video, path_wav)                     

    # --- Langkah 2: Transkripsi Whisper + AI VAD ---
    print(f"[2/4] Jalankan Whisper '{args.model}' (lang={args.lang or 'auto'})...")
    t_load = time.perf_counter()                                   
    model = WhisperModel(args.model, device="cpu", compute_type="int8")
    waktu_load = round(time.perf_counter() - t_load, 2)            

    t_trans = time.perf_counter()                                 
    segments_gen, info = model.transcribe(
        str(path_wav),
        language=args.lang,                                        
        vad_filter=True,                                           
        word_timestamps=True,                                       
    )
    raw_segments = list(segments_gen)                               
    waktu_trans = round(time.perf_counter() - t_trans, 2)          

    segmen_whisper = ubah_ke_daftar_segmen(raw_segments)            
    if not segmen_whisper:                                         
        print("Tidak ada ucapan terdeteksi oleh Whisper + VAD. Proses dihentikan.")
        return

    simpan_srt(segmen_whisper, path_srt_asli)                     
    data_whisper = {
        "model": args.model,
        "bahasa": info.language,
        "keyakinan_bahasa": round(info.language_probability, 3),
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

    # --- Langkah 4: Ekspor EDL & Render MP4 Bersih ---
    fps_edl = ekspor_edl(segmen_keep, path_video.name, fps_asli, path_edl)
    print(f"[4/4] Render video bersih (metadata GPS dihapus) | EDL {fps_edl} fps...")
    waktu_render = render_roughcut(path_video, segmen_keep, path_video_out)

    durasi_akhir = round(sum(x["durasi"] for x in segmen_keep), 2)
    hemat = round(total_durasi - durasi_akhir, 2)
    persen = round((hemat / total_durasi) * 100, 1) if total_durasi else 0.0


    ringkasan = {
        "nama_file": path_video.name,
        "model": args.model,
        "bahasa": info.language,
        "fps_asli": round(fps_asli, 3),
        "fps_edl": fps_edl,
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

    print("\n=== PIPELINE SELESAI ===")
    print(f"  Folder output : {folder_hasil}")
    print(f"  Bahasa        : {info.language} (keyakinan: {info.language_probability:.2f})")
    print(f"  Durasi        : {total_durasi:.2f}s -> {durasi_akhir:.2f}s (pangkas {hemat:.2f}s / {persen:.1f}%)")
    print(f"  Segmen / Klip : {len(segmen_whisper)} segmen -> {len(segmen_keep)} klip KEEP")
    print(f"  FPS           : {fps_asli:.2f} -> EDL {fps_edl} fps")
    print(f"  Waktu proses  : load {waktu_load:.2f}s | transkripsi {waktu_trans:.2f}s | render {waktu_render:.2f}s")


if __name__ == "__main__":
    main()