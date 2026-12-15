import os
import re
import sys
import glob
import json
import time
import math
import zlib
import base64
import struct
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
#   "kokoro"      = Kokoro-82M voice blend + LavaSR 48 kHz + Rubberband -1 st/1.05x + Intimate 2 AM rack (default)
#   "chatterbox"  = Clones voice_ref.wav via Chatterbox Standard
#   "edge_andrew" = Free Microsoft en-US-AndrewMultilingualNeural
#   "edge_ryan"   = Free Microsoft en-GB-RyanNeural
VOICE_ENGINE = os.environ.get("VOICE_ENGINE", "kokoro").strip().lower()
VOICE_MODEL = os.environ.get("VOICE_MODEL", "standard").strip().lower()

# Kokoro-82M + LavaSR-ONNX Studio sound configuration
KOKORO_BLEND = (
    str(payload.get("kokoro_blend") or "").strip()
    or os.environ.get("KOKORO_BLEND", "af_nicole:0.65,am_onyx:0.45").strip()
)
KOKORO_LANG = os.environ.get("KOKORO_LANG", "en-us").strip()
KOKORO_SPEED = min(2.0, max(0.5, _env_float("KOKORO_SPEED", 1.30)))
KOKORO_SENTENCE_PAUSE = max(0.0, min(3.0, _env_float("KOKORO_SENTENCE_PAUSE", 0.25)))
KOKORO_CLAUSE_PAUSE = max(0.0, min(2.0, _env_float("KOKORO_CLAUSE_PAUSE", 0.10)))
KOKORO_TRIM = os.environ.get("KOKORO_TRIM", "1").strip() != "0"

USE_LAVASR = os.environ.get("USE_LAVASR", "1").strip() != "0"
LAVASR_KEEP_24K = os.environ.get("LAVASR_KEEP_24K", "1").strip() != "0"
LAVASR_DENOISE = os.environ.get("LAVASR_DENOISE", "0").strip() == "1"
LAVASR_CUTOFF = _env_int("LAVASR_CUTOFF", 4000)
LAVASR_TRANSITION_BINS = max(16, min(1024, _env_int("LAVASR_TRANSITION_BINS", 256)))
LAVASR_INTRA_THREADS = max(1, min(16, _env_int("LAVASR_INTRA_THREADS", 4)))
LAVASR_INTER_THREADS = max(1, min(8, _env_int("LAVASR_INTER_THREADS", 1)))

VOICE_PITCH_SEMITONES = _env_float("VOICE_PITCH_SEMITONES", -1.0)
VOICE_TEMPO = min(2.0, max(0.5, _env_float("VOICE_TEMPO", 1.05)))

# Set USE_DEFAULT_VOICE=1 to test Chatterbox Standard's built-in voice without any voice_ref file
USE_DEFAULT_VOICE = os.environ.get("USE_DEFAULT_VOICE", "0").strip() == "1"

# Track whether user explicitly pinned Chatterbox knobs via env vars
_EXPLICIT_VOICE_TEMP = os.environ.get("VOICE_TEMPERATURE", "").strip() != ""
_EXPLICIT_VOICE_EXAG = os.environ.get("VOICE_EXAGGERATION", "").strip() != ""
_EXPLICIT_VOICE_CFG = os.environ.get("VOICE_CFG_WEIGHT", "").strip() != ""

# Anti-robotic Chatterbox defaults tuned for calm, soft whisper storytelling
VOICE_TEMPERATURE = _env_float("VOICE_TEMPERATURE", 0.65 if USE_DEFAULT_VOICE else 0.45)
VOICE_EXAGGERATION = _env_float("VOICE_EXAGGERATION", 0.30 if USE_DEFAULT_VOICE else 0.22)
VOICE_CFG_WEIGHT = _env_float("VOICE_CFG_WEIGHT", 0.36 if USE_DEFAULT_VOICE else 0.25)

# Best-of-N candidate takes per stanza (automatically 1 when USE_DEFAULT_VOICE=1)
VOICE_CANDIDATES = 1 if USE_DEFAULT_VOICE else max(1, _env_int("VOICE_CANDIDATES", 5))
VOICE_SEED = _env_int("VOICE_SEED", 1234)

# Fail-fast by default: 0 = never silently post Edge-TTS if primary TTS fails
ALLOW_VOICE_FALLBACK = os.environ.get("ALLOW_VOICE_FALLBACK", "0").strip() == "1"
DEFAULT_VOICE_GENDER = str(payload.get("voice_preset") or "male").strip().lower()
VOICE_REPORT = os.environ.get("VOICE_REPORT", "1").strip() != "0"

# Spotify Pedalboard vocal mastering controls
USE_PEDALBOARD = os.environ.get("USE_PEDALBOARD", "1").strip() != "0"
# Options: "intimate_2am" (default), "calm_whisper", "natural_story", "warm_baritone", "warm_calm", "whisper_intimate", "warm_broadcast"
PEDALBOARD_PRESET = os.environ.get("PEDALBOARD_PRESET", "intimate_2am").strip().lower()


# ============================================================================
# 5. VOICE REFERENCE SETTINGS
# ============================================================================

VOICE_REFERENCE_FILE = os.environ.get("VOICE_REFERENCE_FILE", "").strip()
# Multi-voice selection when >1 valid ref exists: "rotate" (next per video), "random", or "first"
VOICE_SELECTION_MODE = os.environ.get("VOICE_SELECTION_MODE", "rotate").strip().lower()
if VOICE_SELECTION_MODE not in ("rotate", "random", "first"):
    VOICE_SELECTION_MODE = "rotate"

VOICE_POOL_DIRS = ("voices", "voice_refs")
VOICE_EXTENSIONS = (".wav", ".mp3", ".m4a", ".flac", ".ogg")
GENERATED_REF_BASENAMES = {"voice_ref_24k.wav", "voice_ref_cond_24k.wav"}

# Explicit/clean reference names take priority over legacy sample filenames
REFERENCE_CANDIDATES = [
    "voice_ref.wav",
    "voice_ref.mp3",
    "voice_ref.m4a",
    "voice_ref_clean.wav",
    "voice_ref_clean.mp3",
    "ref.wav",
    "ref.mp3",
    "audio/voice_ref.wav",
    "audio/voice_ref.mp3",
    "audio/voice_ref_clean.wav",
]

LEGACY_REFERENCE_CANDIDATES = [
    "Consider_this_profound_idea_We_Marcus｜Classic_Reader.mp3",
    "Consider_this_profound_idea_We_Marcus|Classic_Reader.mp3",
    "voice_ref - Copy (3).mp3",
]


# ============================================================================
# 6. PACING, MASTERING, VISUAL STYLE & GOOGLE DRIVE SCENES
# ============================================================================

# Supports 0.60x (slower) up to 1.50x (faster) without pitch shift (used for Chatterbox/Edge-TTS)
VOICE_SPEED = min(1.5, max(0.6, _env_float("VOICE_SPEED", 0.96)))
STANZA_PAUSE_SEC = _env_float("STANZA_PAUSE_SEC", 0.25)
FINAL_STANZA_PAUSE_SEC = _env_float("FINAL_PAUSE_SEC", 0.35)

# Gentle 1-octave spectral match + high-frequency boost guard
SPECTRAL_MATCH_STRENGTH = _env_float("SPECTRAL_MATCH_STRENGTH", 0.35)
SPECTRAL_MATCH_MAX_DB = 3.0
SPECTRAL_MATCH_HF_MAX_BOOST_DB = 2.0
# Gentle formant-preserving pitch calibration (only triggers on larger drifts >= 1.2 st)
PITCH_MATCH_STRENGTH = max(0.0, min(1.0, _env_float("PITCH_MATCH_STRENGTH", 0.45)))
VOICE_ROOM = max(0.0, min(0.3, _env_float("VOICE_ROOM", 0.0)))

# Studio Video & Audio Mix Timing (0.4s pre-roll + 1.2s tail pad + -28 dB ducked music bed)
VO_START_DELAY = _env_float("VO_START_DELAY", 0.40)
EXTRA_TAIL_SECONDS = _env_float("EXTRA_TAIL_SECONDS", 1.20)
AUDIO_FADE_DURATION = _env_float("AUDIO_FADE_DURATION", 1.50)
VIDEO_FADE_DURATION = _env_float("VIDEO_FADE_DURATION", 0.35)
MUSIC_TRACK = (
    str(payload.get("music_track") or "").strip()
    or os.environ.get("MUSIC_TRACK", "01_forest_mist_whispers.mp3").strip()
)
MUSIC_GAIN_DB = _env_float("MUSIC_GAIN_DB", -28.0)
MUSIC_DUCKING = os.environ.get("MUSIC_DUCKING", "1").strip() != "0"
PIANO_VOLUME = max(0.0, min(0.5, _env_float("PIANO_VOLUME", 0.28)))
ASMR_VOLUME = max(0.0, min(0.3, _env_float("ASMR_VOLUME", 0.0)))

# Typography, Background Animation & Visual Grade: "whisprs" (default), "editorial_italic", or "legacy_stacked"
CAPTION_STYLE = (
    os.environ.get("CAPTION_STYLE", "").strip().lower()
    or str(payload.get("caption_style") or "whisprs").strip().lower()
)
WATERMARK_TEXT = (
    os.environ.get("WATERMARK_TEXT", "").strip()
    or str(payload.get("watermark") or "").strip()
)
BG_ANIMATION = os.environ.get("BG_ANIMATION", "1").strip() != "0"
BG_MOTION_ZOOM = max(0.0, min(0.05, _env_float("BG_MOTION_ZOOM", 0.030)))
LAST_STANZA_SPLIT_OFFSETS = []

# Google Drive / External Per-Line Scene Hosting
GDRIVE_SERVICE_ACCOUNT_JSON = os.environ.get("GDRIVE_SERVICE_ACCOUNT_JSON", "").strip()
GDRIVE_FOLDER_ID = os.environ.get("GDRIVE_FOLDER_ID", "").strip()
GDRIVE_WEBAPP_URL = os.environ.get("GDRIVE_WEBAPP_URL", "").strip()
SCENE_BASE_URL = os.environ.get("SCENE_BASE_URL", "").strip()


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

FONT_DOWNLOAD_SPECS = [
    (
        "KalamBold.ttf",
        [
            "https://raw.githubusercontent.com/google/fonts/main/ofl/kalam/Kalam-Bold.ttf",
            "https://raw.githubusercontent.com/google/fonts/main/ofl/kalam/Kalam-Regular.ttf",
        ],
    ),
    (
        "Kalam.ttf",
        [
            "https://raw.githubusercontent.com/google/fonts/main/ofl/kalam/Kalam-Regular.ttf",
            "https://raw.githubusercontent.com/google/fonts/main/ofl/courgette/Courgette-Regular.ttf",
        ],
    ),
    (
        "CrimsonItalic.ttf",
        [
            "https://raw.githubusercontent.com/google/fonts/main/ofl/crimsontext/CrimsonText-Italic.ttf",
            "https://raw.githubusercontent.com/google/fonts/main/ofl/lora/Lora-Italic%5Bwght%5D.ttf",
        ],
    ),
    (
        "DancingScript.ttf",
        [
            "https://raw.githubusercontent.com/google/fonts/main/ofl/dancingscript/DancingScript%5Bwght%5D.ttf",
        ],
    ),
    (
        "PoetrySerif.ttf",
        [
            "https://raw.githubusercontent.com/google/fonts/main/ofl/crimsontext/CrimsonText-Regular.ttf",
            "https://raw.githubusercontent.com/google/fonts/main/ofl/lora/Lora%5Bwght%5D.ttf",
            "https://raw.githubusercontent.com/google/fonts/main/ofl/cormorantgaramond/CormorantGaramond%5Bwght%5D.ttf",
        ],
    ),
]


def ensure_assets():
    """Downloads caption, italic serif, and watermark fonts if not already present."""
    for font_path, font_urls in FONT_DOWNLOAD_SPECS:
        if os.path.exists(font_path) and os.path.getsize(font_path) >= 40_000:
            continue
        for f_url in font_urls:
            try:
                r = requests.get(f_url, timeout=25)
                if r.status_code == 200 and len(r.content) > 40_000:
                    with open(font_path, "wb") as f:
                        f.write(r.content)
                    print(f"Downloaded font '{font_path}' from {f_url}")
                    break
            except Exception as e:
                print(f"Font download skipped ({font_path}): {e}")


