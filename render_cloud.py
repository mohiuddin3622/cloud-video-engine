import os
import re
import sys
import glob
import json
import asyncio
import random
import urllib.parse
import textwrap
import requests
import subprocess

import soundfile as sf
import numpy as np

# 1. Auto-sanitize CLOUDINARY_URL BEFORE importing cloudinary!
raw_cloud_url = os.environ.get("CLOUDINARY_URL", "").strip()
if raw_cloud_url.startswith("CLOUDINARY_URL="):
    raw_cloud_url = raw_cloud_url.split("CLOUDINARY_URL=", 1)[1].strip()
raw_cloud_url = raw_cloud_url.replace("<", "").replace(">", "").strip('"').strip("'").strip()
if raw_cloud_url:
    os.environ["CLOUDINARY_URL"] = raw_cloud_url

import cloudinary
import cloudinary.uploader

if raw_cloud_url.startswith("cloudinary://") and "@" in raw_cloud_url:
    try:
        creds_part, cloud_name = raw_cloud_url.replace("cloudinary://", "", 1).split("@", 1)
        api_key, api_secret = creds_part.split(":", 1)
        cloudinary.config(
            cloud_name=cloud_name.strip(),
            api_key=api_key.strip(),
            api_secret=api_secret.strip(),
            secure=True
        )
    except Exception as e:
        print(f"Cloudinary URL parse warning: {e}")

# 2. Load payload sent from Google Sheets
raw_payload = os.environ.get("PAYLOAD_JSON", "{}")
try:
    payload = json.loads(raw_payload) if raw_payload else {}
except Exception:
    payload = {}

row_id = str(payload.get("row_id", "1"))
title = str(payload.get("title", "Daily Calm"))
niche = str(payload.get("niche", "rain")).lower().strip()
overlay_text = str(payload.get("overlay_text", "Peace comes from within.\nDo not seek it without."))
search_keyword = str(payload.get("search_keyword", "rain drops window dark night"))
caption = str(payload.get("caption", "Take a deep breath and relax. #relaxing #asmr #pianomusic #reels"))

PIXABAY_API_KEY = os.environ.get("PIXABAY_API_KEY", "").strip()
FREESOUND_API_KEY = os.environ.get("FREESOUND_API_KEY", "").strip()
MAKE_WEBHOOK_URL = os.environ.get("MAKE_WEBHOOK_URL", "").strip()

# Auto-reference voice gender used ONLY if no voice_ref.wav / voice_ref.mp3 is uploaded in repo root
# Options: "female" (AvaMultilingual) or "male" (AndrewMultilingual)
DEFAULT_VOICE_GENDER = str(payload.get("voice_preset", "female")).strip().lower()

VO_START_DELAY = 2.0      # Voiceover starts at 2.0 seconds (change to 0.6 for a faster hook)
EXTRA_TAIL_SECONDS = 4.0  # Extra 4.0 seconds of calm ASMR + Piano after voiceover finishes
FADE_DURATION = 1.5       # Smooth 1.5s fade-out at the very end

ASMR_QUERY_MAP = {
    "rain": "gentle rain falling window ambient asmr",
    "ocean": "calm ocean waves beach water ambient",
    "water": "gentle stream river flowing water nature",
    "forest": "forest wind birds leaves nature ambient",
    "fire": "cozy fireplace crackling wood fire asmr",
    "night": "night crickets calm wind ambient",
    "snow": "soft winter wind snow ambient"
}

PARALINGUISTIC_TAG_RE = re.compile(
    r'\[(?:sigh|gasp|chuckle|laugh|cough|clear throat|groan|sniff|shush)\]',
    flags=re.IGNORECASE
)

def ensure_assets():
    """Downloads Classic Poetic Book Serif Font (Crimson Text / Lora / Cormorant Garamond)."""
    font_path = "PoetrySerif.ttf"
    if not os.path.exists(font_path) or os.path.getsize(font_path) < 40_000:
        font_urls = [
            "https://raw.githubusercontent.com/google/fonts/main/ofl/crimsontext/CrimsonText-Regular.ttf",
            "https://raw.githubusercontent.com/google/fonts/main/ofl/lora/Lora%5Bwght%5D.ttf",
            "https://raw.githubusercontent.com/google/fonts/main/ofl/cormorantgaramond/CormorantGaramond%5Bwght%5D.ttf"
        ]
        for f_url in font_urls:
            try:
                r = requests.get(f_url, timeout=25)
                if r.status_code == 200 and len(r.content) > 40_000:
                    with open(font_path, "wb") as f:
                        f.write(r.content)
                    print(f"Downloaded poetic serif font successfully from {f_url}")
                    break
            except Exception as e:
                print(f"Font attempt skipped: {e}")

