import os
import re
import sys
import glob
import json
import time
import asyncio
import random
import urllib.parse
import textwrap
import requests
import subprocess

import soundfile as sf
import numpy as np


# ============================================================================
# 1. CLOUDINARY CONFIGURATION
# ============================================================================

raw_cloud_url = os.environ.get("CLOUDINARY_URL", "").strip()

if raw_cloud_url.startswith("CLOUDINARY_URL="):
    raw_cloud_url = raw_cloud_url.split("CLOUDINARY_URL=", 1)[1].strip()

raw_cloud_url = (
    raw_cloud_url.replace("<", "")
    .replace(">", "")
    .strip('"')
    .strip("'")
    .strip()
)

if raw_cloud_url:
    os.environ["CLOUDINARY_URL"] = raw_cloud_url

import cloudinary
import cloudinary.uploader

if raw_cloud_url.startswith("cloudinary://") and "@" in raw_cloud_url:
    try:
        creds_part, cloud_name = raw_cloud_url.replace(
            "cloudinary://", "", 1
        ).split("@", 1)
        api_key, api_secret = creds_part.split(":", 1)
        cloudinary.config(
            cloud_name=cloud_name.strip(),
            api_key=api_key.strip(),
            api_secret=api_secret.strip(),
            secure=True
        )
    except Exception as e:
        print(f"Cloudinary URL parse warning: {e}")


# ============================================================================
# 2. GOOGLE SHEETS / MAKE.COM PAYLOAD
# ============================================================================

raw_payload = os.environ.get("PAYLOAD_JSON", "{}")

try:
    payload = json.loads(raw_payload) if raw_payload else {}
except Exception:
    payload = {}

if not isinstance(payload, dict):
    payload = {}

row_id = str(payload.get("row_id") or "1").strip()
title = str(payload.get("title") or "Daily Calm").strip()
niche = str(payload.get("niche") or "rain").lower().strip()

overlay_text = str(
    payload.get("overlay_text")
    or "Peace comes from within.\n\nDo not seek it without."
).strip()

search_keyword = str(
    payload.get("search_keyword")
    or "rain drops window dark night"
).strip()

caption = str(
    payload.get("caption")
    or "Take a deep breath and relax. #relaxing #asmr #dailycalm #reels"
).strip()

PIXABAY_API_KEY = os.environ.get("PIXABAY_API_KEY", "").strip()
FREESOUND_API_KEY = os.environ.get("FREESOUND_API_KEY", "").strip()
MAKE_WEBHOOK_URL = os.environ.get("MAKE_WEBHOOK_URL", "").strip()
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
GITHUB_REPOSITORY = os.environ.get("GITHUB_REPOSITORY", "").strip()
UPLOAD_PROVIDER = os.environ.get("UPLOAD_PROVIDER", "auto").strip().lower()


# ============================================================================
# 3. ENVIRONMENT HELPERS
# ============================================================================

def _env_float(name, default):
    try:
        val = os.environ.get(name, "").strip()
        return float(val) if val != "" else default
    except Exception:
        return default


def _env_int(name, default):
    try:
        val = os.environ.get(name, "").strip()
        return int(val) if val != "" else default
    except Exception:
        return default


# ============================================================================
# 4. VOICE GENERATION & SPOTIFY PEDALBOARD SETTINGS
# ============================================================================

# Voice engine options:
#   "chatterbox"  = Clones voice_ref.wav via Chatterbox Standard (anti-robotic defaults)
#   "edge_andrew" = Free Microsoft en-US-AndrewMultilingualNeural (ultra-human, zero vocoder buzz)
#   "edge_ryan"   = Free Microsoft en-GB-RyanNeural (clean British baritone, zero vocoder buzz)
VOICE_ENGINE = os.environ.get("VOICE_ENGINE", "chatterbox").strip().lower()
VOICE_MODEL = os.environ.get("VOICE_MODEL", "standard").strip().lower()

# Set USE_DEFAULT_VOICE=1 to test Chatterbox Standard's built-in voice without any voice_ref file
USE_DEFAULT_VOICE = os.environ.get("USE_DEFAULT_VOICE", "0").strip() == "1"

# Anti-robotic Chatterbox defaults: low temperature suppresses token jitter & metallic buzz
VOICE_TEMPERATURE = _env_float("VOICE_TEMPERATURE", 0.65 if USE_DEFAULT_VOICE else 0.44)
VOICE_EXAGGERATION = _env_float("VOICE_EXAGGERATION", 0.30 if USE_DEFAULT_VOICE else 0.34)
VOICE_CFG_WEIGHT = _env_float("VOICE_CFG_WEIGHT", 0.36 if USE_DEFAULT_VOICE else 0.34)

# Best-of-N candidate takes per chunk (automatically 1 when USE_DEFAULT_VOICE=1)
VOICE_CANDIDATES = 1 if USE_DEFAULT_VOICE else max(1, _env_int("VOICE_CANDIDATES", 5))
VOICE_SEED = _env_int("VOICE_SEED", 1234)

# Fail-fast by default: 0 = never silently post Edge-TTS if Chatterbox fails
ALLOW_VOICE_FALLBACK = os.environ.get("ALLOW_VOICE_FALLBACK", "0").strip() == "1"
DEFAULT_VOICE_GENDER = str(payload.get("voice_preset") or "male").strip().lower()
VOICE_REPORT = os.environ.get("VOICE_REPORT", "1").strip() != "0"

# Spotify Pedalboard vocal mastering controls
USE_PEDALBOARD = os.environ.get("USE_PEDALBOARD", "1").strip() != "0"
# Options: "warm_baritone" (default), "calm_whisper", "warm_calm", "whisper_intimate", "warm_broadcast"
PEDALBOARD_PRESET = os.environ.get("PEDALBOARD_PRESET", "warm_baritone").strip().lower()


# ============================================================================
# 5. VOICE REFERENCE SETTINGS
# ============================================================================

VOICE_REFERENCE_FILE = os.environ.get("VOICE_REFERENCE_FILE", "").strip()

# Explicit/clean reference names take priority over legacy sample filenames
REFERENCE_CANDIDATES = [
    "voice_ref_clean.wav",
    "voice_ref_clean.mp3",
    "voice_ref.wav",
    "voice_ref.mp3",
    "voice_ref.m4a",
    "ref.wav",
    "ref.mp3",
    "audio/voice_ref_clean.wav",
    "audio/voice_ref.wav",
    "audio/voice_ref.mp3",
    "Consider_this_profound_idea_We_Marcus｜Classic_Reader.mp3",
    "Consider_this_profound_idea_We_Marcus|Classic_Reader.mp3",
    "voice_ref - Copy (3).mp3",
]


# ============================================================================
# 6. PACING, MASTERING & STUDIO TIMING
# ============================================================================

# Supports 0.60x (slower) up to 1.50x (faster) without pitch shift
VOICE_SPEED = min(1.5, max(0.6, _env_float("VOICE_SPEED", 1.00)))
STANZA_PAUSE_SEC = _env_float("STANZA_PAUSE_SEC", 0.85)
FINAL_STANZA_PAUSE_SEC = _env_float("FINAL_PAUSE_SEC", 1.05)

# 1-octave spectral match + high-frequency boost guard (prevents 4-8 kHz breath hiss boost)
SPECTRAL_MATCH_STRENGTH = _env_float("SPECTRAL_MATCH_STRENGTH", 0.55)
SPECTRAL_MATCH_MAX_DB = 4.0
SPECTRAL_MATCH_HF_MAX_BOOST_DB = 2.0
# Gentle formant-preserving pitch calibration (only triggers on larger drifts >= 1.2 st)
PITCH_MATCH_STRENGTH = max(0.0, min(1.0, _env_float("PITCH_MATCH_STRENGTH", 0.45)))
VOICE_ROOM = max(0.0, min(0.3, _env_float("VOICE_ROOM", 0.0)))

# Studio Video & Audio Mix Timing
VO_START_DELAY = 0.30         # Instant emotional entry (300ms)
EXTRA_TAIL_SECONDS = 2.8      # Ambient chord tail after voiceover ends
AUDIO_FADE_DURATION = 1.50    # Smooth 1.50s audio fade-out
VIDEO_FADE_DURATION = 0.35    # 0.35s visual micro-dissolve for seamless Reels loop
PIANO_VOLUME = max(0.0, min(0.5, _env_float("PIANO_VOLUME", 0.13)))
ASMR_VOLUME = max(0.0, min(0.3, _env_float("ASMR_VOLUME", 0.015)))


# ============================================================================
# 7. VISUAL FILTERING & ASMR QUERIES
# ============================================================================