def get_font_for_text(line_text, style=None):
    """Selects caption font matched to style and script (Latin, CJK, Devanagari)."""
    active_style = (style or CAPTION_STYLE or "whisprs").strip().lower()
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
            "Kalam.ttf",
            "/usr/share/fonts/truetype/noto/NotoSerifDevanagari-Regular.ttf",
            "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf"
        ]:
            if os.path.exists(p) and os.path.getsize(p) > 20_000:
                return p

    if active_style == "editorial_italic":
        candidates = [
            "CrimsonItalic.ttf",
            "Kalam.ttf",
            "PoetrySerif.ttf",
            "CormorantGaramond.ttf",
            "/usr/share/fonts/truetype/ebgaramond/EBGaramond12-Italic.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Italic.ttf",
        ]
    elif active_style == "legacy_stacked":
        candidates = [
            "PoetrySerif.ttf",
            "CormorantGaramond.ttf",
            "/usr/share/fonts/truetype/ebgaramond/EBGaramond12-Regular.ttf",
            "/usr/share/fonts/opentype/ebgaramond/EBGaramond12-Regular.otf",
            "/usr/share/fonts/truetype/noto/NotoSerif-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        ]
    else:
        candidates = [
            "KalamBold.ttf",
            "Kalam.ttf",
            "CrimsonItalic.ttf",
            "PoetrySerif.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Italic.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        ]

    for path in candidates:
        if os.path.exists(path) and os.path.getsize(path) > 20_000:
            return path

    return "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"


def get_watermark_font():
    """Returns cursive signature script font for optional bottom @Handle watermark."""
    for path in [
        "DancingScript.ttf",
        "CrimsonItalic.ttf",
        "Kalam.ttf",
        "PoetrySerif.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Italic.ttf",
    ]:
        if os.path.exists(path) and os.path.getsize(path) > 20_000:
            return path
    return get_font_for_text("watermark", style=CAPTION_STYLE)


# ============================================================================
# 9. TEXT FORMATTING & STANZA SYNC
# ============================================================================

def wrap_stanza_lines(raw_line, width=28, balance=False, max_lines=None):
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

    if balance and len(raw_line) > width and len(raw_line) <= 72:
        max_try = min(max(width + 4, 34), len(raw_line))
        min_second = max(8, len(raw_line) // 4)
        for cand_w in range(max(width, len(raw_line) // 2 + 2), max_try + 1):
            wrapped = textwrap.wrap(raw_line, width=cand_w)
            if len(wrapped) == 2 and len(wrapped[1]) >= min_second:
                return wrapped

    wrapped = textwrap.wrap(raw_line, width=width)
    if max_lines == 2 and len(wrapped) > 2:
        for wider in range(width + 2, 38, 2):
            cand = textwrap.wrap(raw_line, width=wider)
            if len(cand) <= 2:
                return cand
        words = raw_line.split()
        if len(words) >= 2:
            mid = len(raw_line) // 2
            best_split = min(
                range(1, len(words)),
                key=lambda k: abs(len(" ".join(words[:k])) - mid),
            )
            return [" ".join(words[:best_split]), " ".join(words[best_split:])]
    return wrapped


def split_stanza_subbeats(stanza, max_chars=48):
    """
    Splits a longer stanza (>max_chars) cleanly along a natural comma/semicolon pause
    (or balanced middle boundary) into 2 visual caption beats so large bold text stays <=2 lines.
    Returns list of (subtext, char_share_fraction).
    """
    clean = re.sub(r'\s+', ' ', (stanza or "").replace("\n", " ")).strip()
    if not clean or len(clean) <= max_chars:
        return [(stanza, 1.0)]

    n = len(clean)
    target = n * 0.50
    candidates = []
    for m in re.finditer(r'[,;:]\s+', clean):
        idx = m.end()
        frac = idx / float(n)
        if 0.25 <= frac <= 0.78:
            candidates.append((abs(idx - target), idx))
    if candidates:
        split_at = min(candidates)[1]
    else:
        space_cands = [
            (abs(m.start() - target), m.end())
            for m in re.finditer(r'\s+', clean)
            if 0.32 <= (m.start() / float(n)) <= 0.70
        ]
        if not space_cands:
            return [(stanza, 1.0)]
        split_at = min(space_cands)[1]

    left = clean[:split_at].strip()
    right = clean[split_at:].strip()
    if len(left) < 10 or len(right) < 10:
        return [(stanza, 1.0)]

    total = max(len(left) + len(right), 1)
    return [(left, len(left) / float(total)), (right, len(right) / float(total))]


def write_center_scrim_png(out_path="center_scrim.png", w=360, h=640):
    """
    Generates a soft elliptical contrast scrim PNG aligned with the y=59% caption anchor
    (peak ~35% dark charcoal behind centered captions, feathering smoothly to 0% toward edges).
    """
    cy = 0.59 * h
    cx = 0.50 * w
    sy = 0.21 * h
    sx = 0.62 * w
    rows = []
    for y in range(h):
        dy = (y - cy) / sy
        vy = math.exp(-0.5 * dy * dy)
        row = bytearray([0])
        for x in range(w):
            dx = (x - cx) / sx
            v = vy * math.exp(-0.5 * dx * dx)
            a = max(0, min(255, int(round(88.0 * v))))
            row.extend((6, 7, 10, a))
        rows.append(bytes(row))

    def _chunk(tag, data):
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(b"".join(rows), 6))
        + _chunk(b"IEND", b"")
    )
    with open(out_path, "wb") as f:
        f.write(png)
    return out_path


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


def compute_scene_windows(sentence_start_times, sentence_end_times, total_duration):
    """
    Computes continuous [clip_start, clip_end] windows for each spoken stanza/line.
    Scene 0 begins at t=0.00; subsequent cuts trigger ~0.12s before each next line's voice onset.
    """
    n = len(sentence_start_times)
    if n == 0:
        return [(0.0, max(1.0, round(total_duration, 3)))]

    cuts = [0.0]
    for idx in range(1, n):
        next_start = float(sentence_start_times[idx])
        prev_end = (
            float(sentence_end_times[idx - 1])
            if sentence_end_times and idx - 1 < len(sentence_end_times)
            else max(cuts[-1] + 0.5, next_start - 0.15)
        )
        cut_t = max(prev_end + 0.04, next_start - 0.12)
        cut_t = min(cut_t, next_start - 0.02 if next_start > cuts[-1] + 0.30 else next_start)
        cut_t = max(cuts[-1] + 0.45, cut_t)
        cuts.append(round(cut_t, 3))

    end_limit = max(float(total_duration), cuts[-1] + 0.80)
    windows = []
    for idx in range(n):
        t0 = cuts[idx]
        t1 = cuts[idx + 1] if idx + 1 < n else round(end_limit, 3)
        windows.append((t0, max(t0 + 0.40, t1)))
    return windows


def prepare_poetic_lines(
    text,
    sentence_start_times=None,
    scene_windows=None,
    total_duration=None,
    caption_style=None,
    stanza_splits=None,
):
    """
    Prepares FFmpeg drawtext metadata per wrapped line.
    - 'whisprs' / 'editorial_italic' (default): centered active-stanza captions that
      swap cleanly in sync with each per-line scene cut (only current stanza shown).
    - 'legacy_stacked': preserves original top-left cumulative stacked poetry mode.
    """
    active_style = (caption_style or CAPTION_STYLE or "whisprs").strip().lower()
    stanzas = [strip_audio_tags(s) for s in split_stanzas(text)]

    if active_style == "legacy_stacked":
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
                        "block_h": line_height,
                        "align": "left",
                        "fontfile": get_font_for_text(w_line, style=active_style),
                        "fontsize": 45,
                        "start_t": (
                            0.00
                            if is_opening_hook
                            else round(stanza_base_t + subline_offset + (w_idx * 0.24), 2)
                        ),
                        "end_t": None,
                        "instant_hook": is_opening_hook,
                    })
                    current_y += line_height
                    file_idx += 1

            if s_idx < len(stanzas) - 1:
                current_y += stanza_gap

        total_height = max(line_height, current_y - line_height)
        return line_items, total_height

    # Active bold centered stanza mode ("whisprs" or "editorial_italic") — large bold <=2 lines per beat
    line_height = 66
    line_items = []
    file_idx = 0
    wrap_width = 30 if active_style == "whisprs" else 31
    fontsize = 52 if active_style == "whisprs" else 50
    default_end = float(total_duration) if total_duration else 24.0

    for s_idx, stanza in enumerate(stanzas):
        if scene_windows and s_idx < len(scene_windows):
            disp_start, disp_end = scene_windows[s_idx]
        else:
            disp_start = (
                float(sentence_start_times[s_idx])
                if sentence_start_times and s_idx < len(sentence_start_times)
                else VO_START_DELAY + (s_idx * 3.0)
            )
            disp_end = (
                float(sentence_start_times[s_idx + 1]) - 0.10
                if sentence_start_times and s_idx + 1 < len(sentence_start_times)
                else default_end
            )
            if s_idx == 0:
                disp_start = 0.00

        beats = split_stanza_subbeats(stanza, max_chars=48)
        beat_windows = []
        if len(beats) == 2 and disp_end - disp_start >= 1.3:
            speech_start = (
                float(sentence_start_times[s_idx])
                if sentence_start_times and s_idx < len(sentence_start_times)
                else disp_start
            )
            custom_offset = (
                stanza_splits[s_idx]
                if stanza_splits and s_idx < len(stanza_splits) and stanza_splits[s_idx]
                else None
            )
            if custom_offset:
                mid_t = speech_start + float(custom_offset)
            else:
                mid_t = disp_start + (disp_end - disp_start) * beats[0][1]
            mid_t = max(disp_start + 0.55, min(disp_end - 0.55, mid_t))
            beat1_end = max(disp_start + 0.45, mid_t - 0.04)
            beat_windows = [
                (beats[0][0], disp_start, beat1_end, (s_idx == 0), False),
                (beats[1][0], mid_t, disp_end, False, s_idx == len(stanzas) - 1),
            ]
        else:
            joined = " ".join(b[0] for b in beats) if len(beats) > 1 else stanza
            beat_windows = [
                (joined, disp_start, disp_end, (s_idx == 0), s_idx == len(stanzas) - 1)
            ]

        for b_text, b_start, b_end, is_hook, is_final in beat_windows:
            wrapped_all = []
            for subline in [sl.strip() for sl in b_text.split("\n") if sl.strip()]:
                wrapped_all.extend(
                    wrap_stanza_lines(subline, width=wrap_width, balance=True, max_lines=2)
                )
            if len(wrapped_all) > 2:
                wrapped_all = wrap_stanza_lines(
                    " ".join(wrapped_all), width=wrap_width + 4, balance=True, max_lines=2
                )
            if not wrapped_all:
                continue

            longest_line = max(len(ln.strip()) for ln in wrapped_all)
            beat_fs = (
                fontsize
                if longest_line <= 34
                else max(38, int(round(fontsize * 34.0 / float(longest_line))))
            )
            beat_lh = int(round(beat_fs * 1.27))
            block_h = len(wrapped_all) * beat_lh
            for w_idx, w_line in enumerate(wrapped_all):
                fname = f"quote_line_{file_idx}.txt"
                with open(fname, "w", encoding="utf-8", newline="\n") as f:
                    f.write(w_line.strip())

                line_items.append({
                    "fname": fname,
                    "rel_y": w_idx * beat_lh,
                    "block_h": block_h,
                    "align": "center",
                    "fontfile": get_font_for_text(w_line, style=active_style),
                    "fontsize": beat_fs,
                    "start_t": round(max(0.0, b_start), 3),
                    "end_t": round(max(b_start + 0.40, b_end), 3),
                    "instant_hook": is_hook,
                    "is_final_stanza": is_final,
                })
                file_idx += 1

    return line_items, line_height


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


MASTER_EQ_PROFILES = {
    # Intimate 2 AM Studio Rack (Kokoro + LavaSR tuned: 76 Hz HP, +2.4@150, -2.6@320, -2.4@2900, -3.2@6200, -20.5/2:1/+1.6, deess=0.42, -16 LUFS)
    "intimate_2am": dict(
        hp=76.0, ls_f=150.0, ls_g=2.4, mid_f=320.0, mid_g=-2.6, mid_q=1.1,
        pres_f=2900.0, pres_g=-2.4, pres_q=0.9, hs_f=6200.0, hs_g=-3.2,
        thr=-20.5, ratio=2.0, att=12.0, rel=200.0, gain=1.6, comp_thr=0.095, makeup=1.20,
        deess="deesser=i=0.42:m=0.38:f=0.50:s=o", lufs=-16.0, lra=6.0,
    ),
    "intimate_2am_mid": dict(
        hp=76.0, ls_f=150.0, ls_g=2.4, mid_f=320.0, mid_g=-2.6, mid_q=1.1,
        pres_f=2900.0, pres_g=-2.4, pres_q=0.9, hs_f=6200.0, hs_g=-3.2,
        thr=-20.5, ratio=2.0, att=12.0, rel=200.0, gain=1.6, comp_thr=0.095, makeup=1.20,
        deess="deesser=i=0.42:m=0.38:f=0.50:s=o", lufs=-16.0, lra=6.0,
    ),
    "intimate_2am_baritone": dict(
        hp=76.0, ls_f=150.0, ls_g=2.4, mid_f=320.0, mid_g=-2.6, mid_q=1.1,
        pres_f=2900.0, pres_g=-2.4, pres_q=0.9, hs_f=6200.0, hs_g=-3.2,
        thr=-20.5, ratio=2.0, att=12.0, rel=200.0, gain=1.6, comp_thr=0.095, makeup=1.20,
        deess="deesser=i=0.42:m=0.38:f=0.50:s=o", lufs=-16.0, lra=6.0,
    ),
    # Female / bright storytelling (F0 >= 162 Hz): airy clarity + tight sub-rumble cut
    "natural_story": dict(
        hp=68.0, ls_f=160.0, ls_g=1.2, mid_f=300.0, mid_g=-1.1, mid_q=1.0,
        pres_f=2900.0, pres_g=-0.6, pres_q=0.9, hs_f=8200.0, hs_g=-1.0,
        thr=-21.5, ratio=2.0, att=18.0, rel=220.0, gain=1.6, comp_thr=0.09, makeup=1.19,
        deess="deesser=i=0.14:m=0.32:f=0.50:s=o", lufs=-15.4, lra=7.0,
    ),
    # Mid male / warm neutral narrator (128-162 Hz F0): full warmth + gentle top smoothing
    "natural_mid": dict(
        hp=55.0, ls_f=155.0, ls_g=0.8, mid_f=300.0, mid_g=-0.9, mid_q=1.0,
        pres_f=2800.0, pres_g=-0.3, pres_q=0.9, hs_f=8000.0, hs_g=-0.9,
        thr=-21.0, ratio=1.8, att=22.0, rel=220.0, gain=1.5, comp_thr=0.09, makeup=1.18,
        deess="deesser=i=0.13:m=0.32:f=0.50:s=o", lufs=-15.5, lra=7.5,
    ),
    # Deep baritone (<128 Hz F0): preserves 60-95 Hz chest resonance + smooths S3Gen fizz
    "warm_baritone": dict(
        hp=48.0, ls_f=145.0, ls_g=1.2, mid_f=290.0, mid_g=-0.9, mid_q=1.0,
        pres_f=2800.0, pres_g=-1.0, pres_q=0.9, hs_f=7500.0, hs_g=-1.6,
        thr=-21.0, ratio=1.8, att=22.0, rel=240.0, gain=1.5, comp_thr=0.09, makeup=1.18,
        deess="deesser=i=0.14:m=0.35:f=0.50:s=o", lufs=-15.5, lra=7.5,
    ),
    "calm_whisper": dict(
        hp=50.0, ls_f=155.0, ls_g=2.2, mid_f=280.0, mid_g=-1.8, mid_q=1.1,
        pres_f=2800.0, pres_g=1.1, pres_q=1.0, hs_f=9500.0, hs_g=0.6,
        thr=-23.0, ratio=2.6, att=14.0, rel=200.0, gain=3.0, comp_thr=0.08, makeup=1.25,
        deess="deesser=i=0.26:m=0.40:f=0.50:s=o", lufs=-14.0, lra=6.0,
    ),
    "warm_calm": dict(
        hp=65.0, ls_f=155.0, ls_g=2.2, mid_f=280.0, mid_g=-1.8, mid_q=1.1,
        pres_f=2800.0, pres_g=1.0, pres_q=1.0, hs_f=9000.0, hs_g=-0.5,
        thr=-22.0, ratio=2.2, att=18.0, rel=220.0, gain=2.0, comp_thr=0.08, makeup=1.22,
        deess="deesser=i=0.22:m=0.38:f=0.50:s=o", lufs=-14.5, lra=6.5,
    ),
    "whisper_intimate": dict(
        hp=75.0, ls_f=160.0, ls_g=1.6, mid_f=280.0, mid_g=-2.0, mid_q=1.1,
        pres_f=3000.0, pres_g=1.4, pres_q=1.1, hs_f=9500.0, hs_g=1.5,
        thr=-24.0, ratio=3.0, att=10.0, rel=160.0, gain=3.5, comp_thr=0.07, makeup=1.28,
        deess="deesser=i=0.26:m=0.40:f=0.50:s=o", lufs=-14.0, lra=6.0,
    ),
    "warm_broadcast": dict(
        hp=75.0, ls_f=165.0, ls_g=2.0, mid_f=280.0, mid_g=-2.2, mid_q=1.2,
        pres_f=3100.0, pres_g=1.8, pres_q=1.0, hs_f=9500.0, hs_g=1.2,
        thr=-20.0, ratio=2.8, att=12.0, rel=160.0, gain=2.5, comp_thr=0.09, makeup=1.24,
        deess="deesser=i=0.24:m=0.38:f=0.50:s=o", lufs=-14.0, lra=6.0,
    ),
}


def compute_adaptive_voice_profile(
    ref_f0,
    base_temp,
    base_exag,
    base_cfg,
    requested_preset,
    explicit_temp=False,
    explicit_exag=False,
    explicit_cfg=False,
):
    """
    Tailors mastering EQ, Chatterbox delivery knobs, and pitch-buzz thresholds to the
    selected speaker's vocal register (deep baritone, mid male, or soft female) while
    honoring explicit user overrides.
    """
    preset = requested_preset if requested_preset in MASTER_EQ_PROFILES else "intimate_2am"
    temp = base_temp
    exag = base_exag
    cfg = base_cfg
    buzz_floor_hz = 70.0
    jit_cap_st = 0.55
    sub_buzz_grace = 0.08

    if ref_f0 and ref_f0 > 0:
        if ref_f0 < 128.0:
            if requested_preset == "intimate_2am":
                preset = "intimate_2am_baritone"
            elif requested_preset == "natural_story":
                preset = "warm_baritone"
            if not explicit_temp:
                temp = 0.44
            if not explicit_exag:
                exag = 0.21
            if not explicit_cfg:
                cfg = 0.25
            buzz_floor_hz = max(52.0, min(70.0, ref_f0 * 0.62))
            jit_cap_st = 0.68
            sub_buzz_grace = 0.12
        elif ref_f0 < 162.0:
            if requested_preset == "intimate_2am":
                preset = "intimate_2am_mid"
            elif requested_preset == "natural_story":
                preset = "natural_mid"
            if not explicit_temp:
                temp = 0.45
            if not explicit_exag:
                exag = 0.22
            if not explicit_cfg:
                cfg = 0.25
            buzz_floor_hz = 70.0
            jit_cap_st = 0.60
            sub_buzz_grace = 0.09
        else:
            if requested_preset == "intimate_2am":
                if not explicit_temp:
                    temp = 0.45
                if not explicit_exag:
                    exag = 0.22
                if not explicit_cfg:
                    cfg = 0.25

    return dict(
        preset=preset,
        temp=temp,
        exag=exag,
        cfg=cfg,
        buzz_floor_hz=buzz_floor_hz,
        jit_cap_st=jit_cap_st,
        sub_buzz_grace=sub_buzz_grace,
    )


def apply_pedalboard_mastering(in_wav, out_wav, preset="natural_story", room_amount=0.0):
    """
    Runs Spotify Pedalboard C++ studio DSP at 44.1 kHz from MASTER_EQ_PROFILES.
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

        cfg = MASTER_EQ_PROFILES.get(preset, MASTER_EQ_PROFILES["natural_story"])
        plugins = [
            HighpassFilter(cutoff_frequency_hz=cfg["hp"]),
            LowShelfFilter(cutoff_frequency_hz=cfg["ls_f"], gain_db=cfg["ls_g"], q=0.707),
            PeakFilter(cutoff_frequency_hz=cfg["mid_f"], gain_db=cfg["mid_g"], q=cfg["mid_q"]),
            PeakFilter(cutoff_frequency_hz=cfg["pres_f"], gain_db=cfg["pres_g"], q=cfg["pres_q"]),
            HighShelfFilter(cutoff_frequency_hz=cfg["hs_f"], gain_db=cfg["hs_g"], q=0.707),
            Compressor(threshold_db=cfg["thr"], ratio=cfg["ratio"], attack_ms=cfg["att"], release_ms=cfg["rel"]),
            Gain(gain_db=cfg["gain"]),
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

def _add_unique_ref(seen, out, path):
    norm = os.path.normpath(path).replace("\\", "/")
    base = os.path.basename(norm).lower()
    if (
        norm in seen
        or base in GENERATED_REF_BASENAMES
        or not os.path.isfile(norm)
        or os.path.getsize(norm) <= 5000
    ):
        return
    seen.add(norm)
    out.append(norm)


def discover_reference_candidates(include_legacy=False):
    """Discovers candidate voice references in root and voices/ folders deterministically."""
    seen = set()
    out = []

    for candidate in REFERENCE_CANDIDATES:
        _add_unique_ref(seen, out, candidate)

    # Support additional root/audio numbered or named voice_ref_* files without legacy "- Copy" junk
    root_variants = []
    for base_dir in (".", "audio"):
        if os.path.isdir(base_dir):
            for fname in sorted(os.listdir(base_dir), key=str.lower):
                low = fname.lower()
                if (
                    low.startswith("voice_ref")
                    and low.endswith(VOICE_EXTENSIONS)
                    and " - copy" not in low
                ):
                    path = fname if base_dir == "." else os.path.join(base_dir, fname)
                    root_variants.append(path)
    for path in root_variants:
        _add_unique_ref(seen, out, path)

    # Scan dedicated multi-voice folders sorted predictably by filename
    for folder in VOICE_POOL_DIRS:
        if os.path.isdir(folder):
            for fname in sorted(os.listdir(folder), key=str.lower):
                if fname.lower().endswith(VOICE_EXTENSIONS):
                    _add_unique_ref(seen, out, os.path.join(folder, fname))

    if include_legacy or not out:
        for candidate in LEGACY_REFERENCE_CANDIDATES:
            _add_unique_ref(seen, out, candidate)

    return out


def validate_reference_audio(path):
    """Verifies candidate clip is readable audio >= 5.5s with non-silent speech energy."""
    if not os.path.isfile(path) or os.path.getsize(path) <= 5000:
        return False, "file missing or too small"

    try:
        probe = subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "a:0",
                "-show_entries", "stream=codec_type",
                "-show_entries", "format=duration",
                "-of", "json", path,
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if probe.returncode != 0:
            return False, "unreadable audio stream"
        meta = json.loads(probe.stdout or "{}")
        streams = meta.get("streams") or []
        if not streams:
            return False, "no audio stream found"
        dur = float((meta.get("format") or {}).get("duration") or 0.0)
        if dur < 5.5:
            return False, f"duration {dur:.2f}s < 5.50s minimum"
    except Exception as e:
        return False, f"ffprobe failed ({e})"

    mean_vol = None
    max_vol = None
    try:
        vol = subprocess.run(
            [
                "ffmpeg", "-v", "info", "-t", "25", "-i", path,
                "-af", "volumedetect", "-f", "null", "-",
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        stderr = vol.stderr or ""
        m_mean = re.search(r"mean_volume:\s*([-\d.]+)\s*dB", stderr)
        m_max = re.search(r"max_volume:\s*([-\d.]+)\s*dB", stderr)
        if m_mean:
            mean_vol = float(m_mean.group(1))
        if m_max:
            max_vol = float(m_max.group(1))
        if max_vol is not None and max_vol <= -32.0:
            return False, f"peak too low ({max_vol:.1f} dB)"
        if mean_vol is not None and mean_vol <= -52.0:
            return False, f"mean volume too silent ({mean_vol:.1f} dB)"
    except Exception:
        pass

    info = f"{dur:.1f}s"
    if mean_vol is not None:
        info += f", mean {mean_vol:.1f} dB"
    return True, info


WHISPER_EXCLUDED_TOKENS = ("coach", "fm_male", "ruth_golding", "bright")
WHISPER_PREFERRED_ORDER = (
    "voice_06_meditations_gentle_male.wav",
    "voice_07_mark_smith_velvet_male.wav",
    "voice_02_david_clarke_british_male.wav",
    "voice_ref.wav",
)


def list_valid_reference_files():
    """Returns validated voice reference files; filters/orders calm whisper voices when using whisper presets."""
    candidates = discover_reference_candidates(include_legacy=False)
    valid = []
    for path in candidates:
        ok, info = validate_reference_audio(path)
        if ok:
            valid.append(path)
        else:
            print(f"WARNING: Skipping invalid voice reference '{path}': {info}")

    if valid and not VOICE_REFERENCE_FILE and PEDALBOARD_PRESET in ("intimate_2am", "calm_whisper", "whisper_intimate"):
        calm_only = [
            p for p in valid
            if not any(tok in os.path.basename(p).lower() for tok in WHISPER_EXCLUDED_TOKENS)
            and os.path.basename(p).lower() != "voice_ref.wav"
        ]
        if calm_only:
            order_map = {name: idx for idx, name in enumerate(WHISPER_PREFERRED_ORDER)}
            calm_only.sort(key=lambda p: (order_map.get(os.path.basename(p).lower(), 99), p.lower()))
            return calm_only
    return valid


def _match_explicit_reference(explicit, valid_paths):
    target = explicit.strip().replace("\\", "/")
    target_low = target.lower()
    if not target_low:
        return None
    for p in valid_paths:
        if p.lower() == target_low:
            return p
    for p in valid_paths:
        base = os.path.basename(p).lower()
        stem = os.path.splitext(base)[0]
        if target_low in (base, stem):
            return p
    partial = [p for p in valid_paths if target_low in p.lower()]
    return partial[0] if len(partial) == 1 else None


def select_reference_from_pool(
    valid_paths,
    selection_mode=None,
    explicit_ref=None,
    run_number=None,
    run_id=None,
    payload_obj=None,
):
    """Selects exactly one validated voice reference for the current video."""
    p_obj = payload if payload_obj is None else payload_obj
    explicit = (
        explicit_ref
        if explicit_ref is not None
        else (
            VOICE_REFERENCE_FILE
            or str(
                p_obj.get("voice")
                or p_obj.get("voice_ref")
                or p_obj.get("voice_reference_file")
                or ""
            ).strip()
        )
    )
    if explicit:
        matched = _match_explicit_reference(explicit, valid_paths)
        if matched:
            return matched
        return None

    if not valid_paths:
        return None
    if len(valid_paths) == 1:
        return valid_paths[0]

    mode = (selection_mode or VOICE_SELECTION_MODE or "rotate").strip().lower()
    if mode == "first":
        return valid_paths[0]

    r_id = run_id if run_id is not None else os.environ.get("GITHUB_RUN_ID", "").strip()
    r_row = str(p_obj.get("row_id") or "").strip()
    if mode == "random":
        if r_id:
            rng = random.Random(f"{r_id}-{r_row or row_id}")
            return rng.choice(valid_paths)
        return random.SystemRandom().choice(valid_paths)

    r_num = (
        str(run_number).strip()
        if run_number is not None
        else os.environ.get("GITHUB_RUN_NUMBER", "").strip()
    )
    if r_num.isdigit() and int(r_num) >= 1:
        seq = int(r_num)
    elif r_row.isdigit() and int(r_row) >= 1:
        seq = int(r_row)
    else:
        seq = 1
    return valid_paths[(seq - 1) % len(valid_paths)]


def find_reference_file():
    explicit = (
        VOICE_REFERENCE_FILE
        or str(
            payload.get("voice")
            or payload.get("voice_ref")
            or payload.get("voice_reference_file")
            or ""
        ).strip()
    )
    if explicit:
        norm_explicit = os.path.normpath(explicit).replace("\\", "/")
        if os.path.isfile(norm_explicit) and os.path.getsize(norm_explicit) > 5000:
            ok, info = validate_reference_audio(norm_explicit)
            if ok:
                print(f"Using explicit voice reference: {norm_explicit} ({info})")
                return norm_explicit
            print(f"ERROR: Explicit voice reference '{norm_explicit}' invalid: {info}")
            return None

    valid_paths = list_valid_reference_files()
    chosen = select_reference_from_pool(valid_paths, explicit_ref=explicit or None)
    if explicit and not chosen:
        print(f"ERROR: Requested voice reference '{explicit}' was not found in valid pool: {valid_paths}")
        return None

    if len(valid_paths) > 1 and chosen:
        print(
            f"Voice pool ({len(valid_paths)} valid, mode={VOICE_SELECTION_MODE}): "
            f"{valid_paths} -> selected '{chosen}'"
        )
    elif chosen:
        print(f"Voice reference found: {chosen}")
    return chosen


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
                    "-vn", "-ss", "0", "-t", "40", "-af", "anull",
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
    """Fast in-memory median F0 estimator covering baritone through expressive female F0 (50-350 Hz)."""
    try:
        import librosa
        w = (
            librosa.resample(wav.astype(np.float32), orig_sr=sr, target_sr=16000)
            if sr != 16000
            else wav.astype(np.float32)
        )
        f0 = librosa.yin(w, fmin=50, fmax=350, sr=16000, frame_length=2048, hop_length=256)
        rms = librosa.feature.rms(y=w, frame_length=2048, hop_length=256)[0]
        n = min(len(f0), len(rms))
        if not n:
            return None
        f0, rms = f0[:n], rms[:n]
        ok = (rms > 0.12 * rms.max()) & (f0 > 52) & (f0 < 340)
        return float(np.median(f0[ok])) if int(ok.sum()) >= 8 else None
    except Exception:
        return None


def pitch_variation(wav, sr):
    """Secondary pitch-contour spread estimator (supports 50-350 Hz F0)."""
    try:
        import librosa
        w = (
            librosa.resample(
                wav.astype(np.float32), orig_sr=sr, target_sr=16000
            )
            if sr != 16000
            else wav.astype(np.float32)
        )
        f0 = librosa.yin(w, fmin=50, fmax=350, sr=16000, frame_length=2048, hop_length=256)
        rms = librosa.feature.rms(y=w, frame_length=2048, hop_length=256)[0]
        n = min(len(f0), len(rms))
        f0, rms = f0[:n], rms[:n]
        if not n:
            return 0.0
        ok = (rms > 0.1 * rms.max()) & (f0 > 52) & (f0 < 340)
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


def frame_pitch_jitter(wav, sr, buzz_floor_hz=70.0):
    """
    Measures frame-to-frame F0 jitter (semitones) and sub-floor gravelly buzz ratio.
    Lower values indicate smoother, less robotic/metallic speech synthesis.
    """
    try:
        import librosa
        w = (
            librosa.resample(wav.astype(np.float32), orig_sr=sr, target_sr=16000)
            if sr != 16000
            else wav.astype(np.float32)
        )
        f0 = librosa.yin(w, fmin=50, fmax=350, sr=16000, frame_length=2048, hop_length=256)
        rms = librosa.feature.rms(y=w, frame_length=2048, hop_length=256)[0]
        n = min(len(f0), len(rms))
        if n < 4:
            return 0.0, 0.0
        f0, rms = f0[:n], rms[:n]
        ok = (rms > 0.12 * rms.max()) & (f0 > 52) & (f0 < 340)
        if int(ok.sum()) < 8:
            return 0.0, 0.0
        pair_ok = ok[:-1] & ok[1:]
        if not np.any(pair_ok):
            return 0.0, float((f0[ok] < buzz_floor_hz).mean())
        steps = np.abs(12.0 * np.log2(f0[1:][pair_ok] / f0[:-1][pair_ok]))
        steps = steps[steps < 5.0]
        mean_jitter = float(np.mean(steps)) if len(steps) else 0.0
        sub_buzz = float((f0[ok] < buzz_floor_hz).mean())
        return mean_jitter, sub_buzz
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


def find_clause_split_offset(wav_np, sr, target_ratio=0.50):
    """
    Finds the quietest RMS energy valley (breath/comma pause) near `target_ratio`
    inside a spoken stanza clip so two-beat captions flip smoothly on natural phrasing.
    """
    audio = np.asarray(wav_np, dtype=np.float32)
    dur = len(audio) / float(sr)
    if dur < 1.3 or len(audio) < int(sr * 0.8):
        return None
    win = max(64, int(sr * 0.025))
    hop = max(32, int(sr * 0.010))
    if len(audio) <= win + hop:
        return None

    low_t = max(0.28, target_ratio - 0.17) * dur
    high_t = min(0.76, target_ratio + 0.17) * dur
    start_idx = max(0, int(low_t * sr))
    end_idx = min(len(audio) - win, int(high_t * sr))
    if end_idx <= start_idx + hop:
        return None

    best_pos = None
    best_rms = float("inf")
    for idx in range(start_idx, end_idx, hop):
        seg = audio[idx: idx + win]
        rms = float(np.sqrt(np.mean(seg * seg) + 1e-12))
        if rms < best_rms:
            best_rms = rms
            best_pos = idx + win // 2
    return round(best_pos / float(sr), 3) if best_pos is not None else None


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
    Applies a clamped, formant-preserving pitch nudge only when global generated median F0
    drifts >= 0.95 semitones from the reference voice (avoids double Rubberband blurring on minor shifts).
    """
    if PITCH_MATCH_STRENGTH <= 0 or not f_ref or not f_gen or f_ref <= 0 or f_gen <= 0:
        return in_wav

    semitones_diff = float(12.0 * np.log2(f_ref / f_gen))
    if abs(semitones_diff) < 0.95:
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


# ============================================================================
# 13. MAIN CHATTERBOX STANDARD VOICE GENERATOR + SPOTIFY PEDALBOARD MASTERING
# ============================================================================

def _record_stanza_split(splits_out, raw_stanza_text, wav_np, sr):
    """Detects and appends the breath/comma split timestamp (or None) for a stanza."""
    if not raw_stanza_text:
        splits_out.append(None)
        return
    beats = split_stanza_subbeats(raw_stanza_text, max_chars=48)
    if len(beats) == 2:
        splits_out.append(find_clause_split_offset(wav_np, sr, target_ratio=beats[0][1]))
    else:
        splits_out.append(None)


KOKORO_MODEL_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx"
KOKORO_VOICES_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin"


def ensure_kokoro_models():
    """Resolves or downloads Kokoro-82M ONNX and voices-v1.0.bin into ~/.cache/kokoro_lavasr."""
    cache_dir = os.path.expanduser("~/.cache/kokoro_lavasr")
    search_dirs = [
        ".",
        "models",
        os.path.join("..", "kokoro-lavasr-lab"),
        r"G:\antigravitiy\kokoro-lavasr-lab",
        cache_dir,
    ]
    model_path = None
    voices_path = None
    for d in search_dirs:
        mp = os.path.join(d, "kokoro-v1.0.onnx")
        vp = os.path.join(d, "voices-v1.0.bin")
        if model_path is None and os.path.isfile(mp) and os.path.getsize(mp) > 50_000_000:
            model_path = mp
        if voices_path is None and os.path.isfile(vp) and os.path.getsize(vp) > 1_000_000:
            voices_path = vp

    os.makedirs(cache_dir, exist_ok=True)
    for url, cur_path, name, min_sz in [
        (KOKORO_MODEL_URL, model_path, "kokoro-v1.0.onnx", 50_000_000),
        (KOKORO_VOICES_URL, voices_path, "voices-v1.0.bin", 1_000_000),
    ]:
        if cur_path is not None:
            continue
        dst = os.path.join(cache_dir, name)
        if not (os.path.isfile(dst) and os.path.getsize(dst) > min_sz):
            print(f"Downloading Kokoro asset '{name}'...")
            with requests.get(url, stream=True, timeout=300) as r:
                r.raise_for_status()
                tmp_dst = dst + ".part"
                with open(tmp_dst, "wb") as f:
                    for chunk in r.iter_content(chunk_size=1024 * 1024):
                        if chunk:
                            f.write(chunk)
                os.replace(tmp_dst, dst)
        if name == "kokoro-v1.0.onnx":
            model_path = dst
        else:
            voices_path = dst
    return model_path, voices_path


def parse_kokoro_blend_spec(spec, kokoro):
    """Parses 'af_nicole:0.65,am_onyx:0.45' and returns normalized Kokoro voice tensor."""
    available = set(kokoro.get_voices())
    parts = [p.strip() for p in re.split(r"[,+]", spec or "") if p.strip()]
    entries = []
    for part in parts:
        if ":" in part:
            name, w = part.split(":", 1)
            entries.append((name.strip(), float(w.strip())))
        else:
            entries.append((part.strip(), 1.0))
    if not entries:
        entries = [("af_nicole", 0.65), ("am_onyx", 0.45)]
    for name, w in entries:
        if name not in available:
            raise ValueError(f"Unknown Kokoro voice '{name}'.")
        if w < 0:
            raise ValueError(f"Negative weight for Kokoro voice '{name}'.")
    total_w = sum(w for _, w in entries)
    if total_w <= 0:
        raise ValueError("Kokoro blend weights must sum > 0.")

    blended = np.zeros_like(kokoro.get_voice_style(entries[0][0]), dtype=np.float32)
    desc = []
    for name, w in entries:
        frac = w / total_w
        blended += kokoro.get_voice_style(name).astype(np.float32) * frac
        desc.append(f"{name}={frac:.2f}")
    return blended, " + ".join(desc)


def apply_rubberband_pitch_tempo_samples(wav_np, sr, pitch_st=0.0, tempo=1.0):
    """Applies Rubberband pitch shift (semitones) and pitch-preserved tempo shift cleanly."""
    if abs(pitch_st) <= 0.01 and abs(tempo - 1.0) <= 0.01:
        return np.asarray(wav_np, dtype=np.float32)
    pitch_ratio = 2.0 ** (float(pitch_st) / 12.0)
    clamped_tempo = max(0.5, min(2.0, float(tempo)))
    af = f"rubberband=tempo={clamped_tempo:.5f}:pitch={pitch_ratio:.5f}"
    sf.write("_rb_in.wav", np.asarray(wav_np, dtype=np.float32), int(sr), subtype="FLOAT")
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-i", "_rb_in.wav", "-af", af, "-ar", str(int(sr)), "-ac", "1", "-c:a", "pcm_f32le", "_rb_out.wav"],
            check=True,
            capture_output=True,
        )
        out, _ = sf.read("_rb_out.wav", dtype="float32")
        if out.ndim > 1:
            out = out.mean(axis=1)
        return np.asarray(out, dtype=np.float32)
    except Exception as e:
        err_detail = ""
        if hasattr(e, "stderr") and e.stderr:
            err_detail = f" | {e.stderr.decode(errors='ignore').strip()[:200]}"
        print(f"Rubberband pitch/tempo fallback ({e}{err_detail}); adjusting tempo cleanly.")
        return adjust_speed(wav_np, sr, clamped_tempo)