def get_quote_font_path():
    """Returns PoetrySerif.ttf or EBGaramond if available, otherwise DejaVuSerif."""
    candidates = [
        "PoetrySerif.ttf",
        "CormorantGaramond.ttf",
        "/usr/share/fonts/truetype/ebgaramond/EBGaramond12-Regular.ttf",
        "/usr/share/fonts/opentype/ebgaramond/EBGaramond12-Regular.otf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"
    ]
    for path in candidates:
        if os.path.exists(path) and os.path.getsize(path) > 20_000:
            return path
    return "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"

def strip_audio_tags(text):
    """Strips Chatterbox sound tags like [sigh] / [gasp] so they play in audio but never print on screen."""
    cleaned = PARALINGUISTIC_TAG_RE.sub("", text)
    return re.sub(r'[ \t]{2,}', ' ', cleaned).strip()

def prepare_poetic_lines(text):
    """
    Formats overlay_text into left-aligned poetic lines & stanzas.
    Returns a list of (filename, relative_y_offset) tuples and total_block_height.
    """
    cleaned = strip_audio_tags(
        text.replace("\r", "").replace("\u2028", "\n").replace("\u2029", "\n").strip()
    )
    if not cleaned:
        cleaned = "Peace comes from within.\nDo not seek it without."

    raw_lines = cleaned.split("\n")
    if len(raw_lines) == 1 and ". " in cleaned:
        stanzas = [s.strip() for s in re.split(r'(?<=[.!?])\s+', cleaned) if s.strip()]
    else:
        stanzas = [s.strip() for s in re.split(r'\n\s*\n', cleaned) if s.strip()]

    line_height = 60
    stanza_gap = 40
    current_y = 0
    line_items = []
    file_idx = 0

    for s_idx, stanza in enumerate(stanzas):
        for subline in stanza.split("\n"):
            subline = subline.strip()
            if not subline:
                continue
            wrapped = textwrap.wrap(subline, width=28)
            for w_line in wrapped:
                fname = f"quote_line_{file_idx}.txt"
                with open(fname, "w", encoding="utf-8", newline="") as f:
                    f.write(w_line.strip())
                line_items.append((fname, current_y))
                current_y += line_height
                file_idx += 1
        if s_idx < len(stanzas) - 1:
            current_y += stanza_gap

    total_height = max(line_height, current_y - line_height)
    return line_items, total_height

def get_duration(filename):
    try:
        cmd = [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", filename
        ]
        return float(subprocess.check_output(cmd).decode().strip())
    except Exception:
        return 10.0

def prepare_reference_voice_clip():
    """
    Detects your uploaded 10-14s voice_ref.wav / voice_ref.mp3 in the repo root and converts
    it to 24kHz mono WAV for Chatterbox Nano zero-shot voice cloning.
    If no reference clip is uploaded yet, auto-generates a clean 10s studio voice seed.
    """
    candidates = [
        "voice_ref.wav", "voice_ref.mp3", "voice_ref.m4a",
        "ref.wav", "ref.mp3", "audio/voice_ref.wav", "audio/voice_ref.mp3"
    ]
    found = next((c for c in candidates if os.path.exists(c) and os.path.getsize(c) > 5000), None)

    if found:
        print(f"Cloning custom reference voice clip: {found}")
        subprocess.run([
            "ffmpeg", "-y", "-i", found,
            "-t", "14", "-ar", "24000", "-ac", "1",
            "-af", "highpass=f=60,silenceremove=start_periods=1:start_threshold=-45dB",
            "voice_ref_24k.wav"
        ], check=True)
        return "voice_ref_24k.wav"

    try:
        import edge_tts
        is_male = ("male" in DEFAULT_VOICE_GENDER and "female" not in DEFAULT_VOICE_GENDER)
        seed_voice = "en-US-AndrewMultilingualNeural" if is_male else "en-US-AvaMultilingualNeural"
        seed_text = (
            "Sometimes the quietest moments in life carry the deepest meaning. "
            "Take a slow breath, let the noise fade away, and listen closely to what your heart has been trying to tell you."
        )
        print(f"No voice_ref.wav found in repo root. Creating auto-reference seed with {seed_voice}...")
        communicate = edge_tts.Communicate(seed_text, voice=seed_voice, rate="-6%", pitch="-2Hz")
        asyncio.run(communicate.save("seed_ref.mp3"))
        subprocess.run([
            "ffmpeg", "-y", "-i", "seed_ref.mp3",
            "-t", "12", "-ar", "24000", "-ac", "1",
            "voice_ref_24k.wav"
        ], check=True)
        if os.path.exists("voice_ref_24k.wav") and os.path.getsize("voice_ref_24k.wav") > 5000:
            return "voice_ref_24k.wav"
    except Exception as e:
        print(f"Auto-reference seed skipped: {e}")

    return None

