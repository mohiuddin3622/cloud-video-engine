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

row_id = str(payload.get("row_id", "1")).strip()
title = str(payload.get("title", "Daily Calm")).strip()
niche = str(payload.get("niche", "rain")).lower().strip()
overlay_text = str(payload.get("overlay_text", "Peace comes from within.\nDo not seek it without.")).strip()
search_keyword = str(payload.get("search_keyword", "rain drops window dark night")).strip()
caption = str(payload.get("caption", "Take a deep breath and relax. #relaxing #asmr #pianomusic #reels")).strip()

PIXABAY_API_KEY = os.environ.get("PIXABAY_API_KEY", "").strip()
FREESOUND_API_KEY = os.environ.get("FREESOUND_API_KEY", "").strip()
MAKE_WEBHOOK_URL = os.environ.get("MAKE_WEBHOOK_URL", "").strip()

# Auto-reference voice gender used ONLY if no voice_ref.wav / voice_ref.mp3 is uploaded in repo root
# AND ALLOW_VOICE_FALLBACK=1 (see below). Options: "male" (en-GB-RyanNeural) or "female" (en-US-AvaMultilingualNeural)
DEFAULT_VOICE_GENDER = str(payload.get("voice_preset", "male")).strip().lower()


def _env_float(name, default):
    try:
        return float(os.environ.get(name, "").strip() or default)
    except Exception:
        return default


def _env_int(name, default):
    try:
        return int(os.environ.get(name, "").strip() or default)
    except Exception:
        return default


# ---------------------------------------------------------------------------
# Voice-match controls (all optional; set as GitHub Actions env vars)
# ---------------------------------------------------------------------------
# STRICT_VOICE_MATCH=1 (default): if the cloned voice can't be generated, the run FAILS instead of
#   silently posting a video with a different (Edge-TTS) voice. Set ALLOW_VOICE_FALLBACK=1 to restore
#   the old behaviour (Edge-TTS fallback).
ALLOW_VOICE_FALLBACK = os.environ.get("ALLOW_VOICE_FALLBACK", "0").strip() == "1"
# How many takes to generate per stanza. The take whose speaker embedding is closest to voice_ref wins.
VOICE_CANDIDATES = max(1, _env_int("VOICE_CANDIDATES", 3))
# Lower = steadier timbre, higher = more expressive. 0.70 keeps the clone stable.
VOICE_TEMPERATURE = _env_float("VOICE_TEMPERATURE", 0.70)
VOICE_SEED = _env_int("VOICE_SEED", 1234)
# Auto-EQ that nudges the generated voice's average spectrum toward voice_ref (0 = off, 1 = full).
SPECTRAL_MATCH_STRENGTH = _env_float("SPECTRAL_MATCH_STRENGTH", 0.8)
SPECTRAL_MATCH_MAX_DB = 4.5
# Print speaker-similarity / pitch report in the Actions log.
VOICE_REPORT = os.environ.get("VOICE_REPORT", "1").strip() != "0"

# Pace & pauses (pitch is NOT changed by the slow-down)
# VOICE_SPEED: 1.0 = normal, 0.88 = 12% slower, 0.80 = 20% slower (below ~0.75 starts to sound processed).
VOICE_SPEED = min(1.0, max(0.6, _env_float("VOICE_SPEED", 0.88)))
SENTENCE_PAUSE_SEC = _env_float("SENTENCE_PAUSE_SEC", 0.60)   # pause between sentences inside one stanza
STANZA_PAUSE_SEC = _env_float("STANZA_PAUSE_SEC", 1.30)       # pause between stanzas (was 0.78)
FINAL_STANZA_PAUSE_SEC = _env_float("FINAL_PAUSE_SEC", 1.70)  # pause before the last stanza (was 1.05)

# Studio Timing & Balanced Mix Controls
VO_START_DELAY = 0.30         # Instant emotional entry (300ms)
EXTRA_TAIL_SECONDS = 2.8      # Clean ambient chord tail after voiceover finishes
AUDIO_FADE_DURATION = 1.50    # Smooth 1.50s audio fade-out so piano & rain end softly
VIDEO_FADE_DURATION = 0.35    # 0.35s micro-dissolve for seamless infinite-looping (+1.15s reading time)
ASMR_VOLUME = 0.05            # Ultra-subtle ASMR bed (set to 0.00 for pure felt-piano)

# Strict filter to reject CGI, 3D renders, cartoons, AI, and abstract loops on Pixabay
BANNED_VISUAL_TAGS = {
    "animation", "animated", "cartoon", "anime", "3d", "cgi", "render",
    "illustration", "drawing", "sketch", "painting", "art", "abstract",
    "fractal", "vj", "neon", "cyberpunk", "sci-fi", "fantasy", "ai",
    "generated", "digital", "graphic", "motion graphics", "particles",
    "matrix", "tunnel", "kaleidoscope", "geometry", "game", "virtual"
}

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