def _find_lavasr_onnx_dir():
    """Finds local/cached directory holding LavaSR ONNX backbone+spec_head+config."""
    search_dirs = [
        ".",
        "lavasr_models",
        "models",
        os.path.join("..", "kokoro-lavasr-lab"),
        r"G:\antigravitiy\kokoro-lavasr-lab",
        os.path.expanduser("~/.cache/kokoro_lavasr"),
    ]
    for d in search_dirs:
        if (
            os.path.isfile(os.path.join(d, "enhancer_backbone.onnx"))
            and os.path.isfile(os.path.join(d, "enhancer_spec_head.onnx"))
            and os.path.isfile(os.path.join(d, "config.yaml"))
        ):
            return d
    return None


def _get_lavasr_enhancer():
    """Loads LavaSR-ONNX if weights exist locally, else PyTorch LavaEnhance2 ('YatharthS/LavaSR')."""
    onnx_dir = _find_lavasr_onnx_dir()
    if onnx_dir is not None:
        try:
            from lavasr_core import FastLRMerge, LavaSR as LavaSRONNX, _resample_poly_1d

            lava = LavaSRONNX(
                config=os.path.join(onnx_dir, "config.yaml"),
                denoiser_onnx=(
                    os.path.join(onnx_dir, "denoiser_core_legacy_fixed63.onnx")
                    if os.path.isfile(os.path.join(onnx_dir, "denoiser_core_legacy_fixed63.onnx"))
                    else "denoiser_core_legacy_fixed63.onnx"
                ),
                enhancer_backbone_onnx=os.path.join(onnx_dir, "enhancer_backbone.onnx"),
                enhancer_spec_head_onnx=os.path.join(onnx_dir, "enhancer_spec_head.onnx"),
                ort_providers=["CPUExecutionProvider"],
                ort_intra_op_num_threads=LAVASR_INTRA_THREADS,
                ort_inter_op_num_threads=LAVASR_INTER_THREADS,
            )

            def _run_onnx(wav_np, sr_in):
                if LAVASR_KEEP_24K and not LAVASR_DENOISE:
                    lava.enhancer.merge = FastLRMerge(
                        sample_rate=48000, cutoff=LAVASR_CUTOFF, transition_bins=LAVASR_TRANSITION_BINS
                    )
                    wav_48k = _resample_poly_1d(np.asarray(wav_np, dtype=np.float32), int(sr_in), 48000)[None, :]
                    return lava.enhancer.infer(wav_48k).squeeze().astype(np.float32), 48000
                lava.enhancer.merge = FastLRMerge(
                    sample_rate=48000, cutoff=LAVASR_CUTOFF, transition_bins=LAVASR_TRANSITION_BINS
                )
                sf.write("_lava_in_16k.wav", np.asarray(wav_np, dtype=np.float32), int(sr_in))
                w16 = lava.load_audio("_lava_in_16k.wav")
                return lava.enhance(w16, apply_denoise=LAVASR_DENOISE), 48000

            print(f"Loaded LavaSR-ONNX from '{onnx_dir}' (keep_24k={LAVASR_KEEP_24K}, cutoff={LAVASR_CUTOFF} Hz, bins={LAVASR_TRANSITION_BINS}).")
            return _run_onnx, "onnx"
        except Exception as e_onnx:
            print(f"LavaSR-ONNX init warning ({e_onnx}); trying PyTorch LavaSR...")

    try:
        import torch
        import torchaudio
        from LavaSR.model import LavaEnhance2
        from LavaSR.enhancer.linkwitz_merge import FastLRMerge as TorchLRMerge

        dev = "cuda" if torch.cuda.is_available() else "cpu"
        model = LavaEnhance2("YatharthS/LavaSR", dev)

        def _run_torch(wav_np, sr_in):
            arr = np.asarray(wav_np, dtype=np.float32).ravel()
            if LAVASR_KEEP_24K and not LAVASR_DENOISE:
                # LavaEnhance2.load_audio always forces 16 kHz internally; bypass it so 24 kHz resamples cleanly 24k -> 48k.
                wav_t = torch.from_numpy(arr).to(model.device).unsqueeze(0)
                model.bwe_model.lr_refiner = TorchLRMerge(
                    sample_rate=48000,
                    cutoff=LAVASR_CUTOFF,
                    transition_bins=LAVASR_TRANSITION_BINS,
                    device=model.device,
                )
                wav_48k = wav_t if int(sr_in) == 48000 else torchaudio.functional.resample(wav_t, int(sr_in), 48000)
                out = model.bwe_model.infer(wav_48k).reshape(-1)
            else:
                sf.write("_lava_torch_in.wav", arr, int(sr_in))
                wav_in, _ = model.load_audio("_lava_torch_in.wav", input_sr=16000, cutoff=LAVASR_CUTOFF)
                model.bwe_model.lr_refiner = TorchLRMerge(
                    sample_rate=48000,
                    cutoff=LAVASR_CUTOFF,
                    transition_bins=LAVASR_TRANSITION_BINS,
                    device=model.device,
                )
                out = model.enhance(wav_in, denoise=LAVASR_DENOISE, batch=(len(arr) / float(sr_in) > 8.0))
            return out.detach().cpu().numpy().squeeze().astype(np.float32), 48000

        print(f"Loaded PyTorch LavaSR ('YatharthS/LavaSR', keep_24k={LAVASR_KEEP_24K}, cutoff={LAVASR_CUTOFF} Hz).")
        return _run_torch, "pytorch"
    except Exception as e_pt:
        print(f"WARNING: LavaSR unavailable ({e_pt}); resampling cleanly to 48000 Hz.")
        return None, "resample"