def generate_chatterbox_voiceover(text):
    """
    Single-Pass Chatterbox Nano emotional voiceover:
      - Feeds the full quote in ONE continuous pass (natural human breaths, zero choppy dead-air gaps)
      - Supports inline paralinguistic tags ([sigh], [gasp], [chuckle], [shush], [sniff])
      - Falls back to Single-Pass Edge-TTS Multilingual Neural if Chatterbox fails
      - Applies warm close-mic binaural studio mastering + loudness normalization
    """
    ensure_assets()
    spoken_text = re.sub(r'\s+', ' ', text.replace("\r", " ").replace("\n", " ")).strip()
    if not spoken_text:
        spoken_text = "Peace comes from within. Do not seek it without."

    ref_clip = prepare_reference_voice_clip()
    raw_generated = False

    # 1. Primary: Chatterbox Nano (110M CPU, single continuous emotional pass)
    try:
        from chatterbox.tts_turbo import ChatterboxTurboTTS

        print("Loading ResembleAI Chatterbox Nano on CPU...")
        try:
            tts_model = ChatterboxTurboTTS.from_pretrained(device="cpu", nano=True)
        except TypeError:
            print("nano=True not found in installed version; falling back to ChatterboxTurboTTS(device='cpu')...")
            tts_model = ChatterboxTurboTTS.from_pretrained(device="cpu")

        if ref_clip and os.path.exists(ref_clip):
            wav_tensor = tts_model.generate(spoken_text, audio_prompt_path=ref_clip)
        else:
            wav_tensor = tts_model.generate(spoken_text)

        wav_np = wav_tensor.squeeze().detach().cpu().numpy().astype(np.float32)
        sr = int(getattr(tts_model, "sr", 24000))
        # Append 0.70s silence pad so studio room reverb tail decays naturally without clipping
        padded_wav = np.concatenate([wav_np, np.zeros(int(sr * 0.70), dtype=np.float32)])
        sf.write("voice_raw.wav", padded_wav, sr)

        if os.path.exists("voice_raw.wav") and os.path.getsize("voice_raw.wav") > 2000:
            print("Generated single-pass Chatterbox Nano emotional voiceover successfully!")
            raw_generated = True
    except Exception as e:
        print(f"Chatterbox Nano warning ({e}), falling back to Single-Pass Edge-TTS Multilingual...")

    # 2. Fallback: Single-Pass Edge-TTS Multilingual Neural (natural conversational inhales)
    if not raw_generated:
        try:
            import edge_tts
            is_male = ("male" in DEFAULT_VOICE_GENDER and "female" not in DEFAULT_VOICE_GENDER)
            fb_voice = "en-US-AndrewMultilingualNeural" if is_male else "en-US-AvaMultilingualNeural"
            clean_fb_text = strip_audio_tags(spoken_text)
            print(f"Generating single-pass voiceover via Edge-TTS ({fb_voice})...")
            communicate = edge_tts.Communicate(clean_fb_text, voice=fb_voice, rate="-8%", pitch="-2Hz")
            asyncio.run(communicate.save("voice_edge.mp3"))
            subprocess.run([
                "ffmpeg", "-y", "-i", "voice_edge.mp3",
                "-af", "apad=pad_dur=0.70",
                "-ar", "24000", "-ac", "1", "voice_raw.wav"
            ], check=True)
            if os.path.exists("voice_raw.wav") and os.path.getsize("voice_raw.wav") > 2000:
                raw_generated = True
        except Exception as e2:
            print(f"Fallback TTS failed: {e2}")

    # 3. Warm Close-Mic Binaural Studio Mastering Chain
    if raw_generated:
        try:
            subprocess.run([
                "ffmpeg", "-y", "-i", "voice_raw.wav",
                "-af", (
                    "aformat=sample_rates=44100:channel_layouts=stereo,"
                    "highpass=f=65,"
                    "equalizer=f=135:width_type=o:w=1.5:g=2.5,"
                    "equalizer=f=6400:width_type=o:w=1.5:g=-3.0,"
                    "lowpass=f=9000,"
                    "aecho=0.90:0.90:85|170:0.10|0.05,"
                    "adelay=0|10,"
                    "afade=t=in:st=0:d=0.10,"
                    "loudnorm=I=-15:TP=-1.5:LRA=9"
                ),
                "-ar", "44100", "-ac", "2",
                "voice.mp3"
            ], check=True)
            return True
        except Exception as e:
            print(f"Mastering fallback: {e}")
            subprocess.run([
                "ffmpeg", "-y", "-i", "voice_raw.wav",
                "-af", "volume=1.6", "-ar", "44100", "-ac", "2",
                "voice.mp3"
            ], check=True)
            return True

    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo:d=10.0",
        "voice.mp3"
    ], check=True)
    return False