REFERENCE_CANDIDATES = [
    "voice_ref.wav", "voice_ref.mp3",
    "voice_ref_clean.wav", "voice_ref_clean.mp3",
    "voice_ref.m4a", "ref.wav", "ref.mp3",
    "audio/voice_ref.wav", "audio/voice_ref.mp3"
]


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


def get_font_for_text(line_text):
    """Selects unmodified native serif fonts per line (supports Latin, CJK, and Devanagari cleanly)."""
    if re.search(r'[\u3040-\u30ff\u4e00-\u9fff]', line_text):
        for p in [
            "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc"
        ]:
            if os.path.exists(p):
                return p

    if re.search(r'[\u0900-\u097f]', line_text):
        for p in [
            "/usr/share/fonts/truetype/noto/NotoSerifDevanagari-Regular.ttf",
            "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf"
        ]:
            if os.path.exists(p):
                return p

    candidates = [
        "PoetrySerif.ttf",
        "CormorantGaramond.ttf",
        "/usr/share/fonts/truetype/ebgaramond/EBGaramond12-Regular.ttf",
        "/usr/share/fonts/opentype/ebgaramond/EBGaramond12-Regular.otf",
        "/usr/share/fonts/truetype/noto/NotoSerif-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"
    ]
    for path in candidates:
        if os.path.exists(path) and os.path.getsize(path) > 20_000:
            return path
    return "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"


def wrap_stanza_lines(raw_line, width=28):
    """
    Wraps lines cleanly and isolates Devanagari words onto their own line if mixed with English
    so unmodified NotoSerifDevanagari can shape matras accurately.
    """
    has_dev = bool(re.search(r'[\u0900-\u097f]', raw_line))
    has_lat = bool(re.search(r'[A-Za-z]', raw_line))
    if has_dev and has_lat:
        parts = re.split(r'([\u0900-\u097f]+(?:[\s\u0900-\u097f]*[\u0900-\u097f])?[.,!?]*)', raw_line)
        out_lines = []
        for p in parts:
            p = p.strip()
            if not p:
                continue
            if re.search(r'[\u0900-\u097f]', p):
                out_lines.append(p)
            else:
                out_lines.extend(textwrap.wrap(p, width=width))
        return out_lines
    return textwrap.wrap(raw_line, width=width)


def strip_audio_tags(text):
    """Strips Chatterbox sound tags like [sigh] / [gasp] so they play in audio but never print on screen."""
    cleaned = PARALINGUISTIC_TAG_RE.sub("", text)
    return re.sub(r'[ \t]{2,}', ' ', cleaned).strip()


def split_stanzas(body_text):
    """Splits overlay_text consistently so audio sentences and visual stanzas stay 1-to-1 synced."""
    cleaned = (body_text or "").replace("\r\n", "\n").replace("\u2028", "\n").replace("\u2029", "\n").strip()
    if not cleaned:
        return ["Peace comes from within.", "Do not seek it without."]
    raw_lines = [l.strip() for l in cleaned.split("\n") if l.strip()]
    if len(raw_lines) == 1 and ". " in cleaned:
        return [s.strip() for s in re.split(r'(?<=[.!?])\s+', cleaned) if s.strip()]
    return [s.strip() for s in re.split(r'\n\s*\n', cleaned) if s.strip()]


def prepare_poetic_lines(text, sentence_start_times=None):
    """
    Formats overlay_text into left-aligned poetic lines & stanzas synced to each spoken sentence.
    Stanza 0 locks in at Frame 0 (t=0.00s) for a clean IG/FB Reels cover; subsequent stanzas
    fade in right as the narrator begins speaking them.
    """
    stanzas = [strip_audio_tags(s) for s in split_stanzas(text)]
    line_height = 60
    stanza_gap = 40
    current_y = 0
    line_items = []
    file_idx = 0

    for s_idx, stanza in enumerate(stanzas):
        if sentence_start_times and s_idx < len(sentence_start_times):
            stanza_base_t = sentence_start_times[s_idx]
        elif sentence_start_times:
            stanza_base_t = sentence_start_times[-1] + ((s_idx - len(sentence_start_times) + 1) * 3.0)
        else:
            stanza_base_t = VO_START_DELAY + (s_idx * 3.0)

        line_in_stanza = 0
        for subline in stanza.split("\n"):
            subline = subline.strip()
            if not subline:
                continue
            wrapped = wrap_stanza_lines(subline, width=28)
            for w_line in wrapped:
                fname = f"quote_line_{file_idx}.txt"
                with open(fname, "w", encoding="utf-8", newline="\n") as f:
                    f.write(w_line.strip())
                is_opening_hook = (s_idx == 0)
                line_items.append({
                    "fname": fname,
                    "rel_y": current_y,
                    "fontfile": get_font_for_text(w_line),
                    "start_t": 0.00 if is_opening_hook else round(stanza_base_t + (line_in_stanza * 0.28), 2),
                    "instant_hook": is_opening_hook
                })
                current_y += line_height
                file_idx += 1
                line_in_stanza += 1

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