def generate_kokoro_voiceover(phrase_stanzas, phrases):
    """
    Synthesizes per-stanza blended Kokoro-82M speech, restores 48 kHz via LavaSR,
    applies Rubberband pitch/tempo (-1 st, 1.05x default), and tracks exact timestamps.
    """
    from kokoro_onnx import Kokoro

    global LAST_STANZA_SPLIT_OFFSETS
    LAST_STANZA_SPLIT_OFFSETS = []
    model_p, voices_p = ensure_kokoro_models()
    kokoro = Kokoro(model_p, voices_p)
    blended_style, blend_desc = parse_kokoro_blend_spec(KOKORO_BLEND, kokoro)
    print(
        f"Kokoro Studio engine -> blend: {blend_desc} | lang={KOKORO_LANG} | "
        f"speed={KOKORO_SPEED:.2f}x | pause={KOKORO_SENTENCE_PAUSE:.2f}s | clause={KOKORO_CLAUSE_PAUSE:.2f}s | "
        f"pitch={VOICE_PITCH_SEMITONES:+.1f}st | tempo={VOICE_TEMPO:.2f}x"
    )

    lava_runner, lava_backend = _get_lavasr_enhancer() if USE_LAVASR else (None, "off")
    target_sr = 48000 if USE_LAVASR else 24000
    segments = []
    cumulative_samples = 0
    sentence_start_times = []
    sentence_end_times = []
    total_phrases = len(phrases)

    for i, phrase in enumerate(phrases):
        sent_start_sec = round(VO_START_DELAY + (cumulative_samples / float(target_sr)), 2)
        sentence_start_times.append(sent_start_sec)
        print(f"\nGenerating Kokoro stanza {i + 1}/{total_phrases} | Start={sent_start_sec:.2f}s | {phrase}")

        samples_24k, sr_k = kokoro.create(
            text=phrase,
            voice=blended_style,
            speed=KOKORO_SPEED,
            lang=KOKORO_LANG,
            is_phonemes=False,
            trim=KOKORO_TRIM,
            sentence_pause=KOKORO_SENTENCE_PAUSE,
            clause_pause=KOKORO_CLAUSE_PAUSE,
            continuous=False,
        )
        wav_np = np.asarray(samples_24k, dtype=np.float32).ravel()
        if USE_LAVASR:
            if lava_runner is not None:
                wav_np, out_sr = lava_runner(wav_np, sr_k)
            else:
                out_sr = 48000
                sf.write("_rs_in.wav", wav_np, int(sr_k), subtype="FLOAT")
                subprocess.run(
                    ["ffmpeg", "-y", "-i", "_rs_in.wav", "-ar", "48000", "-ac", "1", "-c:a", "pcm_f32le", "_rs_out.wav"],
                    check=True, capture_output=True,
                )
                wav_np, _ = sf.read("_rs_out.wav", dtype="float32")
            target_sr = out_sr
        else:
            target_sr = int(sr_k)

        wav_np = apply_rubberband_pitch_tempo_samples(
            wav_np, target_sr, pitch_st=VOICE_PITCH_SEMITONES, tempo=VOICE_TEMPO
        )
        wav_np = apply_edge_fade(wav_np, sr=target_sr, fade_ms=20)

        stanza_raw = phrase_stanzas[i] if phrase_stanzas and i < len(phrase_stanzas) else phrase
        _record_stanza_split(LAST_STANZA_SPLIT_OFFSETS, stanza_raw, wav_np, target_sr)
        segments.append(wav_np)
        cumulative_samples += len(wav_np)
        sentence_end_times.append(round(VO_START_DELAY + (cumulative_samples / float(target_sr)), 2))

        if i < total_phrases - 1:
            next_is_final = (i + 1 == total_phrases - 1)
            pause_sec = FINAL_STANZA_PAUSE_SEC if next_is_final else STANZA_PAUSE_SEC
            pause_samples = np.zeros(int(round(target_sr * pause_sec)), dtype=np.float32)
            segments.append(pause_samples)
            cumulative_samples += len(pause_samples)

    segments.append(np.zeros(int(round(target_sr * 0.05)), dtype=np.float32))
    sf.write("voice_raw.wav", np.concatenate(segments), target_sr, subtype="FLOAT")
    print(f"Kokoro + LavaSR ({lava_backend}) voice synthesis completed @ {target_sr} Hz.")
    return sentence_start_times, sentence_end_times