def detect_niche_keyword():
    combined = f"{niche} {search_keyword}".lower()
    for key in ASMR_QUERY_MAP:
        if key in combined:
            return key
    return "rain"

def download_visual_background(target_duration):
    if PIXABAY_API_KEY:
        try:
            q = urllib.parse.quote(search_keyword)
            vertical_url = (
                f"https://pixabay.com/api/videos/?key={PIXABAY_API_KEY}"
                f"&q={q}&orientation=vertical&per_page=15&safesearch=true"
            )
            r = requests.get(vertical_url, timeout=20)
            hits = r.json().get("hits", []) if r.status_code == 200 else []

            if not hits:
                any_url = f"https://pixabay.com/api/videos/?key={PIXABAY_API_KEY}&q={q}&per_page=15&safesearch=true"
                r2 = requests.get(any_url, timeout=20)
                hits = r2.json().get("hits", []) if r2.status_code == 200 else []

            if not hits:
                fallback_url = (
                    f"https://pixabay.com/api/videos/?key={PIXABAY_API_KEY}"
                    f"&q=calm+nature+rain&orientation=vertical&per_page=15&safesearch=true"
                )
                r3 = requests.get(fallback_url, timeout=20)
                hits = r3.json().get("hits", []) if r3.status_code == 200 else []

            if hits:
                chosen = random.choice(hits)
                videos_dict = chosen.get("videos", {})
                video_url = (
                    videos_dict.get("large", {}).get("url")
                    or videos_dict.get("medium", {}).get("url")
                    or videos_dict.get("small", {}).get("url")
                )
                if video_url:
                    vid_data = requests.get(video_url, timeout=60).content
                    if len(vid_data) > 50000:
                        with open("raw_video.mp4", "wb") as f:
                            f.write(vid_data)
                        print("Downloaded HD video from Pixabay successfully.")
                        return
        except Exception as e:
            print(f"Pixabay skipped: {e}")

    try:
        prompt = urllib.parse.quote(
            f"cinematic 35mm kodak film dark moody relaxing aesthetic {search_keyword} nature photography, 8k, no text"
        )
        seed = random.randint(1, 999999)
        img_url = f"https://image.pollinations.ai/prompt/{prompt}?width=1080&height=1920&seed={seed}&nologo=true"
        r = requests.get(img_url, timeout=35)
        if r.status_code == 200 and len(r.content) > 10000:
            with open("bg_scene.jpg", "wb") as f:
                f.write(r.content)
            subprocess.run([
                "ffmpeg", "-y", "-loop", "1", "-i", "bg_scene.jpg",
                "-vf", "scale=1080:1920,fps=30",
                "-t", f"{target_duration:.2f}",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "raw_video.mp4"
            ], check=True)
            return
    except Exception as e:
        print(f"Pollinations fallback skipped: {e}")

    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", f"color=c=#0d1b2a:s=1080x1920:r=30:d={target_duration:.2f}",
        "-vf", "noise=alls=8:allf=t+u",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "raw_video.mp4"
    ], check=True)

