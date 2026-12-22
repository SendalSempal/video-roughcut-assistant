import json
from pathlib import Path

from ekspor_roughcut import baca_fps_video, ekspor_edl, render_roughcut   
from transcribe_srt import simpan_srt                                      

FOLDER_OUTPUT = Path("output_test")
PATH_PROBE = FOLDER_OUTPUT / "hasil_probe.json"
PATH_WHISPER = FOLDER_OUTPUT / "hasil_whisper.json"

VIDEO_AI_OUTPUT = FOLDER_OUTPUT / "klip_roughcut_ai.mp4"
EDL_AI_OUTPUT = FOLDER_OUTPUT / "roughcut_ai.edl"
SRT_AI_OUTPUT = FOLDER_OUTPUT / "subtitle_roughcut_ai.srt"

PADDING_DETIK = 0.12   # bantalan aman kiri & kanan tiap potongan bicara (detik)


def gabung_segmen_dengan_padding(segmen_whisper, total_durasi, padding=PADDING_DETIK):
    """Perluas tiap segmen bicara sebesar padding, lalu gabung yang bertumpuk."""
    if not segmen_whisper:                                                 
        return []                                                          

    urut = sorted(segmen_whisper, key=lambda x: x["mulai"])                

    diperluas = []                                                         
    for seg in urut:                                                       
        mulai = max(0.0, seg["mulai"] - padding)                           
        selesai = min(total_durasi, seg["selesai"] + padding)              
        diperluas.append({"mulai": mulai, "selesai": selesai})             

    hasil = [diperluas[0]]    

    for seg in diperluas[1:]:                                              
        terakhir = hasil[-1]                                              
        if seg["mulai"] <= terakhir["selesai"]:                            
            terakhir["selesai"] = max(terakhir["selesai"], seg["selesai"]) 
        else:                                                              
            hasil.append(seg)                                              

    for seg in hasil:                                                      
        seg["mulai"] = round(seg["mulai"], 3)                             
        seg["selesai"] = round(seg["selesai"], 3)                          
        seg["durasi"] = round(seg["selesai"] - seg["mulai"], 3)           

    return hasil                                                           


def petakan_subtitle_ke_roughcut(segmen_whisper, segmen_keep):
    """Geser timestamp subtitle dari waktu asli ke timeline video rough-cut."""
    srt_baru = []                                                        
    cursor_baru = 0.0                                                      

    for klip in segmen_keep:                                               
        k_mulai = klip["mulai"]                                            
        k_selesai = klip["selesai"]                                        

        for sub in segmen_whisper:                                        
            if sub["selesai"] <= k_mulai or sub["mulai"] >= k_selesai:     
                continue                                                   

            irisan_mulai = max(k_mulai, sub["mulai"])                     
            irisan_selesai = min(k_selesai, sub["selesai"])                

            baru_mulai = round(cursor_baru + (irisan_mulai - k_mulai), 3)  
            baru_selesai = round(cursor_baru + (irisan_selesai - k_mulai), 3)  

            if baru_selesai > baru_mulai:                               
                srt_baru.append({                                         
                    "mulai": baru_mulai,
                    "selesai": baru_selesai,
                    "teks": sub["teks"],
                })

        cursor_baru += (k_selesai - k_mulai)                              

    return srt_baru                                                        


def main():
    if not PATH_PROBE.exists() or not PATH_WHISPER.exists():
        print("Pastikan hasil_probe.json dan hasil_whisper.json sudah ada.")
        return

    probe = json.loads(PATH_PROBE.read_text(encoding="utf-8"))
    whisper = json.loads(PATH_WHISPER.read_text(encoding="utf-8"))

    nama_file = probe["metadata"]["nama_file"]
    total_durasi = probe["metadata"]["durasi_detik"]
    path_video = Path("sample_videos") / nama_file
    segmen_whisper = whisper.get("segmen_whisper_vad", [])

    segmen_keep = gabung_segmen_dengan_padding(segmen_whisper, total_durasi, PADDING_DETIK)
    srt_baru = petakan_subtitle_ke_roughcut(segmen_whisper, segmen_keep)

    simpan_srt(srt_baru, SRT_AI_OUTPUT)
    fps = baca_fps_video(path_video)
    fps_int = ekspor_edl(segmen_keep, nama_file, fps, EDL_AI_OUTPUT)

    print(f"=== POTONGAN VIDEO AI ({len(segmen_whisper)} segmen -> {len(segmen_keep)} klip KEEP) ===")
    for i, s in enumerate(segmen_keep, start=1):
        print(f"  #{i}: {s['mulai']:.2f}s -> {s['selesai']:.2f}s ({s['durasi']:.2f}s)")

    print(f"\nMerender {VIDEO_AI_OUTPUT} (timebase EDL: {fps_int} fps)...")
    waktu_render = render_roughcut(path_video, segmen_keep, VIDEO_AI_OUTPUT)

    total_keep = round(sum(x["durasi"] for x in segmen_keep), 2)
    hemat = round(total_durasi - total_keep, 2)
    persen = (hemat / total_durasi) * 100 if total_durasi else 0

    print("\n=== SELESAI (AI ROUGH-CUT + SUBTITLE SINKRON) ===")
    print(f"  Video  : {VIDEO_AI_OUTPUT} ({total_keep:.2f}s, pangkas {hemat:.2f}s / {persen:.1f}%)")
    print(f"  Render : {waktu_render:.2f}s")
    print(f"  EDL    : {EDL_AI_OUTPUT}")
    print(f"  SRT    : {SRT_AI_OUTPUT} ({len(srt_baru)} baris subtitle)")


if __name__ == "__main__":
    main()