def generate_edge_tts_voiceover(phrases, voice_name="en-US-AndrewMultilingualNeural", rate="-10%", pitch="-6Hz", raw_stanzas=None):
    """
    Generates crystal-clear, zero-vocoder-buzz speech via Microsoft Edge Neural voices,
    preserving stanza pauses and exact caption timestamps.
    Returns (sentence_start_times, sentence_end_times).
    """
    import edge_tts

    global LAST_STANZA_SPLIT_OFFSETS
    LAST_STANZA_SPLIT_OFFSETS = []
    sr = 24000
    segments = []
    cumulative_samples = 0
    sentence_start_times = []
    sentence_end_times = []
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
        stanza_raw = raw_stanzas[i] if raw_stanzas and i < len(raw_stanzas) else phrase
        _record_stanza_split(LAST_STANZA_SPLIT_OFFSETS, stanza_raw, wav_np, sr)
        segments.append(wav_np)
        cumulative_samples += len(wav_np)
        sentence_end_times.append(round(VO_START_DELAY + (cumulative_samples / float(sr)), 2))

        if i < total_phrases - 1:
            next_is_final = (i + 1 == total_phrases - 1)
            pause_sec = FINAL_STANZA_PAUSE_SEC if next_is_final else STANZA_PAUSE_SEC
            pause_sec *= pause_rng.uniform(0.92, 1.08)
            pause_samples = np.zeros(int(sr * pause_sec), dtype=np.float32)
            segments.append(pause_samples)
            cumulative_samples += len(pause_samples)

    segments.append(np.zeros(int(sr * 0.45), dtype=np.float32))
    sf.write("voice_raw.wav", np.concatenate(segments), sr)
    return sentence_start_times, sentence_end_times


def generate_chatterbox_voiceover(text):
    global LAST_STANZA_SPLIT_OFFSETS
    LAST_STANZA_SPLIT_OFFSETS = []
    ensure_assets()
    raw_stanzas = split_stanzas(text)
    paired = [
        (s, prepare_tts_text(join_stanza_lines_for_tts(s)))
        for s in raw_stanzas
    ]
    paired = [(s, p) for s, p in paired if p]
    if paired:
        phrase_stanzas = [s for s, _ in paired]
        phrases = [p for _, p in paired]
    else:
        phrase_stanzas = [
            "Peace comes from within.",
            "Do not seek it without."
        ]
        phrases = list(phrase_stanzas)

    if USE_DEFAULT_VOICE and VOICE_MODEL != "standard":
        raise ValueError(
            "USE_DEFAULT_VOICE=1 requires VOICE_MODEL=standard "
            "(Chatterbox Turbo has no built-in default voice)."
        )

    sentence_start_times = []
    sentence_end_times = []
    raw_generated = False
    similarities = []
    ref_f0 = None
    ref_var = None
    cond_clip = None
    analysis_clip = None

    if VOICE_ENGINE == "kokoro":
        sentence_start_times, sentence_end_times = generate_kokoro_voiceover(
            phrase_stanzas, phrases
        )
        raw_generated = (
            os.path.exists("voice_raw.wav") and os.path.getsize("voice_raw.wav") > 2000
        )
    elif VOICE_ENGINE in ("edge_andrew", "edge_ryan"):
        voice_name = (
            "en-US-AndrewMultilingualNeural"
            if VOICE_ENGINE == "edge_andrew"
            else "en-GB-RyanNeural"
        )
        pitch_arg = "-6Hz" if VOICE_ENGINE == "edge_andrew" else "-8Hz"
        sentence_start_times, sentence_end_times = generate_edge_tts_voiceover(
            phrases, voice_name=voice_name, rate="-10%", pitch=pitch_arg, raw_stanzas=phrase_stanzas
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
            voice_prof = compute_adaptive_voice_profile(
                None,
                VOICE_TEMPERATURE,
                VOICE_EXAGGERATION,
                VOICE_CFG_WEIGHT,
                PEDALBOARD_PRESET,
                explicit_temp=_EXPLICIT_VOICE_TEMP,
                explicit_exag=_EXPLICIT_VOICE_EXAG,
                explicit_cfg=_EXPLICIT_VOICE_CFG,
            )

            if cond_clip and os.path.exists(cond_clip):
                if analysis_clip and os.path.exists(analysis_clip):
                    ref_audio, ref_sr = sf.read(analysis_clip, dtype="float32")
                    if ref_audio.ndim > 1:
                        ref_audio = ref_audio.mean(axis=1)
                    ref_f0 = median_pitch_hz(analysis_clip)
                    ref_var = pitch_variation(ref_audio, ref_sr)
                    if ref_f0:
                        print(f"Reference vocal profile: median_f0={ref_f0:.1f} Hz, pitch_var={ref_var:.3f}")
                        voice_prof = compute_adaptive_voice_profile(
                            ref_f0,
                            VOICE_TEMPERATURE,
                            VOICE_EXAGGERATION,
                            VOICE_CFG_WEIGHT,
                            PEDALBOARD_PRESET,
                            explicit_temp=_EXPLICIT_VOICE_TEMP,
                            explicit_exag=_EXPLICIT_VOICE_EXAG,
                            explicit_cfg=_EXPLICIT_VOICE_CFG,
                        )
                        print(
                            f"Adaptive voice profile -> preset={voice_prof['preset']}, "
                            f"temp={voice_prof['temp']:.2f}, exag={voice_prof['exag']:.2f}, "
                            f"cfg={voice_prof['cfg']:.2f}, buzz_floor={voice_prof['buzz_floor_hz']:.1f} Hz"
                        )
                print("Preparing reference speaker conditionals...")
                if use_standard:
                    tts_model.prepare_conditionals(
                        cond_clip, exaggeration=voice_prof["exag"]
                    )
                else:
                    try:
                        tts_model.prepare_conditionals(cond_clip, norm_loudness=True)
                    except RuntimeError:
                        tts_model.prepare_conditionals(cond_clip, norm_loudness=False)
                ref_emb = load_reference_embedding(tts_model, cond_clip)
            else:
                print("Using Chatterbox Standard built-in default voice (1 take per stanza; no reference clip).")

            if use_standard:
                gen_kwargs = dict(
                    temperature=voice_prof["temp"],
                    repetition_penalty=1.20,
                    min_p=0.05,
                    top_p=1.0,
                    exaggeration=voice_prof["exag"],
                    cfg_weight=voice_prof["cfg"]
                )
            else:
                gen_kwargs = dict(
                    temperature=voice_prof["temp"],
                    repetition_penalty=1.18,
                    top_p=0.95
                )

            try:
                import torch
            except Exception:
                torch = None

            segments = []
            cumulative_samples = 0
            total_phrases = len(phrases)
            pause_rng = random.Random(VOICE_SEED)

            for i, phrase in enumerate(phrases):
                sent_start_sec = round(
                    VO_START_DELAY + (cumulative_samples / float(sr)), 2
                )
                sentence_start_times.append(sent_start_sec)

                print(f"\nGenerating stanza {i + 1}/{total_phrases}")
                print(f"Start: {sent_start_sec:.2f}s")
                print(f"Text: {phrase}")

                n_takes = VOICE_CANDIDATES if ref_emb is not None else 1
                takes = []

                for c in range(n_takes):
                    if torch is not None:
                        torch.manual_seed(VOICE_SEED + i * 101 + c * 13)

                    wav_tensor = tts_model.generate(phrase, **gen_kwargs)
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
                    jitter, sub_buzz = (
                        frame_pitch_jitter(wav_np, sr, buzz_floor_hz=voice_prof["buzz_floor_hz"])
                        if n_takes > 1
                        else (0.0, 0.0)
                    )
                    tail_pen = trailing_pitch_spike(wav_np, sr, f0_take)
                    dur_take = len(wav_np) / float(sr)
                    expected_max_dur = max(3.6, len(phrase) * 0.145)
                    dur_pen = 0.04 if dur_take > expected_max_dur else 0.0
                    print(
                        f"Take {c + 1}/{n_takes}: "
                        f"similarity={score if score is None else round(score, 4)}, "
                        f"f0={f0_take if f0_take is None else round(f0_take, 1)} Hz, "
                        f"jitter={jitter:.2f}st, <{voice_prof['buzz_floor_hz']:.0f}Hz={sub_buzz*100:.0f}%, dur={dur_take:.2f}s"
                        f"{' [tail-spike]' if tail_pen > 0 else ''}"
                        f"{' [long-dur]' if dur_pen > 0 else ''}"
                    )
                    takes.append((wav_np, score, var, f0_take, tail_pen + dur_pen, jitter, sub_buzz))

                scored = [t for t in takes if t[1] is not None]
                if scored:
                    top = max(t[1] for t in scored)
                    close = [t for t in scored if t[1] >= top - 0.030]

                    def _take_rank(t):
                        _, sim, var_t, f0_t, glitch_pen, jit_t, buzz_t = t
                        rank = sim - glitch_pen
                        rank -= 0.08 * max(0.0, jit_t - voice_prof["jit_cap_st"])
                        rank -= 0.10 * max(0.0, buzz_t - voice_prof["sub_buzz_grace"])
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
                best_wav = apply_edge_fade(best_wav, sr=sr, fade_ms=25)
                _record_stanza_split(LAST_STANZA_SPLIT_OFFSETS, phrase_stanzas[i], best_wav, sr)
                segments.append(best_wav)
                cumulative_samples += len(best_wav)
                sentence_end_times.append(round(VO_START_DELAY + (cumulative_samples / float(sr)), 2))

                if i < total_phrases - 1:
                    next_is_final = (i + 1 == total_phrases - 1)
                    pause_sec = (
                        FINAL_STANZA_PAUSE_SEC if next_is_final else STANZA_PAUSE_SEC
                    )
                    pause_sec *= pause_rng.uniform(0.94, 1.06)
                    pause_samples = np.zeros(int(sr * pause_sec), dtype=np.float32)
                    segments.append(pause_samples)
                    cumulative_samples += len(pause_samples)

            segments.append(np.zeros(int(sr * 0.45), dtype=np.float32))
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
        sentence_end_times = []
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

        effective_preset = (
            voice_prof["preset"]
            if VOICE_ENGINE not in ("kokoro", "edge_andrew", "edge_ryan") and "voice_prof" in locals()
            else PEDALBOARD_PRESET
        )
        m_cfg = MASTER_EQ_PROFILES.get(effective_preset, MASTER_EQ_PROFILES["intimate_2am"])
        deesser_filter = m_cfg["deess"]
        loudnorm_filter = f"loudnorm=I={m_cfg['lufs']}:TP=-1.5:LRA={m_cfg['lra']}"
        master_sr = 48000 if (VOICE_ENGINE == "kokoro" and USE_LAVASR) else 44100

        pb_done = False
        if USE_PEDALBOARD:
            # Stage 1: Prepare float mono WAV at master sample rate (+ optional reference tone match) before Pedalboard
            pre_chain = [f"aformat=sample_rates={master_sr}:channel_layouts=mono"]
            if match_eq:
                pre_chain.append(match_eq)
            try:
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-i", raw_input,
                        "-af", ",".join(pre_chain),
                        "-ar", str(master_sr), "-ac", "1", "-c:a", "pcm_f32le",
                        "voice_44k.wav"
                    ],
                    check=True,
                    capture_output=True
                )
                # Stage 2: Spotify Pedalboard C++ studio EQ, compression, optional room, and limiter
                pb_done = apply_pedalboard_mastering(
                    "voice_44k.wav",
                    "voice_pb.wav",
                    preset=effective_preset,
                    room_amount=VOICE_ROOM,
                )
            except Exception as e_pre:
                print(f"Pedalboard pre-stage skipped: {e_pre}")

        if pb_done:
            # Stage 3: FFmpeg sibilance control -> dual-mono stereo -> EBU R128 loudness (stereo BEFORE loudnorm so mono-to-stereo doesn't add ~+3 dB)
            finish_chain = [
                deesser_filter,
                "pan=stereo|c0=c0|c1=c0",
                loudnorm_filter,
            ]
            try:
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-i", "voice_pb.wav",
                        "-af", ",".join(finish_chain),
                        "-ar", str(master_sr), "-ac", "2", "-c:a", "pcm_f32le", "voice.wav"
                    ],
                    check=True
                )
            except Exception as e_fin:
                print(f"Post-Pedalboard finishing fallback: {e_fin}")
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-i", "voice_pb.wav",
                        "-af", f"pan=stereo|c0=c0|c1=c0,{loudnorm_filter}",
                        "-ar", str(master_sr), "-ac", "2", "-c:a", "pcm_f32le", "voice.wav"
                    ],
                    check=True
                )
        else:
            # Pure FFmpeg fallback chain driven from MASTER_EQ_PROFILES
            chain = [
                f"aformat=sample_rates={master_sr}:channel_layouts=mono",
                f"highpass=f={m_cfg['hp']:.0f}",
                f"equalizer=f={m_cfg['ls_f']:.0f}:width_type=o:w=1.2:g={m_cfg['ls_g']:.1f}",
                f"equalizer=f={m_cfg['mid_f']:.0f}:width_type=o:w={m_cfg['mid_q']:.1f}:g={m_cfg['mid_g']:.1f}",
                f"equalizer=f={m_cfg['pres_f']:.0f}:width_type=o:w={m_cfg['pres_q']:.1f}:g={m_cfg['pres_g']:.1f}",
                f"treble=g={m_cfg['hs_g']:.1f}:f={m_cfg['hs_f']:.0f}",
            ]
            comp_filter = (
                f"acompressor=threshold={m_cfg['comp_thr']}:ratio={m_cfg['ratio']}:"
                f"attack={m_cfg['att']:.0f}:release={m_cfg['rel']:.0f}:makeup={m_cfg['makeup']}"
            )

            if match_eq:
                chain.append(match_eq)
            if VOICE_ROOM > 0:
                chain.append(
                    f"aecho=0.9:0.9:40|85:{VOICE_ROOM:.3f}|{VOICE_ROOM / 2:.3f}"
                )
            chain += [
                comp_filter,
                deesser_filter,
                "pan=stereo|c0=c0|c1=c0",
                loudnorm_filter,
            ]
            try:
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-i", raw_input,
                        "-af", ",".join(chain),
                        "-ar", str(master_sr), "-ac", "2", "-c:a", "pcm_f32le", "voice.wav"
                    ],
                    check=True
                )
            except Exception as e:
                print(f"Mastering fallback: {e}")
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-i", raw_input,
                        "-af", "pan=stereo|c0=c0|c1=c0,loudnorm=I=-16.0",
                        "-ar", str(master_sr), "-ac", "2", "-c:a", "pcm_f32le", "voice.wav"
                    ],
                    check=True
                )
    else:
        raise RuntimeError("No usable voiceover was generated.")

    voice_out_file = "voice.wav" if os.path.exists("voice.wav") else "voice.mp3"
    if len(sentence_start_times) != len(phrases):
        vo_dur = get_duration(voice_out_file)
        total_chars = max(sum(len(p) for p in phrases), 1)
        elapsed = 0.0
        sentence_start_times = []
        sentence_end_times = []
        for idx_p, p in enumerate(phrases):
            seg_dur = (len(p) / total_chars) * max(1.0, vo_dur - 0.5)
            sentence_start_times.append(round(VO_START_DELAY + elapsed, 2))
            sentence_end_times.append(
                round(VO_START_DELAY + elapsed + max(0.4, seg_dur - 0.30), 2)
            )
            elapsed += seg_dur

    return sentence_start_times, sentence_end_times, phrases