def fetch_asmr_audio(matched_key, target_duration):
    if FREESOUND_API_KEY:
        try:
            query = urllib.parse.quote(ASMR_QUERY_MAP.get(matched_key, f"{search_keyword} ambient"))
            url = (
                f"https://freesound.org/apiv2/search/text/"
                f"?query={query}&filter=duration:[15 TO 180]&fields=id,name,previews"
                f"&page_size=8&token={FREESOUND_API_KEY}"
            )
            r = requests.get(url, timeout=15)
            if r.status_code == 200:
                results = r.json().get("results", [])
                if results:
                    chosen_sound = random.choice(results)
                    mp3_url = chosen_sound["previews"]["preview-hq-mp3"]
                    audio_bytes = requests.get(mp3_url, timeout=20).content
                    if len(audio_bytes) > 5000:
                        with open("asmr.mp3", "wb") as f:
                            f.write(audio_bytes)
                        return
        except Exception as e:
            print(f"Freesound ASMR fallback triggered: {e}")

    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", f"anoisesrc=d={target_duration:.2f}:c=pink:r=44100:a=0.10",
        "-af", "bandpass=f=900:width_type=h:w=700,tremolo=f=0.4:d=0.35,extrastereo=m=2.0",
        "asmr.mp3"
    ], check=True)

def fetch_relaxing_piano(target_duration):
    """Automatically detects your uploaded custom piano.mp3 (or any custom MP3) before falling back to Freesound."""
    for filename in ["piano.mp3", "bgm.mp3", "audio/piano.mp3", "audio/default.mp3"]:
        if os.path.exists(filename) and os.path.getsize(filename) > 10000:
            print(f"Using custom uploaded track: {filename}")
            return filename

    excluded = {
        "asmr.mp3", "voice.mp3", "voice_raw.mp3", "voice_edge.mp3",
        "voice_ref.mp3", "ref.mp3", "seed_ref.mp3",
        "cloud_piano.mp3", "synth_piano.mp3", "pause_gap.mp3"
    }
    custom_tracks = [
        f for f in (glob.glob("*.mp3") + glob.glob("music/*.mp3") + glob.glob("audio/*.mp3"))
        if os.path.basename(f) not in excluded and os.path.getsize(f) > 10000
    ]
    if custom_tracks:
        chosen_custom = random.choice(custom_tracks)
        print(f"Using custom uploaded music track: {chosen_custom}")
        return chosen_custom

    if FREESOUND_API_KEY:
        try:
            query = urllib.parse.quote("soft relaxing piano calm ambient instrumental")
            url = (
                f"https://freesound.org/apiv2/search/text/"
                f"?query={query}&filter=duration:[20 TO 240]&fields=id,name,previews"
                f"&page_size=10&token={FREESOUND_API_KEY}"
            )
            r = requests.get(url, timeout=15)
            if r.status_code == 200:
                results = r.json().get("results", [])
                if results:
                    chosen_piano = random.choice(results)
                    mp3_url = chosen_piano["previews"]["preview-hq-mp3"]
                    audio_bytes = requests.get(mp3_url, timeout=20).content
                    if len(audio_bytes) > 5000:
                        with open("cloud_piano.mp3", "wb") as f:
                            f.write(audio_bytes)
                        return "cloud_piano.mp3"
        except Exception as e:
            print(f"Freesound Piano fallback triggered: {e}")

    subprocess.run([
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", f"sine=frequency=261.63:duration={target_duration:.2f}",
        "-f", "lavfi", "-i", f"sine=frequency=329.63:duration={target_duration:.2f}",
        "-f", "lavfi", "-i", f"sine=frequency=392.00:duration={target_duration:.2f}",
        "-f", "lavfi", "-i", f"sine=frequency=493.88:duration={target_duration:.2f}",
        "-filter_complex",
        "[0:a]tremolo=f=0.25:d=0.6[a0];"
        "[1:a]tremolo=f=0.33:d=0.6[a1];"
        "[2:a]tremolo=f=0.20:d=0.6[a2];"
        "[3:a]tremolo=f=0.15:d=0.7[a3];"
        "[a0][a1][a2][a3]amix=inputs=4:duration=first,"
        "lowpass=f=650,aecho=0.8:0.88:120|240:0.4|0.3,volume=0.18",
        "synth_piano.mp3"
    ], check=True)
    return "synth_piano.mp3"