BANNED_VISUAL_TAGS = {
    "animation", "animated", "cartoon", "anime",
    "3d", "cgi", "render", "illustration",
    "drawing", "sketch", "painting", "art",
    "abstract", "fractal", "vj", "neon",
    "cyberpunk", "sci-fi", "fantasy", "ai",
    "generated", "digital", "graphic",
    "motion graphics", "particles",
    "matrix", "tunnel", "kaleidoscope",
    "geometry", "game", "virtual"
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


# ============================================================================
# 8. FONT DOWNLOAD & SELECTION
# ============================================================================

def ensure_assets():
    """Downloads a classic poetic book serif font for video text."""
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
                    print(f"Downloaded poetic serif font from {f_url}")
                    break
            except Exception as e:
                print(f"Font download skipped: {e}")


def get_font_for_text(line_text):
    """Selects native serif fonts per line (supports Latin, CJK, and Devanagari cleanly)."""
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


# ============================================================================
# 9. TEXT FORMATTING & STANZA SYNC
# ============================================================================

def wrap_stanza_lines(raw_line, width=28):
    has_dev = bool(re.search(r'[\u0900-\u097f]', raw_line))
    has_lat = bool(re.search(r'[A-Za-z]', raw_line))
    if has_dev and has_lat:
        parts = re.split(
            r'([\u0900-\u097f]+(?:[\s\u0900-\u097f]*[\u0900-\u097f])?[.,!?]*)',
            raw_line
        )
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
    cleaned = PARALINGUISTIC_TAG_RE.sub("", text)
    return re.sub(r'[ \t]{2,}', ' ', cleaned).strip()


def split_stanzas(body_text):
    cleaned = (
        (body_text or "")
        .replace("\r\n", "\n")
        .replace("\u2028", "\n")
        .replace("\u2029", "\n")
        .strip()
    )

    if not cleaned:
        return [
            "Peace comes from within.",
            "Do not seek it without."
        ]

    blocks = [
        s.strip()
        for s in re.split(r'\n\s*\n', cleaned)
        if s.strip()
    ]
    if len(blocks) > 1:
        return blocks

    raw_lines = [line.strip() for line in cleaned.split("\n") if line.strip()]
    if len(raw_lines) == 1:
        if re.search(r'[.!?]\s+', cleaned):
            return [
                s.strip()
                for s in re.split(r'(?<=[.!?])\s+', cleaned)
                if s.strip()
            ]
        return raw_lines

    # Single block with multiple newline-separated lines: split per line if lines are distinct sentences
    ended_sentences = sum(1 for ln in raw_lines if re.search(r'[.!?]["\')\]]?$', ln))
    if ended_sentences >= 2:
        return raw_lines

    return blocks


def join_stanza_lines_for_tts(stanza):
    """Preserves gentle clause breathing pauses across intra-stanza line breaks."""
    lines = [ln.strip() for ln in (stanza or "").split("\n") if ln.strip()]
    if not lines:
        return ""
    if len(lines) == 1:
        return lines[0]

    joined = []
    for idx, ln in enumerate(lines):
        if idx < len(lines) - 1:
            if re.search(r'[,.;:!?…—–]$', ln) or ln.endswith("..."):
                joined.append(ln)
            elif len(ln) >= 18:
                joined.append(ln + "...")
            else:
                joined.append(ln + ",")
        else:
            joined.append(ln)
    return " ".join(joined)


def prepare_poetic_lines(text, sentence_start_times=None):
    """
    Left-aligned poetic lines synced 1-to-1 with each spoken stanza.
    Stanza 0 locks in at Frame 0 (t=0.00s) for a clean IG/FB Reels cover;
    subsequent stanzas fade in smoothly right as the narrator speaks them.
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
            stanza_base_t = (
                sentence_start_times[-1]
                + ((s_idx - len(sentence_start_times) + 1) * 3.0)
            )
        else:
            stanza_base_t = VO_START_DELAY + (s_idx * 3.0)

        line_in_stanza = 0
        sublines = [sl.strip() for sl in stanza.split("\n") if sl.strip()]
        for sub_idx, subline in enumerate(sublines):
            wrapped = wrap_stanza_lines(subline, width=28)
            subline_offset = sub_idx * 0.45
            for w_idx, w_line in enumerate(wrapped):
                fname = f"quote_line_{file_idx}.txt"
                with open(fname, "w", encoding="utf-8", newline="\n") as f:
                    f.write(w_line.strip())

                is_opening_hook = (s_idx == 0)
                line_items.append({
                    "fname": fname,
                    "rel_y": current_y,
                    "fontfile": get_font_for_text(w_line),
                    "start_t": (
                        0.00
                        if is_opening_hook
                        else round(stanza_base_t + subline_offset + (w_idx * 0.24), 2)
                    ),
                    "instant_hook": is_opening_hook
                })
                current_y += line_height
                file_idx += 1
                line_in_stanza += 1

        if s_idx < len(stanzas) - 1:
            current_y += stanza_gap

    total_height = max(line_height, current_y - line_height)
    return line_items, total_height


# ============================================================================
# 10. AUDIO UTILITIES & SPOTIFY PEDALBOARD MASTERING
# ============================================================================

def get_duration(filename):
    try:
        cmd = [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", filename
        ]
        return float(subprocess.check_output(cmd).decode().strip())
    except Exception:
        return 10.0


def apply_edge_fade(samples, sr=24000, fade_ms=25):
    audio = np.asarray(samples, dtype=np.float32).copy()
    n = min(int(sr * fade_ms / 1000.0), len(audio) // 4)
    if n > 1:
        audio[:n] *= np.linspace(0.0, 1.0, n, dtype=np.float32)
        audio[-n:] *= np.linspace(1.0, 0.0, n, dtype=np.float32)
    return audio


def apply_pedalboard_mastering(in_wav, out_wav, preset="warm_baritone", room_amount=0.0):
    """
    Runs Spotify Pedalboard C++ studio DSP at 44.1 kHz for warm, calm, clear TTS.
    Presets: 'warm_baritone' (default), 'calm_whisper', 'warm_calm', 'whisper_intimate', 'warm_broadcast'.
    Returns True if processed cleanly, False if Pedalboard is unavailable (triggers FFmpeg fallback).
    """
    try:
        from pedalboard import (
            Pedalboard,
            HighpassFilter,
            LowShelfFilter,
            PeakFilter,
            HighShelfFilter,
            Compressor,
            Gain,
            Reverb,
            Limiter,
        )
    except Exception as e:
        print(f"Spotify Pedalboard not installed ({e}); using FFmpeg mastering chain.")
        return False

    try:
        audio, sr = sf.read(in_wav, dtype="float32")
        if audio.ndim > 1:
            audio = audio.mean(axis=1)

        if preset == "warm_baritone":
            # Preserves 68-85 Hz chest warmth while smoothing S3Gen metallic vocoder buzz
            plugins = [
                HighpassFilter(cutoff_frequency_hz=48.0),
                LowShelfFilter(cutoff_frequency_hz=145.0, gain_db=1.2, q=0.707),
                PeakFilter(cutoff_frequency_hz=290.0, gain_db=-0.9, q=1.0),
                PeakFilter(cutoff_frequency_hz=2800.0, gain_db=-1.0, q=0.9),
                HighShelfFilter(cutoff_frequency_hz=7500.0, gain_db=-1.6, q=0.707),
                Compressor(threshold_db=-21.0, ratio=1.8, attack_ms=22.0, release_ms=240.0),
                Gain(gain_db=1.5),
            ]
        elif preset == "calm_whisper":
            # Combined soothing chest warmth + soft breath air + even whisper leveling
            plugins = [
                HighpassFilter(cutoff_frequency_hz=50.0),
                LowShelfFilter(cutoff_frequency_hz=155.0, gain_db=2.2, q=0.707),
                PeakFilter(cutoff_frequency_hz=280.0, gain_db=-1.8, q=1.1),
                PeakFilter(cutoff_frequency_hz=2800.0, gain_db=1.1, q=1.0),
                HighShelfFilter(cutoff_frequency_hz=9500.0, gain_db=0.6, q=0.707),
                Compressor(threshold_db=-23.0, ratio=2.6, attack_ms=14.0, release_ms=200.0),
                Gain(gain_db=3.0),
            ]
        elif preset == "warm_calm":
            plugins = [
                HighpassFilter(cutoff_frequency_hz=65.0),
                LowShelfFilter(cutoff_frequency_hz=155.0, gain_db=2.2, q=0.707),
                PeakFilter(cutoff_frequency_hz=280.0, gain_db=-1.8, q=1.1),
                PeakFilter(cutoff_frequency_hz=2800.0, gain_db=1.0, q=1.0),
                HighShelfFilter(cutoff_frequency_hz=9000.0, gain_db=-0.5, q=0.707),
                Compressor(threshold_db=-22.0, ratio=2.2, attack_ms=18.0, release_ms=220.0),
                Gain(gain_db=2.0),
            ]
        elif preset == "whisper_intimate":
            plugins = [
                HighpassFilter(cutoff_frequency_hz=75.0),
                LowShelfFilter(cutoff_frequency_hz=160.0, gain_db=1.6, q=0.707),
                PeakFilter(cutoff_frequency_hz=280.0, gain_db=-2.0, q=1.1),
                PeakFilter(cutoff_frequency_hz=3000.0, gain_db=1.4, q=1.1),
                HighShelfFilter(cutoff_frequency_hz=9500.0, gain_db=1.5, q=0.707),
                Compressor(threshold_db=-24.0, ratio=3.0, attack_ms=10.0, release_ms=160.0),
                Gain(gain_db=3.5),
            ]
        else:
            # "warm_broadcast": rich warmth + crisp 3.1 kHz clarity + broadcast leveling
            plugins = [
                HighpassFilter(cutoff_frequency_hz=75.0),
                LowShelfFilter(cutoff_frequency_hz=165.0, gain_db=2.0, q=0.707),
                PeakFilter(cutoff_frequency_hz=280.0, gain_db=-2.2, q=1.2),
                PeakFilter(cutoff_frequency_hz=3100.0, gain_db=1.8, q=1.0),
                HighShelfFilter(cutoff_frequency_hz=9500.0, gain_db=1.2, q=0.707),
                Compressor(threshold_db=-20.0, ratio=2.8, attack_ms=12.0, release_ms=160.0),
                Gain(gain_db=2.5),
            ]

        if room_amount > 0.0:
            wet = min(0.12, room_amount * 0.40)
            plugins.append(
                Reverb(
                    room_size=0.15,
                    damping=0.85,
                    wet_level=wet,
                    dry_level=1.0 - wet,
                    width=0.5,
                )
            )

        plugins.append(Limiter(threshold_db=-1.5, release_ms=100.0))

        board = Pedalboard(plugins)
        processed = board(audio, sr)
        sf.write(out_wav, np.asarray(processed, dtype=np.float32), sr, subtype="FLOAT")
        print(f"Applied Spotify Pedalboard mastering (preset='{preset}', sr={sr} Hz).")
        return True
    except Exception as e:
        print(f"Spotify Pedalboard processing skipped ({e}); falling back to FFmpeg chain.")
        return False


# ============================================================================
# 11. REFERENCE VOICE DETECTION & UNPROCESSED PREPARATION
# ============================================================================

def find_reference_file():
    candidates = []
    if VOICE_REFERENCE_FILE:
        candidates.append(VOICE_REFERENCE_FILE)
    candidates.extend(REFERENCE_CANDIDATES)

    seen = set()
    matches = []
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        if os.path.isfile(candidate) and os.path.getsize(candidate) > 5000:
            matches.append(candidate)

    if len(matches) > 1:
        print(
            f"NOTE: Multiple voice reference files found ({matches}). "
            f"Using '{matches[0]}'."
        )
    return matches[0] if matches else None


def compact_reference_for_chatterbox(in_wav, out_wav):
    """
    Trims excess dead silence (>0.26s -> 0.17s with cosine crossfade) so all spoken
    phrases fit cleanly inside Chatterbox's 6s encoder and 10s decoder windows
    without altering EQ, dynamics, or speech transients.
    """
    try:
        audio, sr = sf.read(in_wav, dtype="float32")
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        frame_n = max(1, int(0.020 * sr))
        n_frames = len(audio) // frame_n
        if n_frames < 20:
            return in_wav

        frames = audio[:n_frames * frame_n].reshape(n_frames, frame_n)
        rms = np.sqrt(np.mean(frames * frames, axis=1))
        nonzero = rms[rms > 1e-5]
        active_rms = float(np.percentile(nonzero, 85)) if len(nonzero) else 0.05
        thresh = max(1e-4, active_rms * 0.04)
        is_sil = rms < thresh

        runs = []
        i = 0
        while i < len(is_sil):
            if is_sil[i]:
                j = i
                while j < len(is_sil) and is_sil[j]:
                    j += 1
                runs.append((i, j))
                i = j
            else:
                i += 1

        if not runs:
            return in_wav

        chunks = []
        cur = 0
        keep_head = int(0.10 * sr)
        keep_tail = int(0.08 * sr)
        min_sil = int(0.26 * sr)
        xfade = int(0.015 * sr)
        lead_pad = int(0.06 * sr)
        trail_pad = int(0.10 * sr)

        for a, b in runs:
            s0 = a * frame_n
            s1 = min(len(audio), b * frame_n)
            dur_s = (s1 - s0) / float(sr)
            if s0 == 0 and dur_s > 0.06:
                chunks.append(audio[max(0, s1 - lead_pad):s1])
                cur = s1
            elif s1 >= len(audio) - frame_n and dur_s > 0.12:
                chunks.append(audio[cur:min(len(audio), s0 + trail_pad)])
                cur = len(audio)
            elif (s1 - s0) > min_sil:
                part_a = audio[cur:min(len(audio), s0 + keep_head)]
                seg_b_start = max(s0 + keep_head, s1 - keep_tail)
                part_b = audio[seg_b_start:s1]
                if len(part_a) >= xfade and len(part_b) >= xfade:
                    alpha = 0.5 * (1.0 - np.cos(np.pi * np.arange(xfade, dtype=np.float32) / xfade))
                    blended = part_a[-xfade:] * (1.0 - alpha) + part_b[:xfade] * alpha
                    chunks.append(part_a[:-xfade])
                    chunks.append(blended)
                    chunks.append(part_b[xfade:])
                else:
                    chunks.append(part_a)
                    chunks.append(part_b)
                cur = s1

        if cur < len(audio):
            chunks.append(audio[cur:])

        compacted = np.concatenate(chunks).astype(np.float32) if chunks else audio
        if len(compacted) < int(4.0 * sr):
            return in_wav

        sf.write(out_wav, compacted, sr, subtype="PCM_16")
        print(
            f"Reference conditioning compacted: {len(audio) / sr:.2f}s -> "
            f"{len(compacted) / sr:.2f}s ({out_wav})"
        )
        return out_wav
    except Exception as e:
        print(f"Reference pause compaction skipped: {e}")
        return in_wav


def prepare_reference_voice_clip():
    """
    Returns (None, None) when USE_DEFAULT_VOICE=1 so Chatterbox Standard uses its
    built-in default voice. Otherwise prepares:
      - analysis_clip ('voice_ref_24k.wav'): unprocessed 24 kHz mono PCM (up to 30s)
      - cond_clip ('voice_ref_cond_24k.wav'): silence-compacted 24 kHz clip for Chatterbox
    """
    if USE_DEFAULT_VOICE:
        print("USE_DEFAULT_VOICE=1: skipping reference clip to use Chatterbox Standard's built-in voice.")
        return None, None

    found = find_reference_file()
    out = "voice_ref_24k.wav"
    cond_out = "voice_ref_cond_24k.wav"

    if found:
        print(f"Using voice reference: {found}")
        try:
            subprocess.run(
                [
                    "ffmpeg", "-y", "-i", found,
                    "-vn", "-ss", "0", "-t", "30", "-af", "anull",
                    "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le",
                    out
                ],
                check=True,
                capture_output=True
            )
            dur = get_duration(out)
            if os.path.exists(out) and os.path.getsize(out) > 5000 and dur > 5.5:
                print(f"Reference ready: {out} ({dur:.2f}s)")
                cond_clip = compact_reference_for_chatterbox(out, cond_out)
                return cond_clip, out
        except Exception as e:
            print(f"Reference preparation failed: {e}")

        raise RuntimeError(
            "Voice reference could not be prepared or is shorter than 5.5s. "
            "Please check your uploaded voice_ref.wav / MP3 file."
        )

    if not ALLOW_VOICE_FALLBACK:
        raise FileNotFoundError(
            "No voice reference found. Upload 'voice_ref.wav' (or MP3) to the repository root, "
            "set USE_DEFAULT_VOICE=1 for Chatterbox's built-in voice, or set ALLOW_VOICE_FALLBACK=1."
        )

    try:
        import edge_tts
        is_female = ("female" in DEFAULT_VOICE_GENDER)
        seed_voice = (
            "en-US-AvaMultilingualNeural"
            if is_female
            else "en-GB-RyanNeural"
        )
        seed_text = (
            "Sometimes the quietest moments in life carry the deepest meaning. "
            "Take a slow breath, let the noise fade away, and listen closely to "
            "what your heart has been trying to tell you."
        )
        print(f"Creating temporary reference using {seed_voice}")
        communicate = edge_tts.Communicate(
            seed_text, voice=seed_voice, rate="-8%", pitch="-2Hz"
        )
        asyncio.run(communicate.save("seed_ref.mp3"))
        subprocess.run(
            [
                "ffmpeg", "-y", "-i", "seed_ref.mp3",
                "-t", "15", "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le", out
            ],
            check=True
        )
        if os.path.exists(out) and os.path.getsize(out) > 5000:
            return out, out
    except Exception as e:
        print(f"Automatic reference creation failed: {e}")

    return None, None


# ============================================================================
# 12. SPEAKER EMBEDDING, 1-OCTAVE SPECTRAL MATCH, PITCH & BIDIRECTIONAL SPEED
# ============================================================================

def _unit(v):
    v = np.asarray(v, dtype=np.float32).reshape(-1)
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


def load_reference_embedding(tts_model, ref_clip):
    try:
        import librosa
        ref16, _ = librosa.load(ref_clip, sr=16000)
        emb = tts_model.ve.embeds_from_wavs(
            [ref16], sample_rate=16000, as_spk=True
        )
        return _unit(emb)
    except Exception as e:
        print(f"Reference embedding skipped: {e}")
        return None


def voice_similarity(tts_model, ref_emb, wav_np, sr):
    if ref_emb is None:
        return None
    try:
        import librosa
        w16 = (
            librosa.resample(
                wav_np.astype(np.float32), orig_sr=sr, target_sr=16000
            )
            if sr != 16000
            else wav_np.astype(np.float32)
        )
        emb = tts_model.ve.embeds_from_wavs(
            [w16], sample_rate=16000, as_spk=True
        )
        return float(np.dot(ref_emb, _unit(emb)))
    except Exception as e:
        print(f"Similarity calculation skipped: {e}")
        return None


# Non-overlapping 1-octave spacing prevents bell-filter stacking around 6-7 kHz
MATCH_BAND_CENTERS = [125, 250, 500, 1000, 2000, 4000, 8000]


def _speech_band_levels(path):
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

    keep = frame_energy > peak * 10 ** (-3.5)
    if int(keep.sum()) < 10:
        return None

    ltas = power[keep].mean(axis=0)
    freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)
    levels = {}
    for fc in MATCH_BAND_CENTERS:
        lo = fc / (2 ** 0.5)
        hi = fc * (2 ** 0.5)
        if hi > (sr / 2) * 0.95:
            continue
        sel = (freqs >= lo) & (freqs < hi)
        if sel.any():
            levels[fc] = 10.0 * np.log10(float(ltas[sel].mean()) + 1e-12)
    return levels


def build_spectral_match_filter(ref_path, gen_path):
    if SPECTRAL_MATCH_STRENGTH <= 0:
        return ""
    try:
        ref = _speech_band_levels(ref_path)
        gen = _speech_band_levels(gen_path)
        if not ref or not gen:
            return ""
        common = [f for f in MATCH_BAND_CENTERS if f in ref and f in gen]
        if len(common) < 4:
            return ""
        raw_diffs = {f: ref[f] - gen[f] for f in common}
        offset = float(np.median(list(raw_diffs.values())))
        filters = []
        for f in common:
            diff = raw_diffs[f] - offset
            max_pos = SPECTRAL_MATCH_HF_MAX_BOOST_DB if f >= 4000 else SPECTRAL_MATCH_MAX_DB
            gain = float(
                np.clip(
                    diff * SPECTRAL_MATCH_STRENGTH,
                    -SPECTRAL_MATCH_MAX_DB,
                    max_pos
                )
            )
            print(f"Tone match {f:>4} Hz: {gain:+.2f} dB")
            if abs(gain) >= 0.4:
                filters.append(f"equalizer=f={f}:width_type=o:w=0.7:g={gain:.2f}")
        return ",".join(filters)
    except Exception as e:
        print(f"Spectral matching skipped: {e}")
        return ""


def median_pitch_hz(path):
    try:
        import librosa
        y, sr = librosa.load(path, sr=16000)
        f0, _, _ = librosa.pyin(y, fmin=50, fmax=350, sr=sr)
        f0 = f0[~np.isnan(f0)]
        return float(np.median(f0)) if len(f0) else None
    except Exception:
        return None


def median_pitch_hz_array(wav, sr):
    """Fast in-memory median F0 estimator covering deep baritone voices (50-300 Hz)."""
    try:
        import librosa
        w = (
            librosa.resample(wav.astype(np.float32), orig_sr=sr, target_sr=16000)
            if sr != 16000
            else wav.astype(np.float32)
        )
        f0 = librosa.yin(w, fmin=50, fmax=300, sr=16000, frame_length=2048, hop_length=256)
        rms = librosa.feature.rms(y=w, frame_length=2048, hop_length=256)[0]
        n = min(len(f0), len(rms))
        if not n:
            return None
        f0, rms = f0[:n], rms[:n]
        ok = (rms > 0.12 * rms.max()) & (f0 > 52) & (f0 < 290)
        return float(np.median(f0[ok])) if int(ok.sum()) >= 8 else None
    except Exception:
        return None


def pitch_variation(wav, sr):
    """Secondary pitch-contour spread estimator (supports down to 50 Hz baritone F0)."""
    try:
        import librosa
        w = (
            librosa.resample(
                wav.astype(np.float32), orig_sr=sr, target_sr=16000
            )
            if sr != 16000
            else wav.astype(np.float32)
        )
        f0 = librosa.yin(w, fmin=50, fmax=300, sr=16000, frame_length=2048, hop_length=256)
        rms = librosa.feature.rms(y=w, frame_length=2048, hop_length=256)[0]
        n = min(len(f0), len(rms))
        f0, rms = f0[:n], rms[:n]
        if not n:
            return 0.0
        ok = (rms > 0.1 * rms.max()) & (f0 > 52) & (f0 < 290)
        if int(ok.sum()) < 15:
            return 0.0
        lf = np.log(f0[ok])
        return float(np.percentile(lf, 95) - np.percentile(lf, 5))
    except Exception:
        return 0.0


def trim_take_edges(wav_np, sr):
    """Gently trims excessive dead silence and low-level Chatterbox linger tails."""
    audio = np.asarray(wav_np, dtype=np.float32)
    frame_n = max(1, int(0.010 * sr))
    n_frames = len(audio) // frame_n
    if n_frames < 10:
        return audio
    frames = audio[:n_frames * frame_n].reshape(n_frames, frame_n)
    rms = np.sqrt(np.mean(frames * frames, axis=1))
    nonzero = rms[rms > 1e-5]
    active_rms = float(np.percentile(nonzero, 85)) if len(nonzero) else 0.05
    lead_thresh = max(1e-4, active_rms * 0.018)
    tail_thresh = max(1e-4, active_rms * 0.045)
    lead_active = np.where(rms >= lead_thresh)[0]
    tail_active = np.where(rms >= tail_thresh)[0]
    if not len(lead_active) or not len(tail_active):
        return audio
    start_idx = max(0, int(lead_active[0]) * frame_n - int(0.08 * sr))
    end_idx = min(len(audio), (int(tail_active[-1]) + 1) * frame_n + int(0.14 * sr))
    if end_idx <= start_idx + int(sr * 0.25):
        return audio
    return audio[start_idx:end_idx]


def frame_pitch_jitter(wav, sr):
    """
    Measures frame-to-frame F0 jitter (semitones) and sub-70 Hz gravelly buzz ratio.
    Lower values indicate smoother, less robotic/metallic speech synthesis.
    """
    try:
        import librosa
        w = (
            librosa.resample(wav.astype(np.float32), orig_sr=sr, target_sr=16000)
            if sr != 16000
            else wav.astype(np.float32)
        )
        f0 = librosa.yin(w, fmin=50, fmax=280, sr=16000, frame_length=2048, hop_length=256)
        rms = librosa.feature.rms(y=w, frame_length=2048, hop_length=256)[0]
        n = min(len(f0), len(rms))
        if n < 4:
            return 0.0, 0.0
        f0, rms = f0[:n], rms[:n]
        ok = (rms > 0.12 * rms.max()) & (f0 > 52) & (f0 < 275)
        if int(ok.sum()) < 8:
            return 0.0, 0.0
        pair_ok = ok[:-1] & ok[1:]
        if not np.any(pair_ok):
            return 0.0, float((f0[ok] < 70.0).mean())
        steps = np.abs(12.0 * np.log2(f0[1:][pair_ok] / f0[:-1][pair_ok]))
        steps = steps[steps < 5.0]
        mean_jitter = float(np.mean(steps)) if len(steps) else 0.0
        sub70 = float((f0[ok] < 70.0).mean())
        return mean_jitter, sub70
    except Exception:
        return 0.0, 0.0


def trailing_pitch_spike(wav, sr, take_f0):
    """
    Detects unnatural upward sing-song/warble artifacts in the final 0.45s of a take
    (e.g., Chatterbox stretching the final vowel upward). Returns penalty >= 0.0.
    """
    if not take_f0 or take_f0 <= 0 or len(wav) < int(sr * 0.7):
        return 0.0
    try:
        tail = wav[-int(sr * 0.45):]
        tail_f0 = median_pitch_hz_array(tail, sr)
        if tail_f0 and tail_f0 > take_f0 * 1.28:
            return float(np.clip((tail_f0 / take_f0 - 1.28) * 0.15, 0.0, 0.08))
    except Exception:
        pass
    return 0.0


def align_stanza_pitch_samples(wav_np, sr, f_ref, f_take):
    """
    Applies a clamped formant-preserving pitch alignment only when a chunk's
    median F0 drifts >= 1.20 semitones from the reference voice (preserves raw
    natural vocal fry and micro-inflections on normal takes).
    """
    if PITCH_MATCH_STRENGTH <= 0 or not f_ref or not f_take or f_ref <= 0 or f_take <= 0:
        return wav_np
    semitones_diff = float(12.0 * np.log2(f_ref / f_take))
    if abs(semitones_diff) < 1.20:
        return wav_np

    nudge_st = float(np.clip(semitones_diff * PITCH_MATCH_STRENGTH, -1.6, 1.6))
    pitch_ratio = float(2.0 ** (nudge_st / 12.0))
    try:
        sf.write("_stanza_pitch_in.wav", np.asarray(wav_np, dtype=np.float32), sr)
        for af in [
            f"rubberband=pitch={pitch_ratio:.4f}:formant=preserved:pitchq=quality:transients=crisp:window=short",
            f"rubberband=pitch={pitch_ratio:.4f}:formant=preserved:transients=crisp",
        ]:
            try:
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-i", "_stanza_pitch_in.wav",
                        "-af", af, "-ar", str(sr), "-ac", "1",
                        "_stanza_pitch_out.wav"
                    ],
                    check=True,
                    capture_output=True
                )
                out, _ = sf.read("_stanza_pitch_out.wav", dtype="float32")
                if out.ndim > 1:
                    out = out.mean(axis=1)
                if len(out) >= int(sr * 0.25):
                    print(f"Stanza pitch nudge: {f_take:.1f} Hz -> {nudge_st:+.2f} st")
                    return out
            except Exception:
                continue
    except Exception as e:
        print(f"Stanza pitch nudge skipped: {e}")
    return wav_np


def adjust_speed(samples, sr, speed):
    """
    Adjusts speech tempo (0.60x to 1.50x) without changing pitch.
    Uses rubberband quality mode with crisp transients, with atempo fallback.
    """
    if abs(speed - 1.0) < 0.005:
        return samples

    try:
        sf.write("_speed_in.wav", samples.astype(np.float32), sr)
        filters = [
            f"rubberband=tempo={speed:.3f}:formant=preserved:pitchq=quality:transients=crisp:window=short",
            f"rubberband=tempo={speed:.3f}:formant=preserved:transients=crisp",
            f"atempo={speed:.3f}"
        ]
        for af in filters:
            try:
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-i", "_speed_in.wav",
                        "-af", af, "-ar", str(sr), "-ac", "1",
                        "_speed_out.wav"
                    ],
                    check=True,
                    capture_output=True
                )
                out, _ = sf.read("_speed_out.wav", dtype="float32")
                if out.ndim > 1:
                    out = out.mean(axis=1)
                return out
            except Exception as e:
                print(f"Speed filter skipped ({af}): {e}")
    except Exception as e:
        print(f"Speed adjustment skipped: {e}")

    return samples


def apply_gentle_pitch_match(in_wav, out_wav, f_ref, f_gen):
    """
    Applies a clamped, formant-preserving pitch nudge when generated median F0
    drifts >= 0.45 semitones from the reference voice. Returns path to use next.
    """
    if PITCH_MATCH_STRENGTH <= 0 or not f_ref or not f_gen or f_ref <= 0 or f_gen <= 0:
        return in_wav

    semitones_diff = float(12.0 * np.log2(f_ref / f_gen))
    if abs(semitones_diff) < 0.45:
        return in_wav

    nudge_st = float(np.clip(semitones_diff * PITCH_MATCH_STRENGTH, -1.2, 1.2))
    pitch_ratio = float(2.0 ** (nudge_st / 12.0))
    filters = [
        f"rubberband=pitch={pitch_ratio:.4f}:formant=preserved:pitchq=quality:transients=crisp:window=short",
        f"rubberband=pitch={pitch_ratio:.4f}:formant=preserved:transients=crisp",
    ]
    for af in filters:
        try:
            subprocess.run(
                [
                    "ffmpeg", "-y", "-i", in_wav,
                    "-af", af, "-ar", "24000", "-ac", "1", "-c:a", "pcm_f32le",
                    out_wav
                ],
                check=True,
                capture_output=True
            )
            if os.path.exists(out_wav) and os.path.getsize(out_wav) > 2000:
                print(f"Applied formant-preserving pitch alignment: {nudge_st:+.2f} semitones (ratio={pitch_ratio:.4f}).")
                return out_wav
        except Exception as e:
            print(f"Pitch alignment skipped ({af}): {e}")

    return in_wav


def prepare_tts_text(text):
    text = strip_audio_tags(text)
    text = (
        text.replace("…", ", ")
        .replace("...", ", ")
        .replace("\u2014", ", ")
        .replace("\u2013", ", ")
    )
    return re.sub(r"\s+", " ", text).strip()


def group_phrases_for_tts(phrases, max_chars=95, max_items=2):
    """
    Pairs short adjacent stanzas (<= 95 chars) so fragments like 'Stay anyway.'
    gain natural context without creating overly long chunks that slur or rush.
    """
    if len(phrases) <= 1:
        return [[p] for p in phrases]

    groups = []
    cur = []
    cur_len = 0
    for idx, p in enumerate(phrases):
        is_last = (idx == len(phrases) - 1)
        next_len = cur_len + (1 if cur else 0) + len(p)
        if cur and is_last and len(phrases) >= 4 and len(p) >= 35 and next_len > 80:
            groups.append(cur)
            cur = [p]
            cur_len = len(p)
        elif cur and (len(cur) >= max_items or next_len > max_chars):
            groups.append(cur)
            cur = [p]
            cur_len = len(p)
        else:
            cur.append(p)
            cur_len = next_len
    if cur:
        groups.append(cur)
    return groups


def join_chunk_phrases(sub_phrases):
    """Ensures each sentence inside a paragraph chunk ends in sentence punctuation."""
    parts = []
    for p in sub_phrases:
        p = p.strip()
        if not p:
            continue
        if not re.search(r'[.!?]["\')\]]?$', p):
            p += "."
        parts.append(p)
    return " ".join(parts)


def estimate_stanza_starts_in_chunk(wav_np, sr, chunk_start_sec, sub_phrases):
    """
    Finds Chatterbox's natural inter-sentence breath pauses inside a multi-sentence
    chunk so on-screen captions appear right as each sentence begins.
    """
    if len(sub_phrases) <= 1:
        return [round(chunk_start_sec, 2)]

    audio = np.asarray(wav_np, dtype=np.float32)
    total_dur = len(audio) / float(sr)
    total_chars = max(sum(len(p) for p in sub_phrases), 1)

    expected = []
    cum = 0
    for p in sub_phrases[:-1]:
        cum += len(p)
        expected.append((cum / float(total_chars)) * total_dur)

    gaps = []
    try:
        frame_n = max(1, int(0.015 * sr))
        n_frames = len(audio) // frame_n
        if n_frames >= 20:
            frames = audio[:n_frames * frame_n].reshape(n_frames, frame_n)
            rms = np.sqrt(np.mean(frames * frames, axis=1))
            nonzero = rms[rms > 1e-5]
            active_rms = float(np.percentile(nonzero, 85)) if len(nonzero) else 0.05
            thresh = max(1e-4, active_rms * 0.045)
            is_sil = rms < thresh
            i = 0
            while i < len(is_sil):
                if is_sil[i]:
                    j = i
                    while j < len(is_sil) and is_sil[j]:
                        j += 1
                    g0 = (i * frame_n) / float(sr)
                    g1 = (j * frame_n) / float(sr)
                    if (g1 - g0) >= 0.16 and g0 > 0.25 and g1 < (total_dur - 0.25):
                        gaps.append(g1)
                    i = j
                else:
                    i += 1
    except Exception:
        gaps = []

    starts = [round(chunk_start_sec, 2)]
    prev_rel = 0.0
    used = set()
    tol = max(0.9, total_dur * 0.28)
    for exp_t in expected:
        best_idx = None
        best_dist = tol
        for g_idx, g_end in enumerate(gaps):
            if g_idx in used or g_end <= prev_rel + 0.35:
                continue
            dist = abs(g_end - exp_t)
            if dist < best_dist:
                best_dist = dist
                best_idx = g_idx
        if best_idx is not None:
            rel_t = max(prev_rel + 0.35, gaps[best_idx] - 0.02)
            used.add(best_idx)
        else:
            rel_t = max(prev_rel + 0.35, min(total_dur - 0.25, exp_t))
        prev_rel = rel_t
        starts.append(round(chunk_start_sec + rel_t, 2))

    return starts


# ============================================================================
# 13. MAIN CHATTERBOX STANDARD VOICE GENERATOR + SPOTIFY PEDALBOARD MASTERING
# ============================================================================

def generate_edge_tts_voiceover(phrases, voice_name="en-US-AndrewMultilingualNeural", rate="-10%", pitch="-6Hz"):
    """
    Generates crystal-clear, zero-vocoder-buzz speech via Microsoft Edge Neural voices,
    preserving stanza pauses and exact caption timestamps.
    """
    import edge_tts

    sr = 24000
    segments = []
    cumulative_samples = 0
    sentence_start_times = []
    pause_rng = random.Random(VOICE_SEED)
    total_phrases = len(phrases)

    for i, phrase in enumerate(phrases):
        sent_start_sec = round(VO_START_DELAY + (cumulative_samples / float(sr)), 2)
        sentence_start_times.append(sent_start_sec)
        print(f"\nGenerating Edge-TTS stanza {i + 1}/{total_phrases} ({voice_name})")
        print(f"Start: {sent_start_sec:.2f}s | Text: {phrase}")

        tmp_mp3 = f"_edge_stanza_{i}.mp3"
        tmp_wav = f"_edge_stanza_{i}.wav"
        communicate = edge_tts.Communicate(phrase, voice=voice_name, rate=rate, pitch=pitch)
        asyncio.run(communicate.save(tmp_mp3))
        subprocess.run(
            ["ffmpeg", "-y", "-i", tmp_mp3, "-ar", str(sr), "-ac", "1", "-c:a", "pcm_f32le", tmp_wav],
            check=True,
            capture_output=True
        )
        wav_np, _ = sf.read(tmp_wav, dtype="float32")
        if wav_np.ndim > 1:
            wav_np = wav_np.mean(axis=1)
        wav_np = trim_take_edges(wav_np, sr)
        wav_np = adjust_speed(wav_np, sr, VOICE_SPEED)
        wav_np = apply_edge_fade(wav_np, sr=sr, fade_ms=25)
        segments.append(wav_np)
        cumulative_samples += len(wav_np)

        if i < total_phrases - 1:
            next_is_final = (i + 1 == total_phrases - 1)
            pause_sec = FINAL_STANZA_PAUSE_SEC if next_is_final else STANZA_PAUSE_SEC
            pause_sec *= pause_rng.uniform(0.92, 1.08)
            pause_samples = np.zeros(int(sr * pause_sec), dtype=np.float32)
            segments.append(pause_samples)
            cumulative_samples += len(pause_samples)

    segments.append(np.zeros(int(sr * 0.50), dtype=np.float32))
    sf.write("voice_raw.wav", np.concatenate(segments), sr)
    return sentence_start_times


def generate_chatterbox_voiceover(text):
    ensure_assets()
    raw_stanzas = split_stanzas(text)
    phrases = [prepare_tts_text(join_stanza_lines_for_tts(s)) for s in raw_stanzas]
    phrases = [p for p in phrases if p]

    if not phrases:
        phrases = [
            "Peace comes from within.",
            "Do not seek it without."
        ]

    phrase_groups = group_phrases_for_tts(phrases)

    if USE_DEFAULT_VOICE and VOICE_MODEL != "standard":
        raise ValueError(
            "USE_DEFAULT_VOICE=1 requires VOICE_MODEL=standard "
            "(Chatterbox Turbo has no built-in default voice)."
        )

    sentence_start_times = []
    raw_generated = False
    similarities = []
    ref_f0 = None
    ref_var = None
    cond_clip = None
    analysis_clip = None

    if VOICE_ENGINE in ("edge_andrew", "edge_ryan"):
        voice_name = (
            "en-US-AndrewMultilingualNeural"
            if VOICE_ENGINE == "edge_andrew"
            else "en-GB-RyanNeural"
        )
        pitch_arg = "-6Hz" if VOICE_ENGINE == "edge_andrew" else "-8Hz"
        sentence_start_times = generate_edge_tts_voiceover(
            phrases, voice_name=voice_name, rate="-10%", pitch=pitch_arg
        )
        raw_generated = (
            os.path.exists("voice_raw.wav") and os.path.getsize("voice_raw.wav") > 2000
        )
    else:
        cond_clip, analysis_clip = prepare_reference_voice_clip()

    try:
        if raw_generated:
            pass
        elif VOICE_MODEL not in ("standard", "turbo"):
            raise ValueError("VOICE_MODEL must be standard or turbo.")

        if not raw_generated:
            use_standard = (VOICE_MODEL == "standard")

            if use_standard:
                from chatterbox.tts import ChatterboxTTS
                print("Loading Chatterbox Standard on CPU...")
                tts_model = ChatterboxTTS.from_pretrained(device="cpu")
            else:
                from chatterbox.tts_turbo import ChatterboxTurboTTS
                print("Loading Chatterbox Turbo on CPU...")
                tts_model = ChatterboxTurboTTS.from_pretrained(device="cpu")

            sr = int(getattr(tts_model, "sr", 24000))
            ref_emb = None

            if cond_clip and os.path.exists(cond_clip):
                print("Preparing reference speaker conditionals...")
                if use_standard:
                    tts_model.prepare_conditionals(
                        cond_clip, exaggeration=VOICE_EXAGGERATION
                    )
                else:
                    try:
                        tts_model.prepare_conditionals(cond_clip, norm_loudness=True)
                    except RuntimeError:
                        tts_model.prepare_conditionals(cond_clip, norm_loudness=False)
                ref_emb = load_reference_embedding(tts_model, cond_clip)
                if analysis_clip and os.path.exists(analysis_clip):
                    ref_audio, ref_sr = sf.read(analysis_clip, dtype="float32")
                    if ref_audio.ndim > 1:
                        ref_audio = ref_audio.mean(axis=1)
                    ref_f0 = median_pitch_hz(analysis_clip)
                    ref_var = pitch_variation(ref_audio, ref_sr)
                    if ref_f0:
                        print(f"Reference vocal profile: median_f0={ref_f0:.1f} Hz, pitch_var={ref_var:.3f}")
            else:
                print("Using Chatterbox Standard built-in default voice (1 take per chunk; no reference clip).")

            if use_standard:
                gen_kwargs = dict(
                    temperature=VOICE_TEMPERATURE,
                    repetition_penalty=1.20,
                    min_p=0.05,
                    top_p=1.0,
                    exaggeration=VOICE_EXAGGERATION,
                    cfg_weight=VOICE_CFG_WEIGHT
                )
            else:
                gen_kwargs = dict(
                    temperature=VOICE_TEMPERATURE,
                    repetition_penalty=1.18,
                    top_p=0.95
                )

            try:
                import torch
            except Exception:
                torch = None

            segments = []
            cumulative_samples = 0
            total_chunks = len(phrase_groups)
            pause_rng = random.Random(VOICE_SEED)

            for i, sub_phrases in enumerate(phrase_groups):
                chunk_text = join_chunk_phrases(sub_phrases)
                chunk_start_sec = VO_START_DELAY + (cumulative_samples / float(sr))

                print(f"\nGenerating chunk {i + 1}/{total_chunks} ({len(sub_phrases)} stanza(s))")
                print(f"Start: {chunk_start_sec:.2f}s")
                print(f"Text: {chunk_text}")

                n_takes = VOICE_CANDIDATES if ref_emb is not None else 1
                takes = []

                for c in range(n_takes):
                    if torch is not None:
                        torch.manual_seed(VOICE_SEED + i * 101 + c * 13)

                    wav_tensor = tts_model.generate(chunk_text, **gen_kwargs)
                    wav_np = (
                        wav_tensor.squeeze().detach().cpu().numpy().astype(np.float32)
                    )
                    if wav_np.ndim > 1:
                        wav_np = wav_np.mean(axis=0)

                    if len(wav_np) < int(sr * 0.25):
                        raise RuntimeError("Generated speech segment is unexpectedly short.")

                    wav_np = trim_take_edges(wav_np, sr)
                    score = voice_similarity(tts_model, ref_emb, wav_np, sr)
                    f0_take = median_pitch_hz_array(wav_np, sr)
                    var = pitch_variation(wav_np, sr) if n_takes > 1 else 0.0
                    jitter, sub70 = frame_pitch_jitter(wav_np, sr) if n_takes > 1 else (0.0, 0.0)
                    tail_pen = trailing_pitch_spike(wav_np, sr, f0_take)
                    dur_take = len(wav_np) / float(sr)
                    expected_max_dur = max(4.2, len(chunk_text) * 0.145)
                    dur_pen = 0.04 if dur_take > expected_max_dur else 0.0
                    print(
                        f"Take {c + 1}/{n_takes}: "
                        f"similarity={score if score is None else round(score, 4)}, "
                        f"f0={f0_take if f0_take is None else round(f0_take, 1)} Hz, "
                        f"jitter={jitter:.2f}st, <70Hz={sub70*100:.0f}%, dur={dur_take:.2f}s"
                        f"{' [tail-spike]' if tail_pen > 0 else ''}"
                        f"{' [long-dur]' if dur_pen > 0 else ''}"
                    )
                    takes.append((wav_np, score, var, f0_take, tail_pen + dur_pen, jitter, sub70))

                scored = [t for t in takes if t[1] is not None]
                if scored:
                    top = max(t[1] for t in scored)
                    close = [t for t in scored if t[1] >= top - 0.030]

                    def _take_rank(t):
                        _, sim, var_t, f0_t, glitch_pen, jit_t, sub70_t = t
                        rank = sim - glitch_pen
                        rank -= 0.08 * max(0.0, jit_t - 0.55)
                        rank -= 0.10 * max(0.0, sub70_t - 0.08)
                        if ref_f0 and f0_t and f0_t > 0:
                            rank -= 0.09 * abs(np.log2(f0_t / ref_f0))
                        if ref_var and ref_var > 0 and var_t > 0:
                            rank -= 0.025 * abs(var_t - ref_var)
                        return rank

                    best_wav, best_score, best_var, best_f0, _, best_jit, _ = max(close, key=_take_rank)
                    similarities.append(best_score)
                    print(
                        f"Selected take: similarity={best_score:.4f}, "
                        f"f0={best_f0 if best_f0 is None else round(best_f0, 1)} Hz, "
                        f"jitter={best_jit:.2f}st"
                    )
                else:
                    best_wav, _, _, best_f0, _, _, _ = takes[0]

                best_wav = align_stanza_pitch_samples(best_wav, sr, ref_f0, best_f0)
                best_wav = adjust_speed(best_wav, sr, VOICE_SPEED)
                best_wav = apply_edge_fade(best_wav, sr=sr, fade_ms=30)
                sentence_start_times.extend(
                    estimate_stanza_starts_in_chunk(best_wav, sr, chunk_start_sec, sub_phrases)
                )
                segments.append(best_wav)
                cumulative_samples += len(best_wav)

                if i < total_chunks - 1:
                    next_is_final = (i + 1 == total_chunks - 1)
                    pause_sec = (
                        FINAL_STANZA_PAUSE_SEC if next_is_final else STANZA_PAUSE_SEC
                    )
                    pause_sec *= pause_rng.uniform(0.90, 1.10)
                    pause_samples = np.zeros(int(sr * pause_sec), dtype=np.float32)
                    segments.append(pause_samples)
                    cumulative_samples += len(pause_samples)

            segments.append(np.zeros(int(sr * 0.50), dtype=np.float32))
            sf.write("voice_raw.wav", np.concatenate(segments), sr)

            if os.path.exists("voice_raw.wav") and os.path.getsize("voice_raw.wav") > 2000:
                print("\nChatterbox voice generation completed.")
                raw_generated = True
                if VOICE_REPORT and similarities:
                    print(
                        "VOICE MATCH REPORT: "
                        f"mean similarity={np.mean(similarities):.4f}; "
                        f"minimum similarity={np.min(similarities):.4f}; "
                        f"total takes selected={len(similarities)}"
                    )

    except Exception as e:
        if not ALLOW_VOICE_FALLBACK:
            raise RuntimeError(
                f"Chatterbox voice generation failed: {e}. Strict mode is enabled. "
                "Set ALLOW_VOICE_FALLBACK=1 to permit Edge-TTS fallback."
            ) from e
        print(f"Chatterbox error: {e}\nAttempting Edge-TTS fallback...")

    # Edge-TTS Fallback (ONLY when ALLOW_VOICE_FALLBACK=1)
    if not raw_generated and ALLOW_VOICE_FALLBACK:
        sentence_start_times = []
        try:
            import edge_tts
            is_female = ("female" in DEFAULT_VOICE_GENDER)
            fb_voice = (
                "en-US-AvaMultilingualNeural"
                if is_female
                else "en-GB-RyanNeural"
            )
            clean_fb = " ... ".join(phrases)
            print(f"Using Edge-TTS fallback: {fb_voice}")
            communicate = edge_tts.Communicate(
                clean_fb, voice=fb_voice, rate="-8%", pitch="-2Hz"
            )
            asyncio.run(communicate.save("voice_edge.mp3"))
            subprocess.run(
                [
                    "ffmpeg", "-y", "-i", "voice_edge.mp3",
                    "-ar", "24000", "-ac", "1", "voice_raw.wav"
                ],
                check=True
            )
            if os.path.exists("voice_raw.wav") and os.path.getsize("voice_raw.wav") > 2000:
                raw_generated = True
        except Exception as e:
            print(f"Edge-TTS fallback failed: {e}")

    # Broadcast Mastering: Optional Pitch Calibration & Ref Spectral Match -> Spotify Pedalboard -> FFmpeg De-Esser & Loudnorm
    if raw_generated:
        raw_input = "voice_raw.wav"
        match_eq = ""
        if analysis_clip and os.path.exists(analysis_clip):
            print("\nComparing reference and generated voice tone...")
            f_ref = ref_f0 or median_pitch_hz(analysis_clip)
            f_gen = median_pitch_hz(raw_input)
            if f_ref and f_gen:
                if VOICE_REPORT:
                    print(
                        f"PITCH REPORT: reference={f_ref:.1f} Hz, "
                        f"generated={f_gen:.1f} Hz"
                    )
                raw_input = apply_gentle_pitch_match(
                    raw_input, "voice_raw_pitched.wav", f_ref, f_gen
                )
            match_eq = build_spectral_match_filter(analysis_clip, raw_input)
        elif VOICE_REPORT:
            f_gen = median_pitch_hz(raw_input)
            if f_gen:
                print(f"PITCH REPORT (built-in voice): generated={f_gen:.1f} Hz")

        is_baritone_preset = (PEDALBOARD_PRESET == "warm_baritone")
        deesser_filter = (
            "deesser=i=0.14:m=0.35:f=0.50:s=o"
            if is_baritone_preset
            else "deesser=i=0.26:m=0.40:f=0.50:s=o"
        )
        loudnorm_filter = (
            "loudnorm=I=-15.5:TP=-1.5:LRA=7.5"
            if is_baritone_preset
            else "loudnorm=I=-14:TP=-1.5:LRA=6"
        )

        pb_done = False
        if USE_PEDALBOARD:
            # Stage 1: Upsample to 44.1 kHz float WAV (+ optional reference tone match) before Pedalboard
            pre_chain = ["aformat=sample_rates=44100:channel_layouts=mono"]
            if match_eq:
                pre_chain.append(match_eq)
            try:
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-i", raw_input,
                        "-af", ",".join(pre_chain),
                        "-ar", "44100", "-ac", "1", "-c:a", "pcm_f32le",
                        "voice_44k.wav"
                    ],
                    check=True,
                    capture_output=True
                )
                # Stage 2: Spotify Pedalboard C++ studio EQ, compression, optional room, and limiter
                pb_done = apply_pedalboard_mastering(
                    "voice_44k.wav",
                    "voice_pb.wav",
                    preset=PEDALBOARD_PRESET,
                    room_amount=VOICE_ROOM,
                )
            except Exception as e_pre:
                print(f"Pedalboard pre-stage skipped: {e_pre}")

        if pb_done:
            # Stage 3: FFmpeg sibilance control + EBU R128 broadcast loudness
            finish_chain = [
                deesser_filter,
                loudnorm_filter,
                "pan=stereo|c0=c0|c1=c0",
            ]
            try:
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-i", "voice_pb.wav",
                        "-af", ",".join(finish_chain),
                        "-ar", "44100", "-ac", "2", "voice.mp3"
                    ],
                    check=True
                )
            except Exception as e_fin:
                print(f"Post-Pedalboard finishing fallback: {e_fin}")
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-i", "voice_pb.wav",
                        "-af", f"{loudnorm_filter},pan=stereo|c0=c0|c1=c0",
                        "-ar", "44100", "-ac", "2", "voice.mp3"
                    ],
                    check=True
                )
        else:
            # Pure FFmpeg fallback chain (if USE_PEDALBOARD=0 or pedalboard is not installed)
            if is_baritone_preset:
                chain = [
                    "aformat=sample_rates=44100:channel_layouts=mono",
                    "highpass=f=48",
                    "equalizer=f=145:width_type=o:w=1.2:g=1.2",
                    "equalizer=f=290:width_type=o:w=1.0:g=-0.9",
                    "equalizer=f=2800:width_type=o:w=1.1:g=-1.0",
                    "treble=g=-1.6:f=7500",
                ]
                comp_filter = "acompressor=threshold=0.09:ratio=1.8:attack=22:release=240:makeup=1.18"
            else:
                chain = [
                    "aformat=sample_rates=44100:channel_layouts=mono",
                    "highpass=f=50",
                    "equalizer=f=155:width_type=o:w=1.2:g=2.2",
                    "equalizer=f=280:width_type=o:w=1.1:g=-1.8",
                    "equalizer=f=2800:width_type=o:w=1.2:g=1.1",
                    "treble=g=0.6:f=9500",
                ]
                comp_filter = "acompressor=threshold=0.08:ratio=2.6:attack=15:release=180:makeup=1.25"

            if match_eq:
                chain.append(match_eq)
            if VOICE_ROOM > 0:
                chain.append(
                    f"aecho=0.9:0.9:40|85:{VOICE_ROOM:.3f}|{VOICE_ROOM / 2:.3f}"
                )
            chain += [
                comp_filter,
                deesser_filter,
                loudnorm_filter,
                "pan=stereo|c0=c0|c1=c0",
            ]
            try:
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-i", raw_input,
                        "-af", ",".join(chain),
                        "-ar", "44100", "-ac", "2", "voice.mp3"
                    ],
                    check=True
                )
            except Exception as e:
                print(f"Mastering fallback: {e}")
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-i", raw_input,
                        "-af", "loudnorm=I=-15.5",
                        "-ar", "44100", "-ac", "2", "voice.mp3"
                    ],
                    check=True
                )
    else:
        raise RuntimeError("No usable voiceover was generated.")

    if len(sentence_start_times) != len(phrases):
        vo_dur = get_duration("voice.mp3")
        total_chars = max(sum(len(p) for p in phrases), 1)
        elapsed = 0.0
        sentence_start_times = []
        for p in phrases:
            sentence_start_times.append(round(VO_START_DELAY + elapsed, 2))
            elapsed += (len(p) / total_chars) * vo_dur

    return sentence_start_times


# ============================================================================
# 14. PIXABAY REAL CAMERA FOOTAGE
# ============================================================================

def detect_niche_keyword():
    combined = f"{niche} {search_keyword}".lower()
    for key in ASMR_QUERY_MAP:
        if key in combined:
            return key
    return "rain"


def is_real_camera_footage(hit):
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
                                    print(f"Downloaded real Pixabay footage (query='{q}').")
                                    return
        except Exception as e:
            print(f"Pixabay search warning: {e}")

    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", f"color=c=#0d1b2a:s=1080x1920:r=30:d={target_duration:.2f}",
            "-vf", "noise=alls=8:allf=t+u",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "raw_video.mp4"
        ],
        check=True
    )


# ============================================================================
# 15. ASMR & PIANO AUDIO
# ============================================================================

def fetch_asmr_audio(matched_key, target_duration):
    if FREESOUND_API_KEY and ASMR_VOLUME > 0:
        try:
            query = urllib.parse.quote(
                ASMR_QUERY_MAP.get(matched_key, f"{search_keyword} ambient")
            )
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
                        print("Downloaded Freesound ASMR.")
                        return
        except Exception as e:
            print(f"Freesound ASMR warning: {e}")

    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", f"anoisesrc=d={target_duration:.2f}:c=pink:r=44100:a=0.035",
            "-af", "bandpass=f=700:width_type=h:w=500,lowpass=f=1800,tremolo=f=0.3:d=0.25,extrastereo=m=1.6",
            "asmr.mp3"
        ],
        check=True
    )


def fetch_relaxing_piano(target_duration):
    for filename in ["piano.mp3", "bgm.mp3", "audio/piano.mp3", "audio/default.mp3"]:
        if os.path.exists(filename) and os.path.getsize(filename) > 10_000:
            print(f"Using custom piano: {filename}")
            return filename

    excluded = {
        "asmr.mp3", "voice.mp3", "voice_raw.mp3", "voice_edge.mp3",
        "seed_ref.mp3", "cloud_piano.mp3", "synth_piano.mp3"
    } | {os.path.basename(c) for c in REFERENCE_CANDIDATES}
    if VOICE_REFERENCE_FILE:
        excluded.add(os.path.basename(VOICE_REFERENCE_FILE))

    custom_tracks = [
        f for f in (
            glob.glob("*.mp3") + glob.glob("music/*.mp3") + glob.glob("audio/*.mp3")
        )
        if os.path.basename(f) not in excluded
        and "voice_ref" not in os.path.basename(f).lower()
        and "classic_reader" not in os.path.basename(f).lower()
        and os.path.getsize(f) > 10_000
    ]
    if custom_tracks:
        chosen_custom = random.choice(custom_tracks)
        print(f"Using uploaded music: {chosen_custom}")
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
            print(f"Freesound piano warning: {e}")

    subprocess.run(
        [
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
        ],
        check=True
    )
    return "synth_piano.mp3"


# ============================================================================
# 16. FINAL VIDEO RENDERING (WHISPER-SENSITIVE SIDECHAIN PIANO + 0.35S LOOP)
# ============================================================================

def render_ffmpeg(piano_file, vo_duration, total_duration, sentence_start_times):
    line_items, total_height = prepare_poetic_lines(
        overlay_text, sentence_start_times
    )

    audio_fade_start = max(total_duration - AUDIO_FADE_DURATION, total_duration - 2.0)
    video_fade_start = max(total_duration - VIDEO_FADE_DURATION, 1.0)
    text_fade_start = max(video_fade_start - 0.30, 4.0)
    text_fade_end = text_fade_start + 0.35

    raw_vid_duration = get_duration("raw_video.mp4")
    if 0.5 < raw_vid_duration < total_duration:
        pts_multiplier = (total_duration + 0.5) / raw_vid_duration
        print(f"Stretching video: {pts_multiplier:.3f}x")
    else:
        pts_multiplier = 1.0

    adelay_ms = int(VO_START_DELAY * 1000)

    piano_duration = get_duration(piano_file)
    piano_start = (
        random.uniform(0, piano_duration - total_duration - 1)
        if piano_duration > total_duration + 4
        else 0
    )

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

    # Whisper-sensitive piano pocket + smooth sidechain ducking + subtle ASMR drift
    a_filter = (
        f"[3:a]aformat=sample_rates=44100:channel_layouts=stereo,"
        f"adelay={adelay_ms}|{adelay_ms},apad=whole_dur={total_duration:.2f},"
        f"asplit=2[voice_main][voice_sc];"
        f"[1:a]aformat=sample_rates=44100:channel_layouts=stereo,"
        f"highpass=f=180,"
        f"equalizer=f=500:width_type=o:w=1.5:g=-3.0,"
        f"equalizer=f=2400:width_type=o:w=1.8:g=-5.0,"
        f"lowpass=f=2800,"
        f"extrastereo=m=1.25,"
        f"volume={PIANO_VOLUME:.2f}[piano_eq];"
        f"[piano_eq][voice_sc]sidechaincompress=threshold=0.015:ratio=4:attack=25:release=900:makeup=1[piano_ducked];"
        f"[2:a]aformat=sample_rates=44100:channel_layouts=stereo,"
        f"apulsator=mode=sine:hz=0.08:amount=0.25,"
        f"volume={ASMR_VOLUME:.3f}[asmr_soft];"
        f"[piano_ducked][asmr_soft][voice_main]amix=inputs=3:duration=first:dropout_transition=0:normalize=0,"
        f"alimiter=limit=0.95,"
        f"afade=t=in:st=0:d=0.15,"
        f"afade=t=out:st={audio_fade_start:.2f}:d={AUDIO_FADE_DURATION}[a]"
    )

    cmd = [
        "ffmpeg", "-y",
        "-i", "raw_video.mp4",
        "-ss", f"{piano_start:.2f}", "-stream_loop", "-1", "-i", piano_file,
        "-stream_loop", "-1", "-i", "asmr.mp3",
        "-i", "voice.mp3",
        "-filter_complex", f"{v_filter};{a_filter}",
        "-map", "[v]", "-map", "[a]",
        "-t", f"{total_duration:.2f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        "final_output.mp4"
    ]

    print("\nRendering final Daily Calm video...")
    subprocess.run(cmd, check=True)
    print("Video rendering completed.")


# ============================================================================
# 17. UPLOADERS (CLOUDINARY + GITHUB RELEASE + LITTERBOX + CATBOX)
# ============================================================================

def upload_to_cloudinary():
    if not raw_cloud_url:
        return None
    try:
        upload_result = cloudinary.uploader.upload(
            "final_output.mp4",
            resource_type="video",
            folder="auto_relaxing_videos"
        )
        video_url = upload_result["secure_url"]
        print(f"Cloudinary upload successful: {video_url}")
        return video_url
    except Exception as e:
        print(f"Cloudinary upload skipped: {e}")
        return None


def upload_to_github_release():
    if not GITHUB_TOKEN or not GITHUB_REPOSITORY:
        return None
    try:
        headers = {
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "Accept": "application/vnd.github+json"
        }
        tag_name = "rendered-videos"
        rel_url = f"https://api.github.com/repos/{GITHUB_REPOSITORY}/releases/tags/{tag_name}"
        r = requests.get(rel_url, headers=headers, timeout=20)
        if r.status_code == 200:
            release_id = r.json()["id"]
        else:
            create_r = requests.post(
                f"https://api.github.com/repos/{GITHUB_REPOSITORY}/releases",
                headers=headers,
                json={
                    "tag_name": tag_name,
                    "name": "Rendered Videos",
                    "body": "Automated Daily Calm MP4 renders",
                    "draft": False,
                    "prerelease": False
                },
                timeout=20
            )
            create_r.raise_for_status()
            release_id = create_r.json()["id"]

        safe_slug = re.sub(r'[^a-zA-Z0-9_-]+', '_', title.lower()).strip('_') or "calm"
        asset_name = f"calm_row{row_id}_{safe_slug}_{int(time.time())}.mp4"
        upload_url = (
            f"https://uploads.github.com/repos/{GITHUB_REPOSITORY}/releases/"
            f"{release_id}/assets?name={urllib.parse.quote(asset_name)}"
        )
        with open("final_output.mp4", "rb") as f:
            up_r = requests.post(
                upload_url,
                headers={
                    "Authorization": f"Bearer {GITHUB_TOKEN}",
                    "Content-Type": "video/mp4"
                },
                data=f.read(),
                timeout=120
            )
            up_r.raise_for_status()
            dl_url = up_r.json().get("browser_download_url", "").strip()
            if dl_url:
                print(f"GitHub Release upload successful: {dl_url}")
                return dl_url
    except Exception as e:
        print(f"GitHub Release upload skipped: {e}")
    return None


def upload_video_with_fallback():
    if UPLOAD_PROVIDER == "github":
        order = [upload_to_github_release, upload_to_cloudinary]
    else:
        order = [upload_to_cloudinary, upload_to_github_release]

    for fn in order:
        url = fn()
        if url:
            return url

    try:
        with open("final_output.mp4", "rb") as f:
            r = requests.post(
                "https://litterbox.catbox.moe/resources/internals/api.php",
                data={"reqtype": "fileupload", "time": "72h"},
                files={"fileToUpload": ("final_output.mp4", f, "video/mp4")},
                timeout=60
            )
            if r.status_code == 200 and r.text.strip().startswith("http"):
                print("Uploaded to Litterbox.")
                return r.text.strip()
    except Exception as e:
        print(f"Litterbox upload failed: {e}")

    with open("final_output.mp4", "rb") as f:
        r = requests.post(
            "https://catbox.moe/user/api.php",
            data={"reqtype": "fileupload"},
            files={"fileToUpload": ("final_output.mp4", f, "video/mp4")},
            timeout=60
        )
        if r.status_code != 200 or not r.text.strip().startswith("http"):
            raise RuntimeError(f"Backup upload failed: {r.text[:300]}")
        print("Uploaded to Catbox.")
        return r.text.strip()


# ============================================================================
# 18. MAIN AUTOMATION
# ============================================================================

def main():
    print("=" * 65)
    print("DAILY CALM — AUTOMATED VIDEO GENERATOR")
    print("=" * 65)
    print(f"Title: {title} | Niche: {niche}")
    print(
        f"Voice model: {VOICE_MODEL} | use_default_voice: {USE_DEFAULT_VOICE} | "
        f"pedalboard: {USE_PEDALBOARD} ({PEDALBOARD_PRESET})"
    )
    print(
        f"Speed: {VOICE_SPEED} | Temp: {VOICE_TEMPERATURE} | "
        f"Exaggeration: {VOICE_EXAGGERATION} | CFG: {VOICE_CFG_WEIGHT}"
    )

    print("\nSTEP 1: Generating voiceover...")
    sentence_start_times = generate_chatterbox_voiceover(overlay_text)
    vo_duration = get_duration("voice.mp3")

    total_duration = max(
        12.0,
        round(VO_START_DELAY + vo_duration + EXTRA_TAIL_SECONDS, 2)
    )
    print(f"Voiceover length: {vo_duration:.2f}s | Total video duration: {total_duration:.2f}s")

    print("\nSTEP 2: Downloading real background footage...")
    matched_key = detect_niche_keyword()
    download_visual_background(total_duration)

    print("\nSTEP 3: Preparing ASMR audio...")
    fetch_asmr_audio(matched_key, total_duration)

    print("\nSTEP 4: Preparing background piano...")
    piano_file = fetch_relaxing_piano(total_duration)

    print("\nSTEP 5: Rendering final video...")
    render_ffmpeg(piano_file, vo_duration, total_duration, sentence_start_times)

    print("\nSTEP 6: Uploading final video...")
    video_url = upload_video_with_fallback()
    if not video_url:
        raise RuntimeError("Video upload did not return a valid URL.")
    print(f"Final video URL: {video_url}")

    if MAKE_WEBHOOK_URL and MAKE_WEBHOOK_URL.startswith("http"):
        resp = requests.post(
            MAKE_WEBHOOK_URL,
            json={
                "row_id": row_id,
                "title": title,
                "video_url": video_url,
                "caption": caption
            },
            timeout=30
        )
        resp.raise_for_status()
        print(f"Make.com webhook completed. HTTP status: {resp.status_code}")
    else:
        print("MAKE_WEBHOOK_URL is missing. Webhook skipped.")

    print("\n" + "=" * 65)
    print("DAILY CALM VIDEO AUTOMATION COMPLETED SUCCESSFULLY")
    print("=" * 65)


if __name__ == "__main__":
    main()