# ============================================================================
# 14. PER-LINE SCENE RESOLUTION (GOOGLE DRIVE + URL + DISTINCT PIXABAY FALLBACK)
# ============================================================================

VIDEO_EXTENSIONS = (".mp4", ".mov", ".mkv", ".webm", ".m4v")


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


def parse_requested_scene_names(payload_obj=None, search_kw=None):
    """
    Extracts exact per-line scene filenames from Sheet/payload inputs.
    Accepts `payload['scene_names']` (list or newline/comma string), `Scene_1..Scene_8`,
    or newline-separated `.mp4` filenames passed via legacy `search_keyword`.
    """
    p_obj = payload if payload_obj is None else payload_obj
    raw_scenes = p_obj.get("scene_names")
    out = []

    if isinstance(raw_scenes, list):
        for item in raw_scenes:
            s = str(item or "").strip().strip('"').strip("'")
            if s:
                out.append(s)
    elif isinstance(raw_scenes, str) and raw_scenes.strip():
        for part in re.split(r"[\r\n,;|]+", raw_scenes):
            s = part.strip().strip('"').strip("'")
            if s:
                out.append(s)

    if not out:
        for k in range(1, 21):
            v = str(p_obj.get(f"scene_{k}") or "").strip()
            if v:
                out.append(v)

    if not out:
        kw = str(search_kw if search_kw is not None else search_keyword or "").strip()
        lines = [ln.strip().strip('"').strip("'") for ln in re.split(r"[\r\n]+", kw) if ln.strip()]
        if lines and any(ln.lower().endswith(VIDEO_EXTENSIONS) for ln in lines):
            out = lines

    return out


def _is_valid_video_file(path):
    """Verifies local file is a real readable video (>15 KB, valid video stream, >0.3s)."""
    if not path or not os.path.isfile(path) or os.path.getsize(path) < 15_000:
        return False
    try:
        probe = subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=codec_type,width,height",
                "-show_entries", "format=duration",
                "-of", "json", path,
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if probe.returncode != 0:
            return False
        meta = json.loads(probe.stdout or "{}")
        streams = meta.get("streams") or []
        dur = float((meta.get("format") or {}).get("duration") or 0.0)
        return bool(streams) and dur > 0.30
    except Exception:
        return False


def _extract_drive_folder_id(raw_val):
    s = (raw_val or "").strip()
    if not s:
        return ""
    m = re.search(r"/folders/([a-zA-Z0-9_-]+)", s)
    if m:
        return m.group(1)
    m2 = re.search(r"[?&]id=([a-zA-Z0-9_-]+)", s)
    return m2.group(1) if m2 else s


def _get_gdrive_access_token(sa_raw):
    if not sa_raw:
        return None
    try:
        raw = sa_raw.strip()
        if not raw.startswith("{"):
            raw = base64.b64decode(raw).decode("utf-8")
        info = json.loads(raw)
        from google.oauth2 import service_account
        from google.auth.transport.requests import Request as GoogleAuthRequest

        creds = service_account.Credentials.from_service_account_info(
            info,
            scopes=["https://www.googleapis.com/auth/drive.readonly"],
        )
        creds.refresh(GoogleAuthRequest())
        return creds.token
    except Exception as e:
        print(f"Google Drive Service Account auth skipped: {e}")
        return None


def _gdrive_search_file_id(filename, headers, folder_id=""):
    """Searches Google Drive API v3 by exact filename (with folder preference + fallback)."""
    esc = filename.replace("\\", "\\\\").replace("'", "\\'")
    try:
        q_exact = f"name = '{esc}' and trashed = false"
        r = requests.get(
            "https://www.googleapis.com/drive/v3/files",
            headers=headers,
            params={
                "q": q_exact,
                "fields": "files(id,name,parents,mimeType,size)",
                "pageSize": 25,
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            },
            timeout=20,
        )
        if r.status_code == 200:
            files = r.json().get("files", [])
            if files:
                if folder_id:
                    in_folder = [f for f in files if folder_id in (f.get("parents") or [])]
                    if in_folder:
                        return in_folder[0]["id"]
                return files[0]["id"]

        # Fallback: stem contains search + case-insensitive exact basename match
        stem = os.path.splitext(os.path.basename(filename))[0]
        if len(stem) >= 6:
            head = stem[:40].replace("\\", "\\\\").replace("'", "\\'")
            q_fuzzy = f"name contains '{head}' and trashed = false"
            r2 = requests.get(
                "https://www.googleapis.com/drive/v3/files",
                headers=headers,
                params={
                    "q": q_fuzzy,
                    "fields": "files(id,name,parents,mimeType)",
                    "pageSize": 25,
                    "supportsAllDrives": "true",
                    "includeItemsFromAllDrives": "true",
                },
                timeout=20,
            )
            if r2.status_code == 200:
                target_low = os.path.basename(filename).lower()
                for f in r2.json().get("files", []):
                    if str(f.get("name") or "").strip().lower() == target_low:
                        return f["id"]
    except Exception as e:
        print(f"Google Drive search warning ({filename}): {e}")
    return None


def _download_gdrive_api_file(file_id, dest_path, headers):
    try:
        url = f"https://www.googleapis.com/drive/v3/files/{urllib.parse.quote(file_id)}"
        with requests.get(
            url,
            headers=headers,
            params={"alt": "media", "supportsAllDrives": "true"},
            stream=True,
            timeout=90,
        ) as r:
            if r.status_code != 200:
                print(f"Drive API download status {r.status_code} for {file_id}")
                return False
            with open(dest_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=65536):
                    if chunk:
                        f.write(chunk)
        return _is_valid_video_file(dest_path)
    except Exception as e:
        print(f"Drive API download warning ({file_id}): {e}")
        return False


def _download_gdrive_public_file(file_id, dest_path):
    """Downloads a shared Google Drive file by file_id without Service Account credentials."""
    if not file_id:
        return False
    sess = requests.Session()
    sess.headers.update({"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"})
    try:
        candidates = [
            f"https://drive.usercontent.google.com/download?id={urllib.parse.quote(file_id)}&export=download&confirm=t",
            f"https://drive.google.com/uc?export=download&id={urllib.parse.quote(file_id)}&confirm=t",
        ]
        for url in candidates:
            with sess.get(url, stream=True, timeout=60, allow_redirects=True) as r:
                ctype = (r.headers.get("Content-Type") or "").lower()
                final_url = (r.url or "").lower()
                if r.status_code in (401, 403) or "accounts.google.com" in final_url:
                    print(
                        f"Drive file '{file_id}' is PRIVATE (redirected to login / HTTP {r.status_code}). "
                        "Share your Google Drive scenes folder as 'Anyone with the link -> Viewer', "
                        "or set GDRIVE_SERVICE_ACCOUNT_JSON / GDRIVE_WEBAPP_URL in GitHub Secrets."
                    )
                    return False
                if r.status_code == 200 and "text/html" not in ctype:
                    with open(dest_path, "wb") as f:
                        for chunk in r.iter_content(chunk_size=65536):
                            if chunk:
                                f.write(chunk)
                    if _is_valid_video_file(dest_path):
                        return True
                elif r.status_code == 200 and "text/html" in ctype:
                    html = r.text
                    if "accounts.google.com" in html.lower() or "servicelogin" in html.lower():
                        print(
                            f"Drive file '{file_id}' requires Google sign-in. Share the Drive folder as "
                            "'Anyone with the link -> Viewer', or set GDRIVE_SERVICE_ACCOUNT_JSON / GDRIVE_WEBAPP_URL."
                        )
                        return False
                    m_tok = re.search(r'name="confirm"\s+value="([^"]+)"', html)
                    m_uuid = re.search(r'name="uuid"\s+value="([^"]+)"', html)
                    if m_tok or m_uuid:
                        params = {"id": file_id, "export": "download"}
                        if m_tok:
                            params["confirm"] = m_tok.group(1)
                        if m_uuid:
                            params["uuid"] = m_uuid.group(1)
                        with sess.get(
                            "https://drive.usercontent.google.com/download",
                            params=params,
                            stream=True,
                            timeout=60,
                        ) as r2:
                            if r2.status_code == 200 and "text/html" not in (r2.headers.get("Content-Type") or "").lower():
                                with open(dest_path, "wb") as f:
                                    for chunk in r2.iter_content(chunk_size=65536):
                                        if chunk:
                                            f.write(chunk)
                                if _is_valid_video_file(dest_path):
                                    return True
    except Exception as e:
        print(f"Drive public download warning ({file_id}): {e}")
    return False


def _download_scene_via_url(url, dest_path):
    try:
        with requests.get(url, stream=True, timeout=60, allow_redirects=True) as r:
            ctype = (r.headers.get("Content-Type") or "").lower()
            if r.status_code != 200:
                print(f"URL scene download HTTP {r.status_code} ({url})")
                return False
            if "application/json" in ctype:
                data = r.json()
                b64 = data.get("b64") or data.get("data") or ""
                if data.get("ok") and b64:
                    with open(dest_path, "wb") as f:
                        f.write(base64.b64decode(b64))
                    return _is_valid_video_file(dest_path)
                print(f"URL scene JSON error: {data.get('error') or 'missing b64 payload'}")
                return False
            if "text/html" not in ctype:
                with open(dest_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=65536):
                        if chunk:
                            f.write(chunk)
                return _is_valid_video_file(dest_path)
            print(f"URL scene returned HTML instead of video ({r.url[:100]})")
    except Exception as e:
        print(f"URL scene download warning ({url}): {e}")
    return False