def render_ffmpeg(piano_file, vo_duration, total_duration):
    line_items, total_height = prepare_poetic_lines(overlay_text)
    quote_font = get_quote_font_path()

    fade_start = total_duration - FADE_DURATION
    text_fade_start = total_duration - FADE_DURATION
    text_fade_end = total_duration - 0.2

    raw_vid_duration = get_duration("raw_video.mp4")
    if 0.5 < raw_vid_duration < total_duration:
        pts_multiplier = (total_duration + 0.5) / raw_vid_duration
        print(f"Video is {raw_vid_duration:.2f}s (< {total_duration:.2f}s). Stretching speed (setpts={pts_multiplier:.4f}*PTS).")
    else:
        pts_multiplier = 1.0

    vo_start = VO_START_DELAY
    vo_end = vo_start + vo_duration + 0.3
    adelay_ms = int(vo_start * 1000)

    # Smooth 0.50s pre-voice ducking ramp & 1.20s post-voice instrumental swell
    duck_ramp = 0.50
    swell_ramp = 1.20
    duck_start = max(0.0, round(vo_start - duck_ramp, 2))
    swell_end = round(vo_end + swell_ramp, 2)

    piano_vol_expr = (
        f"if(lt(t,{duck_start:.2f}),0.35,"
        f"if(lt(t,{vo_start:.2f}),0.35-0.19*((t-{duck_start:.2f})/{duck_ramp:.2f}),"
        f"if(lt(t,{vo_end:.2f}),0.16,"
        f"if(lt(t,{swell_end:.2f}),0.16+0.19*((t-{vo_end:.2f})/{swell_ramp:.2f}),0.35))))"
    )
    asmr_vol_expr = (
        f"if(lt(t,{duck_start:.2f}),0.42,"
        f"if(lt(t,{vo_start:.2f}),0.42-0.22*((t-{duck_start:.2f})/{duck_ramp:.2f}),"
        f"if(lt(t,{vo_end:.2f}),0.20,"
        f"if(lt(t,{swell_end:.2f}),0.20+0.22*((t-{vo_end:.2f})/{swell_ramp:.2f}),0.42))))"
    )

    piano_duration = get_duration(piano_file)
    piano_start = random.uniform(0, piano_duration - total_duration - 1) if piano_duration > (total_duration + 4) else 0

    drawtext_chain = []
    for idx, (fname, rel_y) in enumerate(line_items):
        start_t = 0.5 + (idx * 0.35)
        fade_in_end = start_t + 0.85
        line_alpha = (
            f"if(lt(t,{start_t:.2f}),0,"
            f"if(lt(t,{fade_in_end:.2f}),(t-{start_t:.2f})/0.85,"
            f"if(lt(t,{text_fade_start:.2f}),1,"
            f"if(lt(t,{text_fade_end:.2f}),({text_fade_end:.2f}-t)/1.3,0))))"
        )
        y_offset = f"(h-{total_height})/2-70+{rel_y}"
        drawtext_chain.append(
            f"drawtext=fontfile={quote_font}:"
            f"textfile={fname}:"
            f"fontcolor=#f5f5f3:"
            f"fontsize=45:"
            f"x=76:"
            f"y={y_offset}:"
            f"shadowcolor=black@0.85:shadowx=2:shadowy=3:"
            f"enable='gte(t,{start_t:.2f})':"
            f"alpha='{line_alpha}'"
        )

    drawtext_filters_str = ",".join(drawtext_chain)

    v_filter = (
        f"[0:v]setpts={pts_multiplier:.4f}*(PTS-STARTPTS),"
        f"scale=1080:1920:force_original_aspect_ratio=increase,"
        f"crop=1080:1920,setsar=1,fps=30,"
        f"eq=brightness=-0.05:contrast=1.08:saturation=0.82,"
        f"colorbalance=rs=-0.02:bs=0.03:rh=0.03:gh=0.01:bh=-0.02,"
        f"noise=alls=4:allf=t+u,"
        f"vignette=PI/4,"
        f"drawbox=x=0:y=0:w=iw:h=ih:color=black@0.46:t=fill,"
        f"{drawtext_filters_str},"
        f"fade=t=out:st={fade_start:.2f}:d={FADE_DURATION}[v]"
    )

    # Smooth ducking + 3D Binaural Stereo Drift (0.08Hz / 12.5s cycle) on [asmr] + dynamic adelay
    a_filter = (
        f"[1:a]aformat=sample_rates=44100:channel_layouts=stereo,"
        f"lowpass=f=3000,volume='{piano_vol_expr}':eval=frame[piano];"
        f"[2:a]aformat=sample_rates=44100:channel_layouts=stereo,"
        f"apulsator=mode=sine:hz=0.08:amount=0.25,"
        f"volume='{asmr_vol_expr}':eval=frame[asmr];"
        f"[3:a]aformat=sample_rates=44100:channel_layouts=stereo,"
        f"adelay={adelay_ms}|{adelay_ms},apad=whole_dur={total_duration:.2f}[voice];"
        f"[piano][asmr][voice]amix=inputs=3:duration=first:dropout_transition=0:normalize=0,"
        f"afade=t=in:st=0:d=1.0,"
        f"afade=t=out:st={fade_start:.2f}:d={FADE_DURATION}[a]"
    )

    filter_complex = f"{v_filter};{a_filter}"

    cmd = [
        "ffmpeg", "-y",
        "-i", "raw_video.mp4",
        "-ss", f"{piano_start:.2f}", "-stream_loop", "-1", "-i", piano_file,
        "-stream_loop", "-1", "-i", "asmr.mp3",
        "-i", "voice.mp3",
        "-filter_complex", filter_complex,
        "-map", "[v]", "-map", "[a]",
        "-t", f"{total_duration:.2f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        "final_output.mp4"
    ]
    subprocess.run(cmd, check=True)