def apply_edge_fade(samples, sr=24000, fade_ms=20):
    """Applies a 20ms fade-in/out to eliminate clicks between sentences."""
    audio = samples.astype(np.float32)
    n = min(int(sr * (fade_ms / 1000.0)), len(audio) // 4)
    if n > 1:
        audio[:n] *= np.linspace(0.0, 1.0, n, dtype=np.float32)
        audio[-n:] *= np.linspace(1.0, 0.0, n, dtype=np.float32)
    return audio


# ---------------------------------------------------------------------------
# VOICE MATCHING HELPERS
# ---------------------------------------------------------------------------
def find_reference_file():
    return next((c for c in REFERENCE_CANDIDATES if os.path.exists(c) and os.path.getsize(c) > 5000), None)


def prepare_reference_voice_clip():
    """
    Builds the cloning prompt from your uploaded voice_ref file WITHOUT altering its tone:
      - NO de-esser / EQ / highpass on the reference (the old version darkened it before cloning,
        so the clone could never match the original).
      - Long dead pauses are shortened (not deleted) so the model hears dense speech but keeps a natural rhythm.
      - Up to 15 s of speech is kept: Chatterbox Turbo conditions on 15 s (speaker tokens) / 10 s (decoder).
      - Turbo requires > 5 s of audio.
    Falls back to an Edge-TTS seed ONLY when ALLOW_VOICE_FALLBACK=1 and no reference file exists.
    """
    found = find_reference_file()
    out = "voice_ref_24k.wav"

    if found:
        print(f"Cloning custom reference voice clip: {found}")
        filter_attempts = [
            "silenceremove=stop_periods=-1:stop_duration=0.40:stop_threshold=-50dB:stop_silence=0.20",
            "silenceremove=stop_periods=-1:stop_duration=0.40:stop_threshold=-50dB",
            "anull",
        ]
        for af in filter_attempts:
            try:
                subprocess.run(
                    ["ffmpeg", "-y", "-i", found, "-af", af, "-t", "15", "-ar", "24000", "-ac", "1", out],
                    check=True, capture_output=True
                )
                dur = get_duration(out)
                if os.path.exists(out) and dur > 5.5:
                    print(f"Reference prompt ready: {out} ({dur:.1f}s, filter='{af}')")
                    return out
                print(f"Reference prompt too short after filter '{af}' ({dur:.1f}s); trying next option...")
            except Exception as e:
                print(f"Reference prep attempt skipped ({af}): {e}")
        raise RuntimeError(
            f"{found} has less than ~5.5 s of usable speech. Chatterbox Turbo needs a longer clean reference (10-15 s ideal)."
        )

    if not ALLOW_VOICE_FALLBACK:
        raise FileNotFoundError(
            "No voice reference found. Commit voice_ref.mp3 (or voice_ref.wav) to the repo root, "
            "or set ALLOW_VOICE_FALLBACK=1 to use a generic Edge-TTS seed voice."
        )

    try:
        import edge_tts
        is_female = ("female" in DEFAULT_VOICE_GENDER)
        seed_voice = "en-US-AvaMultilingualNeural" if is_female else "en-GB-RyanNeural"
        seed_text = (
            "Sometimes the quietest moments in life carry the deepest meaning. "
            "Take a slow breath, let the noise fade away, and listen closely to what your heart has been trying to tell you."
        )
        print(f"No voice_ref file found in repo root. Creating auto-reference seed with {seed_voice}...")
        communicate = edge_tts.Communicate(seed_text, voice=seed_voice, rate="-10%", pitch="-2Hz")
        asyncio.run(communicate.save("seed_ref.mp3"))
        subprocess.run([
            "ffmpeg", "-y", "-i", "seed_ref.mp3",
            "-t", "15", "-ar", "24000", "-ac", "1",
            out
        ], check=True)
        if os.path.exists(out) and os.path.getsize(out) > 5000:
            return out
    except Exception as e:
        print(f"Auto-reference seed skipped: {e}")

    return None


def _unit(v):
    v = np.asarray(v, dtype=np.float32).reshape(-1)
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


def load_reference_embedding(tts_model, ref_clip):
    """Speaker embedding of the reference, using Chatterbox's own voice encoder (same one used for cloning)."""
    try:
        import librosa
        ref16, _ = librosa.load(ref_clip, sr=16000)
        emb = tts_model.ve.embeds_from_wavs([ref16], sample_rate=16000, as_spk=True)
        return _unit(emb)
    except Exception as e:
        print(f"Reference speaker-embedding skipped ({e}); best-of-N selection disabled.")
        return None


def voice_similarity(tts_model, ref_emb, wav_np, sr):
    """Cosine similarity (1.0 = identical speaker embedding) between a generated take and the reference."""
    if ref_emb is None:
        return None
    try:
        import librosa
        w16 = librosa.resample(wav_np.astype(np.float32), orig_sr=sr, target_sr=16000) if sr != 16000 else wav_np
        emb = tts_model.ve.embeds_from_wavs([w16], sample_rate=16000, as_spk=True)
        return float(np.dot(ref_emb, _unit(emb)))
    except Exception as e:
        print(f"Similarity check skipped: {e}")
        return None


MATCH_BAND_CENTERS = [100, 160, 250, 400, 630, 1000, 1600, 2500, 4000, 6300, 8000]


def _speech_band_levels(path):
    """Average speech spectrum (dB per octave-wide band) over the voiced frames of a file."""
    y, sr = sf.read(path, dtype="float32")
    if y.ndim > 1:
        y = y.mean(axis=1)
    n_fft, hop = 2048, 512
    if len(y) < n_fft * 4:
        return None
    win = np.hanning(n_fft).astype(np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(y, n_fft)[::hop] * win
    power = np.abs(np.fft.rfft(frames, axis=1)) ** 2
    frame_energy = power.sum(axis=1)
    peak = float(frame_energy.max())
    if peak <= 0:
        return None
    keep = frame_energy > peak * 10 ** (-3.5)  # frames within 35 dB of the loudest = speech
    if int(keep.sum()) < 10:
        return None
    ltas = power[keep].mean(axis=0)
    freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)
    levels = {}
    for fc in MATCH_BAND_CENTERS:
        lo, hi = fc / (2 ** 0.5), fc * (2 ** 0.5)
        if hi > (sr / 2) * 0.95:
            continue
        sel = (freqs >= lo) & (freqs < hi)
        if sel.any():
            levels[fc] = 10.0 * np.log10(float(ltas[sel].mean()) + 1e-12)
    return levels


def build_spectral_match_filter(ref_path, gen_path):
    """
    Compares the average tone of the generated voice with the reference and returns an ffmpeg EQ chain
    that moves the clone toward the original (tilt/brightness/warmth only; loudness is ignored).
    Gains are clamped to +/-SPECTRAL_MATCH_MAX_DB so it can never wreck the voice.
    """
    if SPECTRAL_MATCH_STRENGTH <= 0:
        return ""
    try:
        ref = _speech_band_levels(ref_path)
        gen = _speech_band_levels(gen_path)
        if not ref or not gen:
            return ""
        common = [f for f in MATCH_BAND_CENTERS if f in ref and f in gen]
        if len(common) < 5:
            return ""
        # Overall level offset = median across bands (robust: a few badly-off bands don't skew the rest)
        raw_diffs = {f: ref[f] - gen[f] for f in common}
        offset = float(np.median(list(raw_diffs.values())))
        filters = []
        for f in common:
            diff = raw_diffs[f] - offset
            gain = float(np.clip(diff * SPECTRAL_MATCH_STRENGTH, -SPECTRAL_MATCH_MAX_DB, SPECTRAL_MATCH_MAX_DB))
            print(f"  tone match {f:>5} Hz: need {diff:+.1f} dB -> applying {gain:+.1f} dB")
            if abs(gain) >= 0.4:
                filters.append(f"equalizer=f={f}:width_type=o:w=0.8:g={gain:.2f}")
        return ",".join(filters)
    except Exception as e:
        print(f"Spectral match skipped: {e}")
        return ""


def median_pitch_hz(path):
    try:
        import librosa
        y, sr = librosa.load(path, sr=16000)
        f0, _, _ = librosa.pyin(y, fmin=50, fmax=400, sr=sr)
        f0 = f0[~np.isnan(f0)]
        return float(np.median(f0)) if len(f0) else None
    except Exception:
        return None


def slow_down(samples, sr, speed):
    """Slows speech without changing pitch (ffmpeg atempo). speed < 1.0 = slower."""
    if speed >= 0.995:
        return samples
    try:
        sf.write("_slow_in.wav", samples.astype(np.float32), sr)
        subprocess.run(
            ["ffmpeg", "-y", "-i", "_slow_in.wav", "-af", f"atempo={speed:.3f}", "_slow_out.wav"],
            check=True, capture_output=True
        )
        out, _ = sf.read("_slow_out.wav", dtype="float32")
        return out if out.ndim == 1 else out.mean(axis=1)
    except Exception as e:
        print(f"Slow-down skipped: {e}")
        return samples


def split_sentences(phrase):
    """Splits a stanza into sentences so real pauses can be placed between them (tiny pieces are merged)."""
    pieces = [p.strip() for p in re.split(r'(?<=[.!?])\s+', phrase) if p.strip()]
    merged = []
    for p in pieces:
        if merged and len(merged[-1].split()) < 3:
            merged[-1] = merged[-1] + " " + p
        else:
            merged.append(p)
    if len(merged) > 1 and len(merged[-1].split()) < 3:
        merged[-2] = merged[-2] + " " + merged[-1]
        merged.pop()
    return merged or [phrase]


def generate_chatterbox_voiceover(text):
    """
    High-fidelity clone of voice_ref (Chatterbox Turbo, CPU):
      - Reference is used UNPROCESSED (no de-esser/EQ), conditioned ONCE and reused for every stanza
      - Every stanza gets VOICE_CANDIDATES takes with fixed seeds; the take closest to the reference
        speaker embedding is kept (best-of-N)
      - Slower pace (VOICE_SPEED) + longer pauses between sentences and stanzas
      - Light master: highpass + auto tone-match EQ toward the reference + loudness normalisation.
        The old coloring chain (5.6k/7.6k cuts, 9.2k lowpass, compressor, de-esser) is gone because it
        pushed the voice away from the reference.
      - Returns exact start timestamps for every individual visual stanza
    """
    ensure_assets()
    raw_stanzas = split_stanzas(text)
    phrases = [
        re.sub(r'\s{2,}', ' ', s.replace("\n", " ").replace("…", ", ").replace("...", ", ")).strip()
        for s in raw_stanzas
    ]
    if not phrases:
        phrases = ["Peace comes from within.", "Do not seek it without."]

    ref_clip = prepare_reference_voice_clip()
    sentence_start_times = []
    raw_generated = False

    # 1. Primary: Chatterbox Turbo voice cloning
    try:
        from chatterbox.tts_turbo import ChatterboxTurboTTS

        print("Loading ResembleAI Chatterbox Turbo on CPU...")
        tts_model = ChatterboxTurboTTS.from_pretrained(device="cpu")
        sr = int(getattr(tts_model, "sr", 24000))

        ref_emb = None
        if ref_clip and os.path.exists(ref_clip):
            # Condition ONCE: every stanza now uses the identical voice prompt.
            tts_model.prepare_conditionals(ref_clip, norm_loudness=True)
            ref_emb = load_reference_embedding(tts_model, ref_clip)
        else:
            print("WARNING: no reference clip; Chatterbox will use its built-in default voice.")

        segments = []
        cumulative_samples = 0
        total_phrases = len(phrases)
        similarities = []

        try:
            import torch
        except Exception:
            torch = None

        for i, phrase in enumerate(phrases):
            sent_start_sec = round(VO_START_DELAY + (cumulative_samples / float(sr)), 2)
            sentence_start_times.append(sent_start_sec)
            print(f"Synthesizing stanza {i+1}/{total_phrases} (starts at {sent_start_sec:.2f}s): {phrase}")

            n_takes = VOICE_CANDIDATES if ref_emb is not None else 1
            stanza_parts = []
            sentences = split_sentences(phrase)

            for k, sentence in enumerate(sentences):
                best_wav, best_score = None, None
                for c in range(n_takes):
                    if torch is not None:
                        torch.manual_seed(VOICE_SEED + i * 101 + k * 13 + c)
                    wav_tensor = tts_model.generate(
                        sentence,
                        temperature=VOICE_TEMPERATURE,
                        top_p=0.95,
                        repetition_penalty=1.18,
                    )
                    wav_np = wav_tensor.squeeze().detach().cpu().numpy().astype(np.float32)

                    # Trim excess leading/trailing silence per take
                    non_silent = np.where(np.abs(wav_np) > 0.008)[0]
                    if len(non_silent) > 0:
                        pad = int(sr * 0.06)
                        s0 = max(0, non_silent[0] - pad)
                        s1 = min(len(wav_np), non_silent[-1] + pad)
                        wav_np = wav_np[s0:s1]

                    score = voice_similarity(tts_model, ref_emb, wav_np, sr)
                    print(f"   take {c+1}/{n_takes}: speaker similarity = {score if score is None else round(score, 4)}")
                    if best_wav is None or (score is not None and (best_score is None or score > best_score)):
                        best_wav, best_score = wav_np, score

                if best_score is not None:
                    similarities.append(best_score)

                # Slow the chosen take (pitch unchanged), then de-click and add the sentence pause
                best_wav = slow_down(best_wav, sr, VOICE_SPEED)
                stanza_parts.append(apply_edge_fade(best_wav, sr=sr, fade_ms=20))
                if k < len(sentences) - 1:
                    stanza_parts.append(np.zeros(int(sr * SENTENCE_PAUSE_SEC), dtype=np.float32))

            faded = np.concatenate(stanza_parts)
            segments.append(faded)
            cumulative_samples += len(faded)

            if i < total_phrases - 1:
                next_is_final = (i + 1 == total_phrases - 1)
                pause_sec = FINAL_STANZA_PAUSE_SEC if next_is_final else STANZA_PAUSE_SEC
                pause_samples = np.zeros(int(sr * pause_sec), dtype=np.float32)
                segments.append(pause_samples)
                cumulative_samples += len(pause_samples)

        segments.append(np.zeros(int(sr * 0.40), dtype=np.float32))
        sf.write("voice_raw.wav", np.concatenate(segments), sr)

        if os.path.exists("voice_raw.wav") and os.path.getsize("voice_raw.wav") > 2000:
            print("Generated cloned Chatterbox voiceover successfully!")
            raw_generated = True
            if VOICE_REPORT and similarities:
                print(f"VOICE MATCH REPORT: mean speaker similarity = {np.mean(similarities):.4f} "
                      f"(min {np.min(similarities):.4f}) over {len(similarities)} stanza(s)")
    except Exception as e:
        if not ALLOW_VOICE_FALLBACK:
            raise RuntimeError(
                f"Chatterbox voice cloning failed ({e}). Refusing to fall back to a different voice. "
                f"Set ALLOW_VOICE_FALLBACK=1 to allow the Edge-TTS fallback."
            ) from e
        print(f"Chatterbox warning ({e}), falling back to Edge-TTS...")

    # 2. Fallback: Edge-TTS Neural (ONLY when ALLOW_VOICE_FALLBACK=1)
    if not raw_generated and ALLOW_VOICE_FALLBACK:
        sentence_start_times = []
        try:
            import edge_tts
            is_female = ("female" in DEFAULT_VOICE_GENDER)
            fb_voice = "en-US-AvaMultilingualNeural" if is_female else "en-GB-RyanNeural"
            clean_fb = strip_audio_tags(" ... ".join(phrases))
            print(f"Generating fallback voiceover via Edge-TTS ({fb_voice})...")
            communicate = edge_tts.Communicate(clean_fb, voice=fb_voice, rate="-10%", pitch="-2Hz")
            asyncio.run(communicate.save("voice_edge.mp3"))
            subprocess.run([
                "ffmpeg", "-y", "-i", "voice_edge.mp3",
                "-ar", "24000", "-ac", "1", "voice_raw.wav"
            ], check=True)
            if os.path.exists("voice_raw.wav") and os.path.getsize("voice_raw.wav") > 2000:
                raw_generated = True
        except Exception as e2:
            print(f"Fallback TTS failed: {e2}")

    # 3. Light, reference-matched mastering (no heavy coloration)
    if raw_generated:
        match_eq = ""
        if ref_clip and os.path.exists(ref_clip):
            print("Comparing generated voice tone with reference...")
            match_eq = build_spectral_match_filter(ref_clip, "voice_raw.wav")
            if VOICE_REPORT:
                f_ref, f_gen = median_pitch_hz(ref_clip), median_pitch_hz("voice_raw.wav")
                if f_ref and f_gen:
                    print(f"VOICE MATCH REPORT: median pitch reference={f_ref:.0f} Hz, generated={f_gen:.0f} Hz")

        chain = ["aformat=sample_rates=44100:channel_layouts=mono", "highpass=f=65"]
        if match_eq:
            chain.append(match_eq)
        chain += ["loudnorm=I=-14:TP=-1.5:LRA=11", "pan=stereo|c0=c0|c1=c0"]
        try:
            subprocess.run([
                "ffmpeg", "-y", "-i", "voice_raw.wav",
                "-af", ",".join(chain),
                "-ar", "44100", "-ac", "2",
                "voice.mp3"
            ], check=True)
        except Exception as e:
            print(f"Mastering fallback: {e}")
            subprocess.run([
                "ffmpeg", "-y", "-i", "voice_raw.wav",
                "-af", "volume=1.6", "-ar", "44100", "-ac", "2",
                "voice.mp3"
            ], check=True)
    else:
        subprocess.run([
            "ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo:d=10.0",
            "voice.mp3"
        ], check=True)

    if len(sentence_start_times) != len(phrases):
        vo_dur = get_duration("voice.mp3")
        total_chars = max(sum(len(p) for p in phrases), 1)
        elapsed = 0.0
        sentence_start_times = []
        for p in phrases:
            sentence_start_times.append(round(VO_START_DELAY + elapsed, 2))
            elapsed += (len(p) / total_chars) * vo_dur

    return sentence_start_times


def detect_niche_keyword():
    combined = f"{niche} {search_keyword}".lower()
    for key in ASMR_QUERY_MAP:
        if key in combined:
            return key
    return "rain"


def is_real_camera_footage(hit):
    """Enforces 100% real camera footage by rejecting 3D, CGI, animation, AI, cartoon, and abstract clips."""
    hit_type = str(hit.get("type", "")).lower()
    if "animation" in hit_type or "illustration" in hit_type:
        return False

    tags_str = str(hit.get("tags", "")).lower()
    tag_tokens = {t.strip() for t in tags_str.split(",") if t.strip()}
    for banned in BANNED_VISUAL_TAGS:
        if banned in tag_tokens or re.search(rf'\b{re.escape(banned)}\b', tags_str):
            return False
    return True


def download_visual_background(target_duration):
    """Uses ONLY real camera footage (video_type=film + BANNED_VISUAL_TAGS filter). Zero AI image fallback."""
    if PIXABAY_API_KEY:
        try:
            real_footage_queries = [
                urllib.parse.quote(search_keyword),
                urllib.parse.quote(niche),
                "calm+nature+rain",
                "rain+drops+window",
                "ocean+waves+beach",
                "forest+trees+wind",
                "river+stream+water",
                "sunset+clouds+sky"
            ]

            for orientation_param in ["&orientation=vertical", ""]:
                for q in real_footage_queries:
                    if not q:
                        continue
                    url = (
                        f"https://pixabay.com/api/videos/?key={PIXABAY_API_KEY}"
                        f"&q={q}&video_type=film{orientation_param}&per_page=25&safesearch=true"
                    )
                    r = requests.get(url, timeout=20)
                    raw_hits = r.json().get("hits", []) if r.status_code == 200 else []
                    real_hits = [h for h in raw_hits if is_real_camera_footage(h)]

                    if real_hits:
                        random.shuffle(real_hits)
                        for chosen in real_hits[:5]:
                            videos_dict = chosen.get("videos", {})
                            video_url = (
                                videos_dict.get("large", {}).get("url")
                                or videos_dict.get("medium", {}).get("url")
                                or videos_dict.get("small", {}).get("url")
                            )
                            if video_url:
                                vid_data = requests.get(video_url, timeout=60).content
                                if len(vid_data) > 50_000:
                                    with open("raw_video.mp4", "wb") as f:
                                        f.write(vid_data)
                                    print(f"Downloaded verified REAL camera footage from Pixabay (query='{q}', tags='{chosen.get('tags', '')}').")
                                    return
        except Exception as e:
            print(f"Pixabay real footage search warning: {e}")

    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", f"color=c=#0d1b2a:s=1080x1920:r=30:d={target_duration:.2f}",
        "-vf", "noise=alls=8:allf=t+u",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "raw_video.mp4"
    ], check=True)