def download_distinct_pixabay_clips(count_needed, phrases=None):
    """Fetches distinct real vertical Pixabay camera clips so multi-scene cuts stay unique."""
    downloaded = []
    if not PIXABAY_API_KEY:
        return downloaded

    used_ids = set()
    queries = []
    if phrases:
        for p in phrases:
            words = [w for w in re.findall(r"[a-zA-Z]{4,}", p.lower()) if w not in {"that", "with", "this", "your", "when", "what", "never", "still", "they", "from", "just", "only", "more", "than", "into", "were"}]
            if words:
                queries.append(" ".join(words[:3]))
    raw_kw = str(search_keyword or "")
    kw_lines = [ln.strip() for ln in re.split(r"[\r\n]+", raw_kw) if ln.strip()]
    if kw_lines and not any(ln.lower().endswith(VIDEO_EXTENSIONS) for ln in kw_lines):
        queries.append(raw_kw.strip())
    queries.extend([
        niche,
        "calm nature rain",
        "ocean waves beach",
        "forest trees wind",
        "sunset clouds sky",
        "city night lights",
        "walking path solitary",
    ])

    seen_q = set()
    clean_queries = []
    for q in queries:
        ql = (q or "").strip().lower()
        if ql and ql not in seen_q:
            seen_q.add(ql)
            clean_queries.append(q.strip())

    try:
        for orientation_param in ["&orientation=vertical", ""]:
            for q in clean_queries:
                if len(downloaded) >= count_needed:
                    return downloaded
                url = (
                    f"https://pixabay.com/api/videos/?key={PIXABAY_API_KEY}"
                    f"&q={urllib.parse.quote(q)}&video_type=film{orientation_param}&per_page=25&safesearch=true"
                )
                r = requests.get(url, timeout=20)
                raw_hits = r.json().get("hits", []) if r.status_code == 200 else []
                real_hits = [h for h in raw_hits if is_real_camera_footage(h)]
                random.shuffle(real_hits)
                for hit in real_hits:
                    hid = hit.get("id")
                    if hid in used_ids:
                        continue
                    vids = hit.get("videos", {})
                    vurl = (
                        vids.get("large", {}).get("url")
                        or vids.get("medium", {}).get("url")
                        or vids.get("small", {}).get("url")
                    )
                    if not vurl:
                        continue
                    out_p = f"pixabay_clip_{len(downloaded)}.mp4"
                    if _download_scene_via_url(vurl, out_p):
                        used_ids.add(hid)
                        downloaded.append(out_p)
                        print(f"Downloaded Pixabay clip {len(downloaded)}/{count_needed} (query='{q}')")
                        if len(downloaded) >= count_needed:
                            return downloaded
    except Exception as e:
        print(f"Pixabay multi-clip warning: {e}")

    return downloaded


def prepare_scene_clips(phrases, total_duration):
    """
    Resolves one scene `.mp4` clip per spoken line in `phrases`.
    Resolution priority per requested filename:
      1. Google Drive API v3 (`GDRIVE_SERVICE_ACCOUNT_JSON`, private-folder safe)
      2. Pre-resolved `payload['scene_drive_ids']` public download URL
      3. Optional `GDRIVE_WEBAPP_URL` / `SCENE_BASE_URL`
      4. Distinct real Pixabay fallback clips / fallback local mood canvas
    """
    n_lines = max(1, len(phrases))
    req_names = parse_requested_scene_names(payload, search_keyword)
    drive_id_map = payload.get("scene_drive_ids") or {}
    if isinstance(drive_id_map, str):
        try:
            drive_id_map = json.loads(drive_id_map)
        except Exception:
            drive_id_map = {}
    if not isinstance(drive_id_map, dict):
        drive_id_map = {}

    drive_token = _get_gdrive_access_token(GDRIVE_SERVICE_ACCOUNT_JSON)
    drive_headers = {"Authorization": f"Bearer {drive_token}"} if drive_token else None
    folder_id = _extract_drive_folder_id(GDRIVE_FOLDER_ID)

    resolved_clips = [None] * n_lines
    cached_by_name = {}

    if req_names:
        print(f"Resolving {len(req_names)} requested scene(s) for {n_lines} spoken line(s)...")
        for idx in range(n_lines):
            fname = req_names[idx % len(req_names)]
            if fname in cached_by_name and _is_valid_video_file(cached_by_name[fname]):
                resolved_clips[idx] = cached_by_name[fname]
                continue

            dest_p = f"scene_{idx}.mp4"
            known_id = str(drive_id_map.get(fname) or "").strip()
            ok = False

            if drive_headers:
                fid = known_id or _gdrive_search_file_id(fname, drive_headers, folder_id=folder_id)
                if fid:
                    ok = _download_gdrive_api_file(fid, dest_p, drive_headers)
                    if ok:
                        print(f"Line {idx + 1}: downloaded from Drive API -> '{fname}'")

            if not ok and known_id:
                ok = _download_gdrive_public_file(known_id, dest_p)
                if ok:
                    print(f"Line {idx + 1}: downloaded via Drive ID -> '{fname}'")

            if not ok and GDRIVE_WEBAPP_URL:
                bridge_u = (
                    f"{GDRIVE_WEBAPP_URL}?name={urllib.parse.quote(fname)}"
                    + (f"&id={urllib.parse.quote(known_id)}" if known_id else "")
                )
                ok = _download_scene_via_url(bridge_u, dest_p)
                if ok:
                    print(f"Line {idx + 1}: downloaded via Drive WebApp -> '{fname}'")

            if not ok and SCENE_BASE_URL:
                base_u = f"{SCENE_BASE_URL.rstrip('/')}/{urllib.parse.quote(fname)}"
                ok = _download_scene_via_url(base_u, dest_p)
                if ok:
                    print(f"Line {idx + 1}: downloaded via SCENE_BASE_URL -> '{fname}'")

            if ok:
                resolved_clips[idx] = dest_p
                cached_by_name[fname] = dest_p
            else:
                print(f"WARNING: Line {idx + 1} scene '{fname}' could not be fetched from Drive/URL.")

    missing_indices = [idx for idx, clip in enumerate(resolved_clips) if clip is None]
    if missing_indices:
        pixabay_pool = download_distinct_pixabay_clips(len(missing_indices), phrases=phrases)
        for slot, pix_clip in zip(missing_indices, pixabay_pool):
            resolved_clips[slot] = pix_clip

    # Reuse already fetched distinct clips if some slots still missing, else generate ambient canvas
    valid_pool = [c for c in resolved_clips if c and _is_valid_video_file(c)]
    if valid_pool:
        for idx in range(n_lines):
            if resolved_clips[idx] is None:
                resolved_clips[idx] = valid_pool[idx % len(valid_pool)]
        return resolved_clips

    fallback_clip = "raw_video.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", f"color=c=#111b27:s=1080x1920:r=30:d={max(8.0, total_duration):.2f}",
            "-vf", "noise=alls=8:allf=t+u",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            fallback_clip
        ],
        check=True
    )
    return [fallback_clip for _ in range(n_lines)]


def download_visual_background(target_duration):
    """Legacy single-clip helper retained for backward compatibility."""
    clips = prepare_scene_clips([search_keyword or "calm nature rain"], target_duration)
    return clips[0]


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
            print(f"Using custom piano override: {filename}")
            return filename

    excluded = {
        "asmr.mp3", "voice.mp3", "voice_raw.mp3", "voice_edge.mp3",
        "seed_ref.mp3", "cloud_piano.mp3", "synth_piano.mp3",
        "ref.mp3", "ref.wav",
    } | {os.path.basename(c).lower() for c in discover_reference_candidates(include_legacy=True)}
    if VOICE_REFERENCE_FILE:
        excluded.add(os.path.basename(VOICE_REFERENCE_FILE).lower())

    music_exts = (".mp3", ".wav", ".m4a", ".flac", ".ogg")
    music_folder_tracks = []
    for folder in ("music", "audio"):
        if os.path.isdir(folder):
            for fname in sorted(os.listdir(folder), key=str.lower):
                low = fname.lower()
                if (
                    low.endswith(music_exts)
                    and low not in excluded
                    and "voice_ref" not in low
                    and "classic_reader" not in low
                ):
                    p = os.path.join(folder, fname).replace("\\", "/")
                    if os.path.getsize(p) > 15_000 and get_duration(p) >= 8.0:
                        music_folder_tracks.append(p)

    root_tracks = [
        f for f in sorted(glob.glob("*.mp3"), key=str.lower)
        if os.path.basename(f).lower() not in excluded
        and "voice_ref" not in os.path.basename(f).lower()
        and "classic_reader" not in os.path.basename(f).lower()
        and os.path.getsize(f) > 15_000
    ]
    custom_tracks = music_folder_tracks or root_tracks
    if custom_tracks:
        if MUSIC_TRACK and MUSIC_TRACK.lower() not in ("rotate", "random"):
            target_m = MUSIC_TRACK.lower()
            for tr in custom_tracks:
                if os.path.basename(tr).lower() == target_m or tr.lower() == target_m:
                    print(f"Music pool ({len(custom_tracks)} tracks): pinned '{tr}'")
                    return tr
        r_num = os.environ.get("GITHUB_RUN_NUMBER", "").strip()
        if r_num.isdigit() and int(r_num) >= 1:
            seq = int(r_num)
        elif str(payload.get("row_id") or "").strip().isdigit():
            seq = max(1, int(str(payload.get("row_id")).strip()))
        else:
            seq = 1
        chosen_custom = custom_tracks[(seq - 1) % len(custom_tracks)]
        print(f"Music pool ({len(custom_tracks)} tracks, seq={seq}): selected '{chosen_custom}'")
        return chosen_custom

    if FREESOUND_API_KEY:
        try:
            mood_queries = [
                "melancholic emotional ambient piano pad",
                "cinematic felt piano reverb calm",
                "nostalgic ambient piano warm",
                "sad emotional lofi piano instrumental",
            ]
            chosen_q = random.choice(mood_queries)
            query = urllib.parse.quote(chosen_q)
            url = (
                f"https://freesound.org/apiv2/search/text/"
                f"?query={query}&filter=duration:[25 TO 240]&fields=id,name,previews"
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
            "-f", "lavfi", "-i", f"sine=frequency=110.00:duration={target_duration:.2f}",
            "-f", "lavfi", "-i", f"sine=frequency=220.00:duration={target_duration:.2f}",
            "-f", "lavfi", "-i", f"sine=frequency=261.63:duration={target_duration:.2f}",
            "-f", "lavfi", "-i", f"sine=frequency=329.63:duration={target_duration:.2f}",
            "-f", "lavfi", "-i", f"sine=frequency=493.88:duration={target_duration:.2f}",
            "-filter_complex",
            "[0:a]tremolo=f=0.14:d=0.45[a0];"
            "[1:a]tremolo=f=0.22:d=0.55[a1];"
            "[2:a]tremolo=f=0.28:d=0.55[a2];"
            "[3:a]tremolo=f=0.18:d=0.60[a3];"
            "[4:a]tremolo=f=0.12:d=0.70[a4];"
            "[a0][a1][a2][a3][a4]amix=inputs=5:duration=first,"
            "lowpass=f=950,aecho=0.82:0.88:90|170|290:0.35|0.25|0.18,volume=0.20",
            "synth_piano.mp3"
        ],
        check=True
    )
    return "synth_piano.mp3"


# ============================================================================
# 16. FINAL VIDEO RENDERING (PER-LINE SCENES + WHISPRS GRADE + WARM AUDIO)
# ============================================================================

def build_animated_scene_filter(
    input_idx,
    seg_dur,
    scene_idx=0,
    pts_mult=1.0,
    motion_enabled=True,
    motion_zoom=0.022,
    is_image=False,
):
    """
    Builds per-scene normalization + ultra-slow bidirectional camera breathing/float (`zoompan d=1`)
    so shots ease gently out and back rather than pushing continuously in one direction.
    """
    pts_prefix = "" if is_image else f"setpts={pts_mult:.4f}*(PTS-STARTPTS),"
    if not motion_enabled or motion_zoom <= 0.005:
        return (
            f"[{input_idx}:v]{pts_prefix}fps=30,"
            f"scale=1080:1920:force_original_aspect_ratio=increase,"
            f"crop=1080:1920,setsar=1,format=yuv420p,"
            f"trim=duration={seg_dur:.3f},setpts=PTS-STARTPTS[sv{input_idx}]"
        )

    dz = max(0.010, min(0.045, float(motion_zoom)))
    n_frames = max(15, int(round(seg_dur * 30.0)))
    breathe = f"(0.5*(1-cos(2*PI*on/{n_frames})))"
    sway = f"sin(2*PI*on/{n_frames})"
    mode = scene_idx % 4

    if mode == 0:  # slow breathe in then gently back out
        z_expr = f"1.012+{dz:.3f}*{breathe}"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"
    elif mode == 1:  # slow subtle sway right then back left + micro breath
        z_expr = f"1.016+{dz*0.5:.3f}*{breathe}"
        x_expr = f"(iw-iw/zoom)*(0.5+0.14*{sway})"
        y_expr = "ih/2-(ih/zoom/2)"
    elif mode == 2:  # slow breathe out then gently back in
        z_expr = f"{1.012 + dz:.3f}-{dz:.3f}*{breathe}"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"
    else:  # slow subtle float up then back down + micro breath
        z_expr = f"1.016+{dz*0.5:.3f}*{breathe}"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = f"(ih-ih/zoom)*(0.5-0.14*{sway})"

    return (
        f"[{input_idx}:v]{pts_prefix}fps=30,"
        f"scale=1620:2880:force_original_aspect_ratio=increase,"
        f"crop=1620:2880,setsar=1,"
        f"trim=duration={seg_dur:.3f},setpts=PTS-STARTPTS,"
        f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':d=1:fps=30:s=1080x1920,"
        f"trim=duration={seg_dur:.3f},setpts=PTS-STARTPTS,format=yuv420p[sv{input_idx}]"
    )