def upload_video_with_fallback():
    try:
        upload_result = cloudinary.uploader.upload(
            "final_output.mp4",
            resource_type="video",
            folder="auto_relaxing_videos"
        )
        video_url = upload_result["secure_url"]
        print(f"Uploaded to Cloudinary successfully: {video_url}")
        return video_url
    except Exception as e:
        print(f"Cloudinary upload skipped ({e}). Uploading to backup free MP4 host...")

    try:
        with open("final_output.mp4", "rb") as f:
            r = requests.post(
                "https://litterbox.catbox.moe/resources/internals/api.php",
                data={"reqtype": "fileupload", "time": "72h"},
                files={"fileToUpload": ("final_output.mp4", f, "video/mp4")},
                timeout=60
            )
            if r.status_code == 200 and r.text.strip().startswith("http"):
                return r.text.strip()
    except Exception as e2:
        print(f"Litterbox backup failed: {e2}")

    with open("final_output.mp4", "rb") as f:
        r = requests.post(
            "https://catbox.moe/user/api.php",
            data={"reqtype": "fileupload"},
            files={"fileToUpload": ("final_output.mp4", f, "video/mp4")},
            timeout=60
        )
        return r.text.strip()

def main():
    matched_key = detect_niche_keyword()

    # Step 1: Generate Single-Pass Chatterbox Nano Voiceover FIRST so we know its exact length
    generate_chatterbox_voiceover(overlay_text)
    vo_duration = get_duration("voice.mp3")

    # Step 2: Calculate Dynamic Total Video Duration = intro + full voiceover + 4.0s extra tail
    total_duration = max(12.0, round(VO_START_DELAY + vo_duration + EXTRA_TAIL_SECONDS, 2))
    print(f"Voiceover length: {vo_duration:.2f}s -> Dynamic Total Video Duration set to: {total_duration:.2f}s (includes +4.0s tail)")

    # Step 3: Download/generate visual & audio tracks matched to total_duration
    download_visual_background(total_duration)
    fetch_asmr_audio(matched_key, total_duration)
    piano_file = fetch_relaxing_piano(total_duration)

    # Step 4: Render final video with left-aligned poetic layout and upgraded audio mix
    render_ffmpeg(piano_file, vo_duration, total_duration)

    video_url = upload_video_with_fallback()

    if MAKE_WEBHOOK_URL and MAKE_WEBHOOK_URL.startswith("http"):
        resp = requests.post(MAKE_WEBHOOK_URL, json={
            "row_id": row_id,
            "title": title,
            "video_url": video_url,
            "caption": caption
        }, timeout=20)
        print(f"Sent webhook to Make.com successfully! Status: {resp.status_code}")
    else:
        print("Warning: MAKE_WEBHOOK_URL is not set or invalid; skipped Make webhook.")

if __name__ == "__main__":
    main()