def fetch_asmr_audio(matched_key, target_duration):
    if FREESOUND_API_KEY and ASMR_VOLUME > 0:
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
        "voice_ref.mp3", "voice_ref_clean.mp3", "ref.mp3", "seed_ref.mp3",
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


def render_ffmpeg(piano_file, vo_duration, total_duration, sentence_start_times):
    line_items, total_height = prepare_poetic_lines(overlay_text, sentence_start_times)

    audio_fade_start = max(total_duration - AUDIO_FADE_DURATION, total_duration - 2.0)
    video_fade_start = max(total_duration - VIDEO_FADE_DURATION, 1.0)
    text_fade_start = max(video_fade_start - 0.30, 4.0)
    text_fade_end = text_fade_start + 0.35

    raw_vid_duration = get_duration("raw_video.mp4")
    if 0.5 < raw_vid_duration < total_duration:
        pts_multiplier = (total_duration + 0.5) / raw_vid_duration
        print(f"Video is {raw_vid_duration:.2f}s (< {total_duration:.2f}s). Stretching speed (setpts={pts_multiplier:.4f}*PTS).")
    else:
        pts_multiplier = 1.0

    adelay_ms = int(VO_START_DELAY * 1000)

    piano_duration = get_duration(piano_file)
    piano_start = random.uniform(0, piano_duration - total_duration - 1) if piano_duration > (total_duration + 4) else 0

    drawtext_chain = []
    for item in line_items:
        start_t = item["start_t"]
        if item.get("instant_hook", False):
            line_alpha = (
                f"if(lt(t,{text_fade_start:.2f}),1,"
                f"if(lt(t,{text_fade_end:.2f}),({text_fade_end:.2f}-t)/0.35,0))"
            )
        else:
            fade_in_end = start_t + 0.70
            line_alpha = (
                f"if(lt(t,{start_t:.2f}),0,"
                f"if(lt(t,{fade_in_end:.2f}),(t-{start_t:.2f})/0.70,"
                f"if(lt(t,{text_fade_start:.2f}),1,"
                f"if(lt(t,{text_fade_end:.2f}),({text_fade_end:.2f}-t)/0.35,0))))"
            )
        y_offset = f"(h-{total_height})/2-70+{item['rel_y']}"
        drawtext_chain.append(
            f"drawtext=fontfile={item['fontfile']}:"
            f"textfile={item['fname']}:"
            f"text_shaping=1:"
            f"fontcolor=#f5f5f3:"
            f"fontsize=45:"
            f"x=76:"
            f"y={y_offset}:"
            f"shadowcolor=black@0.85:shadowx=2:shadowy=3:"
            f"enable='gte(t,{start_t:.2f})':"
            f"alpha='{line_alpha}'"
        )

    drawtext_filters_str = ",".join(drawtext_chain)

    # Upgraded dim scrim to black@0.52 for bright clips + 0.35s seamless loop micro-dissolve
    v_filter = (
        f"[0:v]setpts={pts_multiplier:.4f}*(PTS-STARTPTS),"
        f"scale=1080:1920:force_original_aspect_ratio=increase,"
        f"crop=1080:1920,setsar=1,fps=30,"
        f"eq=brightness=-0.05:contrast=1.08:saturation=0.82,"
        f"colorbalance=rs=-0.02:bs=0.03:rh=0.03:gh=0.01:bh=-0.02,"
        f"noise=alls=4:allf=t+u,"
        f"vignette=PI/4,"
        f"drawbox=x=0:y=0:w=iw:h=ih:color=black@0.52:t=fill,"
        f"{drawtext_filters_str},"
        f"fade=t=out:st={video_fade_start:.2f}:d={VIDEO_FADE_DURATION}[v]"
    )

    # Balanced Studio Sidechain Vocal-Pocket Mix:
    # 1. Centered mono-mastered voice split into main path + sidechain detector
    # 2. Felt-piano uses highpass=80Hz, a -4.5dB midrange vocal pocket (1200Hz), stereo width, and sidechain ducking
    # 3. ASMR rain layer sits at ASMR_VOLUME (0.05 default; set 0.00 at top for pure piano) with 0.08Hz 3D drift
    a_filter = (
        f"[3:a]aformat=sample_rates=44100:channel_layouts=stereo,"
        f"adelay={adelay_ms}|{adelay_ms},apad=whole_dur={total_duration:.2f},"
        f"asplit=2[voice_main][voice_sc];"
        f"[1:a]aformat=sample_rates=44100:channel_layouts=stereo,"
        f"highpass=f=80,"
        f"equalizer=f=1200:width_type=o:w=1.8:g=-4.5,"
        f"lowpass=f=4200,"
        f"extrastereo=m=1.30,"
        f"volume=0.34[piano_eq];"
        f"[piano_eq][voice_sc]sidechaincompress=threshold=0.03:ratio=5:attack=35:release=600:makeup=1[piano_ducked];"
        f"[2:a]aformat=sample_rates=44100:channel_layouts=stereo,"
        f"apulsator=mode=sine:hz=0.08:amount=0.25,"
        f"volume={ASMR_VOLUME:.2f}[asmr_soft];"
        f"[piano_ducked][asmr_soft][voice_main]amix=inputs=3:duration=first:dropout_transition=0:normalize=0,"
        f"alimiter=limit=0.95,"
        f"afade=t=in:st=0:d=0.35,"
        f"afade=t=out:st={audio_fade_start:.2f}:d={AUDIO_FADE_DURATION}[a]"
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

    # Step 1: Generate cloned voiceover FIRST & capture exact stanza timestamps
    sentence_start_times = generate_chatterbox_voiceover(overlay_text)
    vo_duration = get_duration("voice.mp3")

    # Step 2: Calculate Dynamic Total Video Duration = 0.30s entry + full voiceover + 2.8s ambient tail
    total_duration = max(12.0, round(VO_START_DELAY + vo_duration + EXTRA_TAIL_SECONDS, 2))
    print(f"Voiceover length: {vo_duration:.2f}s -> Dynamic Total Video Duration set to: {total_duration:.2f}s")

    # Step 3: Download verified REAL camera footage & audio tracks matched to total_duration
    download_visual_background(total_duration)
    fetch_asmr_audio(matched_key, total_duration)
    piano_file = fetch_relaxing_piano(total_duration)

    # Step 4: Render final video with Voice-Synced Stanzas, 0.35s Loop Micro-Dissolve & Sidechain Mix
    render_ffmpeg(piano_file, vo_duration, total_duration, sentence_start_times)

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