def render_ffmpeg(
    piano_file,
    vo_duration,
    total_duration,
    sentence_start_times,
    scene_clips=None,
    scene_windows=None,
    stanza_splits=None,
):
    active_style = (CAPTION_STYLE or "whisprs").strip().lower()
    windows = scene_windows or compute_scene_windows(
        sentence_start_times, None, total_duration
    )
    clips = list(scene_clips) if scene_clips else ["raw_video.mp4"]
    if len(clips) < len(windows):
        clips = [clips[i % len(clips)] for i in range(len(windows))]
    elif len(clips) > len(windows):
        clips = clips[: len(windows)]

    line_items, total_height = prepare_poetic_lines(
        overlay_text,
        sentence_start_times=sentence_start_times,
        scene_windows=windows,
        total_duration=total_duration,
        caption_style=active_style,
        stanza_splits=stanza_splits,
    )

    audio_fade_start = max(total_duration - AUDIO_FADE_DURATION, total_duration - 2.0)
    video_fade_start = max(total_duration - VIDEO_FADE_DURATION, 1.0)
    text_fade_start = max(video_fade_start - 0.25, 1.0)
    text_fade_end = text_fade_start + 0.30

    # Per-scene segment filters synced cleanly to each line window (+ subtle background motion)
    n_clips = len(clips)
    seg_filters = []
    seg_labels = []
    motion_on = BG_ANIMATION and active_style != "legacy_stacked"
    img_exts = (".png", ".jpg", ".jpeg", ".webp")
    for i, (clip_path, (w_start, w_end)) in enumerate(zip(clips, windows)):
        seg_dur = max(0.45, round(w_end - w_start, 3))
        is_img = clip_path.lower().endswith(img_exts)
        clip_dur = seg_dur if is_img else get_duration(clip_path)
        if not is_img and 0.4 < clip_dur < seg_dur:
            pts_mult = min(1.28, seg_dur / clip_dur)
        else:
            pts_mult = 1.0
        print(
            f"Scene {i + 1}/{n_clips}: '{clip_path}' ({clip_dur:.2f}s -> {seg_dur:.2f}s "
            f"[{w_start:.2f}s..{w_end:.2f}s], pts={pts_mult:.2f}x, motion={'on' if motion_on else 'off'})"
        )
        seg_filters.append(
            build_animated_scene_filter(
                i,
                seg_dur,
                scene_idx=i,
                pts_mult=pts_mult,
                motion_enabled=motion_on,
                motion_zoom=BG_MOTION_ZOOM,
                is_image=is_img,
            )
        )
        seg_labels.append(f"[sv{i}]")

    if n_clips > 1:
        concat_stage = f"{''.join(seg_labels)}concat=n={n_clips}:v=1:a=0,setpts=PTS-STARTPTS"
    else:
        concat_stage = f"{seg_labels[0]}setpts=PTS-STARTPTS"

    adelay_ms = int(VO_START_DELAY * 1000)

    piano_duration = get_duration(piano_file)
    if MUSIC_TRACK and MUSIC_TRACK.lower() not in ("rotate", "random"):
        piano_start = 0.0
    else:
        piano_start = (
            random.uniform(0, piano_duration - total_duration - 1)
            if piano_duration > total_duration + 4
            else 0
        )

    drawtext_chain = []
    for item in line_items:
        font_clean = str(item["fontfile"]).replace("\\", "/")
        start_t = float(item["start_t"])
        if item.get("align") == "left":
            if item.get("instant_hook", False):
                line_alpha = (
                    f"if(lt(t,{text_fade_start:.2f}),1,"
                    f"if(lt(t,{text_fade_end:.2f}),({text_fade_end:.2f}-t)/0.30,0))"
                )
            else:
                fade_in_end = start_t + 0.70
                line_alpha = (
                    f"if(lt(t,{start_t:.2f}),0,"
                    f"if(lt(t,{fade_in_end:.2f}),(t-{start_t:.2f})/0.70,"
                    f"if(lt(t,{text_fade_start:.2f}),1,"
                    f"if(lt(t,{text_fade_end:.2f}),({text_fade_end:.2f}-t)/0.30,0))))"
                )
            y_offset = f"(h-{total_height})/2-70+{item['rel_y']}"
            drawtext_chain.append(
                f"drawtext=fontfile={font_clean}:"
                f"textfile={item['fname']}:expansion=none:"
                f"text_shaping=1:"
                f"fontcolor=#f5f5f3:"
                f"fontsize={item.get('fontsize', 45)}:"
                f"x=76:"
                f"y={y_offset}:"
                f"shadowcolor=black@0.85:shadowx=2:shadowy=3:"
                f"enable='gte(t,{start_t:.2f})':"
                f"alpha='{line_alpha}'"
            )
        else:
            end_t = float(item["end_t"])
            if item.get("is_final_stanza", False):
                end_t = min(end_t, text_fade_end)
            dur_d = max(0.35, end_t - start_t)
            fi = min(0.04, dur_d * 0.12)
            fo = min(0.03, dur_d * 0.12)
            fade_in_end = start_t + fi
            fade_out_start = max(fade_in_end + 0.02, end_t - fo)
            if item.get("instant_hook", False):
                line_alpha = (
                    f"if(lt(t,{fade_out_start:.3f}),1,"
                    f"if(lt(t,{end_t:.3f}),({end_t:.3f}-t)/{fo:.3f},0))"
                )
            else:
                line_alpha = (
                    f"if(lt(t,{start_t:.3f}),0,"
                    f"if(lt(t,{fade_in_end:.3f}),(t-{start_t:.3f})/{fi:.3f},"
                    f"if(lt(t,{fade_out_start:.3f}),1,"
                    f"if(lt(t,{end_t:.3f}),({end_t:.3f}-t)/{fo:.3f},0))))"
                )
            y_offset = f"h*0.59-{item['block_h']}/2+{item['rel_y']}"
            drawtext_chain.append(
                f"drawtext=fontfile={font_clean}:"
                f"textfile={item['fname']}:expansion=none:"
                f"text_shaping=1:"
                f"fontcolor=#FAF8F2:"
                f"fontsize={item.get('fontsize', 52)}:"
                f"borderw=2.4:bordercolor=black@0.85:"
                f"shadowcolor=black@0.92:shadowx=0:shadowy=3:"
                f"x=(w-text_w)/2:"
                f"y={y_offset}:"
                f"enable='between(t,{start_t:.3f},{end_t:.3f})':"
                f"alpha='{line_alpha}'"
            )

    if WATERMARK_TEXT:
        with open("watermark_line.txt", "w", encoding="utf-8", newline="\n") as wf:
            wf.write(WATERMARK_TEXT.strip())
        wm_font = str(get_watermark_font()).replace("\\", "/")
        drawtext_chain.append(
            f"drawtext=fontfile={wm_font}:"
            f"textfile=watermark_line.txt:expansion=none:"
            f"text_shaping=1:"
            f"fontcolor=#FFFFFF@0.82:"
            f"fontsize=40:"
            f"borderw=1:bordercolor=black@0.55:"
            f"shadowcolor=black@0.78:shadowx=1:shadowy=2:"
            f"x=(w-text_w)/2:"
            f"y=h*0.81:"
            f"alpha='if(lt(t,{video_fade_start:.2f}),1,"
            f"if(lt(t,{total_duration:.2f}),({total_duration:.2f}-t)/{VIDEO_FADE_DURATION:.2f},0))'"
        )

    drawtext_filters_str = ",".join(drawtext_chain)

    scrim_path = None
    if active_style == "legacy_stacked":
        grade_chain = (
            f"eq=brightness=-0.05:contrast=1.08:saturation=0.82,"
            f"colorbalance=rs=-0.02:bs=0.03:rh=0.03:gh=0.01:bh=-0.02,"
            f"format=yuv420p,"
            f"noise=c0s=4:c0f=t+u,"
            f"vignette=PI/4,"
            f"drawbox=x=0:y=0:w=iw:h=ih:color=black@0.52:t=fill"
        )
        video_chain = (
            f"{';'.join(seg_filters)};"
            f"{concat_stage},"
            f"{grade_chain},"
            f"{drawtext_filters_str},"
            f"fade=t=out:st={video_fade_start:.2f}:d={VIDEO_FADE_DURATION}[v]"
        )
    else:
        scrim_path = write_center_scrim_png("center_scrim.png")
        scrim_idx = n_clips + 3
        grade_chain = (
            f"eq=brightness='-0.025+0.007*sin(2*PI*t/4.0)':contrast=1.06:saturation=0.82:eval=frame,"
            f"colorbalance=rs=-0.015:gs=-0.005:bs=0.022:rm=0.020:gm=0.006:bm=-0.022:rh=0.042:gh=0.020:bh=-0.038,"
            f"format=yuv420p,"
            f"noise=c0s=5:c0f=t+u,"
            f"vignette=PI/4.2"
        )
        video_chain = (
            f"{';'.join(seg_filters)};"
            f"{concat_stage},"
            f"{grade_chain}[graded];"
            f"[{scrim_idx}:v]scale=1080:1920:flags=bilinear,format=rgba[scrim];"
            f"[graded][scrim]overlay=0:0:eof_action=repeat,"
            f"{drawtext_filters_str},"
            f"fade=t=out:st={video_fade_start:.2f}:d={VIDEO_FADE_DURATION}[v]"
        )

    v_filter = video_chain

    piano_idx = n_clips
    asmr_idx = n_clips + 1
    voice_idx = n_clips + 2
    voice_file = "voice.wav" if os.path.exists("voice.wav") else "voice.mp3"
    mix_sr = 48000 if (VOICE_ENGINE == "kokoro" and USE_LAVASR) else 44100

    # Studio Audio Mix matching Kokoro-LavaSR Studio Pro:
    # Voice (-16 LUFS mastered @ 48 kHz) + 0.4s Pre-roll + -28 dB music bed + sidechain ducking
    duck_chain = (
        f"[piano_eq][voice_sc]sidechaincompress=threshold=0.015:ratio=4.5:attack=40:release=350[piano_ducked];"
        if MUSIC_DUCKING
        else f"[piano_eq]anull[piano_ducked];"
    )
    a_filter = (
        f"[{voice_idx}:a]aresample={mix_sr},aformat=sample_rates={mix_sr}:channel_layouts=stereo,"
        f"adelay={adelay_ms}|{adelay_ms},apad=whole_dur={total_duration:.2f},"
        f"asplit=2[voice_main][voice_sc];"
        f"[{piano_idx}:a]aresample={mix_sr},aformat=sample_rates={mix_sr}:channel_layouts=stereo,"
        f"volume={MUSIC_GAIN_DB:.1f}dB,"
        f"afade=t=in:st=0:d=0.4,"
        f"afade=t=out:st={audio_fade_start:.2f}:d={AUDIO_FADE_DURATION}[piano_eq];"
        f"{duck_chain}"
        f"[{asmr_idx}:a]aformat=sample_rates={mix_sr}:channel_layouts=stereo,"
        f"apulsator=mode=sine:hz=0.08:amount=0.25,"
        f"volume={ASMR_VOLUME:.3f}[asmr_soft];"
        f"[piano_ducked][asmr_soft][voice_main]amix=inputs=3:duration=first:dropout_transition=0:normalize=0,"
        f"alimiter=limit=0.95[a]"
    )

    with open("filter_graph.txt", "w", encoding="utf-8") as fg:
        fg.write(f"{v_filter};\n{a_filter}\n")

    cmd = ["ffmpeg", "-y"]
    for clip_path in clips:
        if clip_path.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            cmd.extend(["-loop", "1", "-i", clip_path])
        else:
            cmd.extend(["-stream_loop", "-1", "-i", clip_path])
    cmd.extend([
        "-ss", f"{piano_start:.2f}", "-stream_loop", "-1", "-i", piano_file,
        "-stream_loop", "-1", "-i", "asmr.mp3",
        "-i", voice_file,
    ])
    if scrim_path:
        cmd.extend(["-i", scrim_path])
    cmd.extend([
        "-filter_complex_script", "filter_graph.txt",
        "-map", "[v]", "-map", "[a]",
        "-t", f"{total_duration:.2f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        "final_output.mp4"
    ])

    print(f"\nRendering final Reel ({active_style} style, {n_clips} scene(s))...")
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
    print(f"Title: {title} | Niche: {niche} | Style: {CAPTION_STYLE}")
    print(
        f"Voice engine: {VOICE_ENGINE} | model: {VOICE_MODEL} | use_default_voice: {USE_DEFAULT_VOICE} | "
        f"selection: {VOICE_SELECTION_MODE} | pedalboard: {USE_PEDALBOARD} ({PEDALBOARD_PRESET})"
    )
    if VOICE_ENGINE == "kokoro":
        print(
            f"Kokoro: blend={KOKORO_BLEND} | speed={KOKORO_SPEED}x | pitch={VOICE_PITCH_SEMITONES:+.1f}st | "
            f"tempo={VOICE_TEMPO:.2f}x | lavasr={USE_LAVASR} (keep_24k={LAVASR_KEEP_24K}, cutoff={LAVASR_CUTOFF}Hz)"
        )
    else:
        print(
            f"Speed: {VOICE_SPEED} | Temp: {VOICE_TEMPERATURE} | "
            f"Exaggeration: {VOICE_EXAGGERATION} | CFG: {VOICE_CFG_WEIGHT}"
        )

    print("\nSTEP 1: Generating voiceover...")
    sentence_start_times, sentence_end_times, spoken_phrases = generate_chatterbox_voiceover(
        overlay_text
    )
    voice_out = "voice.wav" if os.path.exists("voice.wav") else "voice.mp3"
    vo_duration = get_duration(voice_out)

    total_duration = max(
        12.0,
        round(VO_START_DELAY + vo_duration + EXTRA_TAIL_SECONDS, 2)
    )
    scene_windows = compute_scene_windows(
        sentence_start_times, sentence_end_times, total_duration
    )
    print(
        f"Voiceover length: {vo_duration:.2f}s | Total video duration: {total_duration:.2f}s | "
        f"Scene segments: {len(scene_windows)}"
    )

    print("\nSTEP 2: Resolving per-line background scenes...")
    matched_key = detect_niche_keyword()
    scene_clips = prepare_scene_clips(spoken_phrases, total_duration)

    print("\nSTEP 3: Preparing ASMR audio...")
    fetch_asmr_audio(matched_key, total_duration)

    print("\nSTEP 4: Preparing background piano...")
    piano_file = fetch_relaxing_piano(total_duration)

    print("\nSTEP 5: Rendering final video...")
    render_ffmpeg(
        piano_file,
        vo_duration,
        total_duration,
        sentence_start_times,
        scene_clips=scene_clips,
        scene_windows=scene_windows,
        stanza_splits=LAST_STANZA_SPLIT_OFFSETS,
    )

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
