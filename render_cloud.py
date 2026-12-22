import os
import io
import re
import sys
import glob
import json
import time
import math
import zlib
import base64
import struct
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
# 4. VOICE GENERATION (KOKORO-82M + LAVASR 48 KHZ + SPOTIFY PEDALBOARD)
# ============================================================================

_tts_payload = payload.get("gemini_tts") if isinstance(payload.get("gemini_tts"), dict) else {}
_lavasr_payload = payload.get("lavasr") if isinstance(payload.get("lavasr"), dict) else {}
_master_payload = payload.get("mastering") if isinstance(payload.get("mastering"), dict) else {}


def _cfg_bool(d, key, env_name, default):
    if key in d and d[key] is not None and d[key] != "":
        val = d[key]
        if isinstance(val, bool):
            return val
        return str(val).strip().lower() in ("1", "true", "yes", "on")
    env_val = os.environ.get(env_name, "").strip()
    if env_val != "":
        return env_val.lower() in ("1", "true", "yes", "on")
    return default


def _cfg_float(d, key, env_name, default):
    if key in d and d[key] not in (None, ""):
        try:
            return float(d[key])
        except Exception:
            pass
    return _env_float(env_name, default)


def _cfg_int(d, key, env_name, default):
    if key in d and d[key] not in (None, ""):
        try:
            return int(d[key])
        except Exception:
            pass
    return _env_int(env_name, default)


def _coerce_blend_spec(raw_blend):
    if isinstance(raw_blend, list):
        parts = []
        for item in raw_blend:
            if isinstance(item, dict):
                v = str(item.get("voice") or "").strip()
                w = item.get("weight", 1.0)
                if v:
                    parts.append(f"{v}:{w}")
            elif str(item).strip():
                parts.append(str(item).strip())
        return ",".join(parts)
    if isinstance(raw_blend, dict):
        return ",".join(f"{k}:{v}" for k, v in raw_blend.items() if str(k).strip())
    return str(raw_blend or "").strip()


# Primary TTS: Gemini 3.8 Flash TTS (Interactions API v1beta); Secondary fallback: Kokoro-82M + LavaSR
TTS_PRIMARY = (
    str(payload.get("tts_primary") or os.environ.get("TTS_PRIMARY", "gemini")).strip().lower()
)
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_TTS_MODEL = (
    str(_tts_payload.get("model") or payload.get("gemini_tts_model") or os.environ.get("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts"))
    .strip()
)
GEMINI_TTS_VOICE = (
    str(_tts_payload.get("voice") or payload.get("gemini_voice") or os.environ.get("GEMINI_TTS_VOICE", "riko"))
    .strip()
)
_gem_speed_fallback = _cfg_float(payload, "gemini_speed", "GEMINI_TTS_SPEED", 1.1)
GEMINI_TTS_SPEED = min(2.0, max(0.5, _cfg_float(_tts_payload, "speed", "GEMINI_TTS_SPEED", _gem_speed_fallback)))
GEMINI_TTS_STYLE = (
    str(
        _tts_payload.get("style")
        if "style" in _tts_payload
        else (
            payload.get("gemini_tts_style")
            if "gemini_tts_style" in payload
            else (
                payload.get("gemini_style")
                if "gemini_style" in payload
                else os.environ.get("GEMINI_TTS_STYLE", "poetic murmur")
            )
        )
    )
    .strip()
)
GEMINI_TTS_TIMEOUT = max(15, _cfg_int(_tts_payload, "timeout", "GEMINI_TTS_TIMEOUT", 60))
GEMINI_TTS_MAX_RETRIES = max(0, min(5, _cfg_int(_tts_payload, "max_retries", "GEMINI_TTS_MAX_RETRIES", 1)))
GEMINI_SINGLE_CALL = _cfg_bool(_tts_payload, "single_call", "GEMINI_SINGLE_CALL", True)
GEMINI_TTS_DELAY = max(0.0, min(5.0, _cfg_float(_tts_payload, "delay_sec", "GEMINI_TTS_DELAY", 0.25)))
GEMINI_USE_LAVASR = _cfg_bool(_tts_payload, "use_lavasr", "GEMINI_USE_LAVASR", False)

# Kokoro-82M + LavaSR Nicole-George Midnight Studio configuration (Secondary fallback)
KOKORO_BLEND = (
    _coerce_blend_spec(payload.get("kokoro_blend"))
    or os.environ.get("KOKORO_BLEND", "af_nicole:0.65,bm_george:0.45").strip()
)
KOKORO_LANG = str(payload.get("lang") or os.environ.get("KOKORO_LANG", "en-us")).strip()
KOKORO_SPEED = min(2.0, max(0.5, _cfg_float(payload, "speed", "KOKORO_SPEED", 1.15)))
KOKORO_SENTENCE_PAUSE = max(0.0, min(3.0, _cfg_float(payload, "sentence_pause", "KOKORO_SENTENCE_PAUSE", 0.65)))
KOKORO_CLAUSE_PAUSE = max(0.0, min(2.0, _cfg_float(payload, "clause_pause", "KOKORO_CLAUSE_PAUSE", 0.15)))
KOKORO_TRIM = _cfg_bool(payload, "trim", "KOKORO_TRIM", True)

USE_LAVASR = _cfg_bool(_lavasr_payload, "enabled", "USE_LAVASR", True)
LAVASR_KEEP_24K = _cfg_bool(_lavasr_payload, "keep_24k", "LAVASR_KEEP_24K", False)
LAVASR_DENOISE = _cfg_bool(_lavasr_payload, "denoise", "LAVASR_DENOISE", False)
LAVASR_CUTOFF = _cfg_int(_lavasr_payload, "cutoff_hz", "LAVASR_CUTOFF", 4000)
LAVASR_TRANSITION_BINS = max(16, min(1024, _cfg_int(_lavasr_payload, "transition_bins", "LAVASR_TRANSITION_BINS", 256)))
LAVASR_INTRA_THREADS = max(1, min(16, _env_int("LAVASR_INTRA_THREADS", 4)))
LAVASR_INTER_THREADS = max(1, min(8, _env_int("LAVASR_INTER_THREADS", 1)))

VOICE_PITCH_SEMITONES = _cfg_float(_master_payload, "pitch_semitones", "VOICE_PITCH_SEMITONES", -0.5)
VOICE_TEMPO = min(2.0, max(0.5, _cfg_float(_master_payload, "tempo", "VOICE_TEMPO", 1.0)))

# Spotify Pedalboard vocal mastering & pre-edit controls ("nicole_adam_midnight" default)
USE_PEDALBOARD = _cfg_bool(_master_payload, "enable_mastering", "USE_PEDALBOARD", True)
PEDALBOARD_PRESET = (
    str(_master_payload.get("preset") or os.environ.get("PEDALBOARD_PRESET", "nicole_adam_midnight"))
    .strip()
    .lower()
)
VOICE_TRIM_START_SEC = max(0.0, _cfg_float(_master_payload, "trim_start_sec", "VOICE_TRIM_START_SEC", 0.0))
VOICE_TRIM_END_SEC = max(0.0, _cfg_float(_master_payload, "trim_end_sec", "VOICE_TRIM_END_SEC", 0.0))
VOICE_STRIP_SILENCE = _cfg_bool(_master_payload, "strip_silence", "VOICE_STRIP_SILENCE", False)
VOICE_SILENCE_DB = _cfg_float(_master_payload, "silence_db", "VOICE_SILENCE_DB", -42.0)
VOICE_FADE_IN_MS = max(0.0, _cfg_float(_master_payload, "fade_in_ms", "VOICE_FADE_IN_MS", 0.0))
VOICE_FADE_OUT_MS = max(0.0, _cfg_float(_master_payload, "fade_out_ms", "VOICE_FADE_OUT_MS", 0.0))


# ============================================================================
# 5. PACING, MASTERING, VISUAL STYLE & GOOGLE DRIVE SCENES
# ============================================================================

STANZA_PAUSE_SEC = _env_float("STANZA_PAUSE_SEC", 0.70)
FINAL_STANZA_PAUSE_SEC = _env_float("FINAL_PAUSE_SEC", 0.90)
VOICE_ROOM = max(0.0, min(0.6, _cfg_float(_master_payload, "room_wet", "VOICE_ROOM", 0.0)))
VOICE_ROOM_SIZE = max(0.0, min(1.0, _cfg_float(_master_payload, "room_size", "VOICE_ROOM_SIZE", 0.15)))

# Studio Video & Audio Mix Timing (0.4s pre-roll + 1.2s tail pad + -21 dB ducked music bed)
VO_START_DELAY = max(0.0, _cfg_float(_master_payload, "pre_roll_sec", "VO_START_DELAY", 0.40))
EXTRA_TAIL_SECONDS = max(0.0, _cfg_float(_master_payload, "tail_pad_sec", "EXTRA_TAIL_SECONDS", 1.20))
AUDIO_FADE_DURATION = _env_float("AUDIO_FADE_DURATION", 1.50)
VIDEO_FADE_DURATION = _env_float("VIDEO_FADE_DURATION", 0.35)
MUSIC_TRACK = (
    str(payload.get("music_track") or _master_payload.get("music_id") or "").strip()
    or os.environ.get("MUSIC_TRACK", "rotate").strip()
)
MUSIC_GAIN_DB = _cfg_float(_master_payload, "music_gain_db", "MUSIC_GAIN_DB", -21.0)
MUSIC_DUCKING = _cfg_bool(_master_payload, "music_ducking", "MUSIC_DUCKING", True)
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
BG_SLOW_FACTOR = max(1.0, min(3.0, _env_float("BG_SLOW_FACTOR", 1.85)))
BG_MOTION_ZOOM = max(0.0, min(0.05, _env_float("BG_MOTION_ZOOM", 0.016)))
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


def detect_music_active_start(audio_path, max_scan_sec=8.0, noise_db=-42.0):
    """Detects leading silence at file start so ambient music fades in immediately."""
    try:
        proc = subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-i", audio_path,
                "-t", f"{float(max_scan_sec):.1f}",
                "-af", f"silencedetect=noise={float(noise_db):.0f}dB:d=0.10",
                "-f", "null", "-",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        starts = []
        for ln in (proc.stderr or "").splitlines():
            if "silence_start:" in ln:
                val = float(ln.split("silence_start:")[-1].strip().split()[0])
                starts.append(val)
            elif "silence_end:" in ln and starts and starts[-1] <= 0.15:
                end_val = float(ln.split("silence_end:")[-1].split("|")[0].strip())
                return max(0.0, min(end_val, 6.0))
    except Exception:
        pass
    return 0.0


def apply_edge_fade(samples, sr=24000, fade_ms=25):
    audio = np.asarray(samples, dtype=np.float32).copy()
    n = min(int(sr * fade_ms / 1000.0), len(audio) // 4)
    if n > 1:
        audio[:n] *= np.linspace(0.0, 1.0, n, dtype=np.float32)
        audio[-n:] *= np.linspace(1.0, 0.0, n, dtype=np.float32)
    return audio


MASTER_EQ_PROFILES = {
    # Nicole + Adam Midnight Studio Rack: 76 Hz HP, +2.4@150, -2.6@320, -2.4@2900, -3.2@6200, -20.5/2:1/+1.6, de-ess 0.42, -16 LUFS
    "nicole_adam_midnight": dict(
        hp=76.0, ls_f=150.0, ls_g=2.4, mid_f=320.0, mid_g=-2.6, mid_q=1.1,
        pres_f=2900.0, pres_g=-2.4, pres_q=0.9, hs_f=6200.0, hs_g=-3.2,
        thr=-20.5, ratio=2.0, att=12.0, rel=200.0, gain=1.6, comp_thr=0.095, makeup=1.20,
        deess_i=0.42, room_wet=0.0, room_size=0.15, limiter_db=-1.5, lufs=-16.0, lra=6.0,
    ),
    "none": dict(
        hp=20.0, ls_f=140.0, ls_g=0.0, mid_f=300.0, mid_g=0.0, mid_q=1.0,
        pres_f=2800.0, pres_g=0.0, pres_q=0.9, hs_f=8000.0, hs_g=0.0,
        thr=-20.0, ratio=1.0, att=15.0, rel=200.0, gain=0.0, comp_thr=0.1, makeup=1.0,
        deess_i=0.0, room_wet=0.0, room_size=0.15, limiter_db=-1.0, lufs=0.0, lra=7.0,
    ),
}


def build_effective_master_cfg(preset="nicole_adam_midnight"):
    """Builds the mastering profile dict with optional payload['mastering'] overrides."""
    cfg = dict(MASTER_EQ_PROFILES.get((preset or "nicole_adam_midnight").strip().lower(), MASTER_EQ_PROFILES["nicole_adam_midnight"]))
    if _master_payload.get("custom_mastering", False) or _master_payload:
        for key in (
            "hp", "ls_f", "ls_g", "mid_f", "mid_g", "mid_q",
            "pres_f", "pres_g", "pres_q", "hs_f", "hs_g",
            "thr", "ratio", "att", "rel", "gain", "deess_i",
            "room_wet", "room_size", "limiter_db", "lufs", "lra",
        ):
            if key in _master_payload and _master_payload[key] not in (None, ""):
                cfg[key] = float(_master_payload[key])
    return cfg


def trim_and_fade_waveform(samples, sr, trim_start_sec=0.0, trim_end_sec=0.0, fade_in_ms=0.0, fade_out_ms=0.0):
    """Slices float audio by start/end seconds and applies optional linear fade-in/out."""
    audio = np.asarray(samples, dtype=np.float32)
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    total_len = len(audio)
    if total_len == 0:
        return audio

    start_idx = max(0, min(total_len - 1, int(round(max(0.0, trim_start_sec) * sr))))
    end_idx = total_len if trim_end_sec <= 0 else min(total_len, int(round(trim_end_sec * sr)))
    if end_idx <= start_idx:
        end_idx = total_len
        start_idx = 0

    sliced = audio[start_idx:end_idx].copy()
    if fade_in_ms > 0 and len(sliced) > 4:
        n = min(int(sr * fade_in_ms / 1000.0), len(sliced) // 2)
        if n > 1:
            sliced[:n] *= np.linspace(0.0, 1.0, n, dtype=np.float32)
    if fade_out_ms > 0 and len(sliced) > 4:
        n = min(int(sr * fade_out_ms / 1000.0), len(sliced) // 2)
        if n > 1:
            sliced[-n:] *= np.linspace(1.0, 0.0, n, dtype=np.float32)
    return sliced


def apply_pedalboard_mastering(in_wav, out_wav, preset="nicole_adam_midnight", room_amount=0.0, cfg_override=None):
    """
    Runs Spotify Pedalboard C++ studio DSP at 48 kHz from MASTER_EQ_PROFILES.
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

        cfg = dict(cfg_override) if cfg_override is not None else build_effective_master_cfg(preset)
        plugins = []
        if float(cfg.get("hp", 20.0)) > 20.0:
            plugins.append(HighpassFilter(cutoff_frequency_hz=float(cfg["hp"])))
        if abs(float(cfg.get("ls_g", 0.0))) > 0.01:
            plugins.append(LowShelfFilter(cutoff_frequency_hz=float(cfg["ls_f"]), gain_db=float(cfg["ls_g"]), q=0.707))
        if abs(float(cfg.get("mid_g", 0.0))) > 0.01:
            plugins.append(PeakFilter(cutoff_frequency_hz=float(cfg["mid_f"]), gain_db=float(cfg["mid_g"]), q=float(cfg.get("mid_q", 1.1))))
        if abs(float(cfg.get("pres_g", 0.0))) > 0.01:
            plugins.append(PeakFilter(cutoff_frequency_hz=float(cfg["pres_f"]), gain_db=float(cfg["pres_g"]), q=float(cfg.get("pres_q", 0.9))))
        if abs(float(cfg.get("hs_g", 0.0))) > 0.01:
            plugins.append(HighShelfFilter(cutoff_frequency_hz=float(cfg["hs_f"]), gain_db=float(cfg["hs_g"]), q=0.707))
        if float(cfg.get("ratio", 1.0)) > 1.01:
            plugins.append(
                Compressor(
                    threshold_db=float(cfg["thr"]),
                    ratio=float(cfg["ratio"]),
                    attack_ms=float(cfg["att"]),
                    release_ms=float(cfg["rel"]),
                )
            )
        if abs(float(cfg.get("gain", 0.0))) > 0.01:
            plugins.append(Gain(gain_db=float(cfg["gain"])))

        eff_room = max(0.0, min(0.6, float(room_amount if room_amount > 0 else cfg.get("room_wet", 0.0))))
        if eff_room > 0.005:
            plugins.append(
                Reverb(
                    room_size=float(cfg.get("room_size", VOICE_ROOM_SIZE)),
                    damping=0.85,
                    wet_level=eff_room,
                    dry_level=1.0 - eff_room,
                    width=0.5,
                )
            )

        limiter_db = float(cfg.get("limiter_db", -1.5))
        if limiter_db < 0.0:
            plugins.append(Limiter(threshold_db=limiter_db, release_ms=100.0))

        processed = Pedalboard(plugins)(audio, sr) if plugins else audio
        sf.write(out_wav, np.asarray(processed, dtype=np.float32), sr, subtype="FLOAT")
        print(f"Applied Spotify Pedalboard mastering (preset='{preset}', sr={sr} Hz).")
        return True
    except Exception as e:
        print(f"Spotify Pedalboard processing skipped ({e}); falling back to FFmpeg chain.")
        return False


# ============================================================================
# 11. SPEECH PACING & TEXT HELPERS
# ============================================================================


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
# 12. KOKORO-82M + LAVASR + SPOTIFY PEDALBOARD VOICE GENERATOR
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
    """Parses 'af_nicole:0.65,bm_george:0.45' or JSON blend list and returns normalized Kokoro voice tensor."""
    available = set(kokoro.get_voices())
    if isinstance(spec, (list, dict)):
        spec = _coerce_blend_spec(spec)
    parts = [p.strip() for p in re.split(r"[,+]", spec or "") if p.strip()]
    entries = []
    for part in parts:
        if ":" in part:
            name, w = part.split(":", 1)
            entries.append((name.strip(), float(w.strip())))
        else:
            entries.append((part.strip(), 1.0))
    if not entries:
        entries = [("af_nicole", 0.65), ("bm_george", 0.45)]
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
                lava.enhancer.merge = FastLRMerge(
                    sample_rate=48000, cutoff=LAVASR_CUTOFF, transition_bins=LAVASR_TRANSITION_BINS
                )
                arr = np.asarray(wav_np, dtype=np.float32).ravel()
                if LAVASR_KEEP_24K and not LAVASR_DENOISE:
                    wav_48k = _resample_poly_1d(arr, int(sr_in), 48000)[None, :]
                    return np.asarray(lava.enhancer.infer(wav_48k), dtype=np.float32).ravel(), 48000
                w16 = _resample_poly_1d(arr, int(sr_in), 16000)[None, :]
                return np.asarray(lava.enhance(w16, apply_denoise=LAVASR_DENOISE), dtype=np.float32).ravel(), 48000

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
            wav_t = torch.from_numpy(arr).to(model.device).unsqueeze(0)
            model.bwe_model.lr_refiner = TorchLRMerge(
                sample_rate=48000,
                cutoff=LAVASR_CUTOFF,
                transition_bins=LAVASR_TRANSITION_BINS,
                device=model.device,
            )
            with torch.inference_mode():
                if LAVASR_KEEP_24K and not LAVASR_DENOISE:
                    # Resample cleanly 24 kHz -> 48 kHz directly.
                    wav_48k = wav_t if int(sr_in) == 48000 else torchaudio.functional.resample(wav_t, int(sr_in), 48000)
                else:
                    # Standard LavaSR path (keep_24k=False): 24 kHz -> 16 kHz -> optional ULUNAS denoise -> 48 kHz BWE.
                    wav_16k = wav_t if int(sr_in) == 16000 else torchaudio.functional.resample(wav_t, int(sr_in), 16000)
                    if LAVASR_DENOISE:
                        wav_16k = model.denoiser_model.infer(wav_16k)
                    wav_48k = torchaudio.functional.resample(wav_16k, 16000, 48000)
                out = model.bwe_model.infer(wav_48k).reshape(-1)
            return out.detach().cpu().numpy().squeeze().astype(np.float32), 48000

        print(f"Loaded PyTorch LavaSR ('YatharthS/LavaSR', keep_24k={LAVASR_KEEP_24K}, cutoff={LAVASR_CUTOFF} Hz).")
        return _run_torch, "pytorch"
    except Exception as e_pt:
        print(f"WARNING: LavaSR unavailable ({e_pt}); resampling cleanly to 48000 Hz.")
        return None, "resample"


def _gemini_headers(api_key):
    return {
        "x-goog-api-key": api_key,
        "Content-Type": "application/json",
    }


def _resolve_gemini_voice(api_key, requested_voice):
    """
    Resolves a requested voice name/display_name (e.g. 'riko') or ID against
    GET /v1beta/voices so Extended Voice Library names resolve cleanly.
    """
    target = (requested_voice or "").strip()
    if not target:
        return "Kore"
    if target.startswith(("voice_", "voicekey_")):
        return target

    lang_prefix = (KOKORO_LANG or "en-us").split("-", 1)[0].lower()
    try:
        resp = requests.get(
            "https://generativelanguage.googleapis.com/v1beta/voices",
            headers={"x-goog-api-key": api_key},
            params={"search": target, "page_size": 100},
            timeout=15,
        )
        if resp.status_code == 200:
            voices = resp.json().get("voices") or []
            t_low = target.lower()
            exact_id = [v for v in voices if str(v.get("id") or "").lower() == t_low]
            exact_disp = [v for v in voices if str(v.get("display_name") or "").lower() == t_low]
            pool = exact_id or exact_disp
            if pool:
                preferred = [
                    v for v in pool
                    if str(v.get("language_code") or "").lower().startswith(lang_prefix)
                ]
                chosen = preferred[0] if preferred else pool[0]
                resolved = str(chosen.get("id") or target)
                if resolved != target:
                    print(
                        f"Resolved Gemini voice '{target}' -> '{resolved}' "
                        f"(display_name='{chosen.get('display_name', '')}', lang='{chosen.get('language_code', '')}')"
                    )
                return resolved
    except Exception as e:
        print(f"Gemini voice lookup warning ({e}); using '{target}' directly.")

    return target


def _decode_gemini_audio(audio_b64, mime_type="audio/wav"):
    """Decodes base64 WAV or L16 PCM returned by Gemini 3.8 Flash TTS into mono float32 + sr."""
    raw_bytes = base64.b64decode(audio_b64)
    if not raw_bytes:
        raise RuntimeError("Gemini TTS returned empty audio payload.")
    mt = (mime_type or "").lower()
    if "l16" in mt or "pcm" in mt:
        sr_m = re.search(r"rate=(\d+)", mt)
        sr = int(sr_m.group(1)) if sr_m else 24000
        samples = np.frombuffer(raw_bytes, dtype="<i2").astype(np.float32) / 32768.0
        return samples.ravel(), sr
    wav_np, sr = sf.read(io.BytesIO(raw_bytes), dtype="float32")
    if wav_np.ndim > 1:
        wav_np = wav_np.mean(axis=1)
    return np.asarray(wav_np, dtype=np.float32).ravel(), int(sr)


def _call_gemini_tts_phrase(api_key, text, voice_name, allow_voice_lookup=True):
    """
    Calls Gemini 3.8 Flash TTS (v1beta/interactions) once cleanly (`store: False`).
    Only falls back to GET /v1beta/voices if the direct voice name is rejected (HTTP 400).
    """
    content_item = {"type": "text", "text": text}
    if GEMINI_TTS_STYLE:
        content_item["annotations"] = [{"type": "speech_metadata", "style": GEMINI_TTS_STYLE}]

    url = "https://generativelanguage.googleapis.com/v1beta/interactions"
    candidate_voices = []
    if voice_name:
        if voice_name[0].islower() and not voice_name.startswith(("voice_", "voicekey_")) and "_" not in voice_name:
            candidate_voices.append(voice_name.title())
            candidate_voices.append(voice_name)
        else:
            candidate_voices.append(voice_name)
    else:
        candidate_voices.append("Riko")

    last_err = None
    tried = set()
    idx = 0
    while idx < len(candidate_voices):
        v_cand = candidate_voices[idx]
        idx += 1
        if v_cand in tried:
            continue
        tried.add(v_cand)
        payload_body = {
            "model": GEMINI_TTS_MODEL,
            "store": False,
            "input": [{"type": "user_input", "content": [content_item]}],
            "response_format": {"type": "audio"},
            "generation_config": {"speech_config": [{"voice": v_cand}]},
        }
        for attempt in range(GEMINI_TTS_MAX_RETRIES + 1):
            try:
                resp = requests.post(
                    url,
                    headers=_gemini_headers(api_key),
                    json=payload_body,
                    timeout=GEMINI_TTS_TIMEOUT,
                )
            except Exception as exc:
                last_err = exc
                if attempt < GEMINI_TTS_MAX_RETRIES:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise RuntimeError(f"Gemini TTS request failed: {exc}") from exc

            if resp.status_code == 200:
                data = resp.json()
                audio_part = None
                for step in data.get("steps") or []:
                    if step.get("type") == "model_output":
                        for c in step.get("content") or []:
                            if c.get("type") == "audio" and c.get("data"):
                                audio_part = c
                if audio_part is None and isinstance(data.get("output_audio"), dict) and data["output_audio"].get("data"):
                    audio_part = data["output_audio"]
                if not audio_part:
                    raise RuntimeError(f"Gemini TTS response missing audio content: {str(data)[:240]}")

                wav_np, sr = _decode_gemini_audio(audio_part["data"], audio_part.get("mime_type", "audio/wav"))
                if len(wav_np) < int(sr * 0.12) or float(np.max(np.abs(wav_np))) < 1e-4:
                    raise RuntimeError("Gemini TTS returned silent or truncated audio.")
                usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
                return wav_np, sr, v_cand, usage

            err_body = resp.text[:300]
            last_err = RuntimeError(f"HTTP {resp.status_code}: {err_body}")
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < GEMINI_TTS_MAX_RETRIES:
                ra = resp.headers.get("Retry-After", "").strip()
                wait_s = min(8.0, float(ra)) if ra.replace(".", "", 1).isdigit() else 1.5 * (attempt + 1)
                print(f"Gemini TTS HTTP {resp.status_code}; retrying in {wait_s:.1f}s...")
                time.sleep(wait_s)
                continue
            if resp.status_code == 400 and "voice" in err_body.lower():
                if allow_voice_lookup and idx >= len(candidate_voices):
                    resolved = _resolve_gemini_voice(api_key, voice_name)
                    if resolved and resolved not in tried:
                        candidate_voices.append(resolved)
                print(f"Gemini voice '{v_cand}' rejected; trying fallback candidate...")
                break
            raise last_err

    raise last_err or RuntimeError("Gemini TTS synthesis failed.")


def _trim_silence_with_margin(wav_np, sr, pre_ms=35, post_ms=45, thresh_floor=0.004):
    """Trims leading/trailing silence while keeping a gentle breath margin so words aren't clipped."""
    arr = np.asarray(wav_np, dtype=np.float32).ravel()
    if len(arr) < int(sr * 0.10):
        return arr
    peak = float(np.max(np.abs(arr)))
    if peak < 1e-5:
        return arr
    thr = max(thresh_floor, peak * 0.025)
    nz = np.flatnonzero(np.abs(arr) >= thr)
    if len(nz) == 0:
        return arr
    s_idx = max(0, int(nz[0]) - int(sr * pre_ms / 1000.0))
    e_idx = min(len(arr), int(nz[-1]) + 1 + int(sr * post_ms / 1000.0))
    return arr[s_idx:e_idx]


def _split_single_gemini_audio(wav_np, sr, phrases):
    """
    Splits a single full-Reel Gemini TTS waveform into per-stanza clips by aligning
    detected silent `<long pause>` intervals to stanza character proportions via DP.
    """
    n_phrases = len(phrases)
    full = _trim_silence_with_margin(wav_np, sr, pre_ms=35, post_ms=45)
    if n_phrases <= 1:
        return [full]

    total_len = len(full)
    total_dur = total_len / float(sr)
    win = max(64, int(round(sr * 0.030)))
    hop = max(32, int(round(sr * 0.010)))
    if total_len <= win + hop:
        return [full]

    starts = np.arange(0, total_len - win + 1, hop)
    env = np.array(
        [float(np.sqrt(np.mean(full[s : s + win] ** 2) + 1e-12)) for s in starts],
        dtype=np.float32,
    )
    active = env[env > 0.012]
    med_active = float(np.median(active)) if len(active) else float(np.median(env))
    sil_thr = max(0.007, min(0.022, med_active * 0.09))

    # Extract contiguous silent pause candidates [(mid_t, dur_s, min_rms), ...]
    cands = []
    in_sil = False
    sil_start = 0
    for idx_e, val in enumerate(env):
        if val < sil_thr and not in_sil:
            in_sil = True
            sil_start = idx_e
        elif val >= sil_thr and in_sil:
            in_sil = False
            if idx_e > sil_start:
                t0 = (starts[sil_start] + win // 2) / float(sr)
                t1 = (starts[idx_e - 1] + win // 2) / float(sr)
                dur = max(hop / float(sr), t1 - t0)
                if dur >= 0.07 and 0.35 <= (t0 + t1) * 0.5 <= total_dur - 0.35:
                    min_r = float(np.min(env[sil_start:idx_e]))
                    cands.append(((t0 + t1) * 0.5, dur, min_r))

    weights = [
        max(8, len(p)) + (8 if p.rstrip().endswith((".", "!", "?")) else 0)
        for p in phrases
    ]
    w_total = float(sum(weights))
    seg_fracs = [w / w_total for w in weights]
    cum_fracs = [sum(weights[: k + 1]) / w_total for k in range(n_phrases - 1)]

    # Supplement with local minimum-RMS valleys if fewer pauses were found than needed splits
    if len(cands) < n_phrases - 1:
        used_t = [c[0] for c in cands]
        for cf in cum_fracs:
            tc = cf * total_dur
            lo = max(0.35, tc - 0.20 * total_dur)
            hi = min(total_dur - 0.35, tc + 0.20 * total_dur)
            mask = (starts / float(sr) >= lo) & (starts / float(sr) <= hi)
            if np.any(mask):
                sub_idx = np.flatnonzero(mask)
                best_i = sub_idx[int(np.argmin(env[sub_idx]))]
                t_val = (starts[best_i] + win // 2) / float(sr)
                if all(abs(t_val - ut) > 0.20 for ut in used_t):
                    cands.append((t_val, 0.08, float(env[best_i])))
                    used_t.append(t_val)
        cands.sort(key=lambda c: c[0])

    n_cuts = n_phrases - 1
    chosen_cuts = None
    if len(cands) >= n_cuts:
        m = len(cands)
        INF = 1e12
        dp = np.full((n_cuts, m), INF, dtype=np.float64)
        parent = np.full((n_cuts, m), -1, dtype=np.int32)

        min_seg_0 = max(0.35, 0.30 * seg_fracs[0] * total_dur)
        for j, (t_j, dur_j, min_r_j) in enumerate(cands):
            if t_j < min_seg_0:
                continue
            global_err = abs((t_j / total_dur) - cum_fracs[0])
            seg_err = abs((t_j / total_dur) - seg_fracs[0])
            pause_bonus = -0.85 * min(dur_j, 1.2)
            rms_pen = 0.35 * (min_r_j / max(med_active, 1e-4))
            dp[0, j] = 2.5 * global_err + 3.0 * seg_err + pause_bonus + rms_pen

        for k in range(1, n_cuts):
            min_seg_k = max(0.35, 0.30 * seg_fracs[k] * total_dur)
            for j, (t_j, dur_j, min_r_j) in enumerate(cands):
                global_err = abs((t_j / total_dur) - cum_fracs[k])
                pause_bonus = -0.85 * min(dur_j, 1.2)
                rms_pen = 0.35 * (min_r_j / max(med_active, 1e-4))
                best_val = INF
                best_prev = -1
                for i_p in range(j):
                    if dp[k - 1, i_p] >= INF * 0.5:
                        continue
                    dt = t_j - cands[i_p][0]
                    if dt < min_seg_k:
                        continue
                    seg_err = abs((dt / total_dur) - seg_fracs[k])
                    cand_cost = dp[k - 1, i_p] + 2.5 * global_err + 3.0 * seg_err + pause_bonus + rms_pen
                    if cand_cost < best_val:
                        best_val = cand_cost
                        best_prev = i_p
                dp[k, j] = best_val
                parent[k, j] = best_prev

        min_tail = max(0.35, 0.30 * seg_fracs[-1] * total_dur)
        best_last_cost = INF
        best_last_j = -1
        for j in range(m):
            if dp[n_cuts - 1, j] >= INF * 0.5:
                continue
            rem = total_dur - cands[j][0]
            if rem < min_tail:
                continue
            tail_err = abs((rem / total_dur) - seg_fracs[-1])
            tot_cost = dp[n_cuts - 1, j] + 3.0 * tail_err
            if tot_cost < best_last_cost:
                best_last_cost = tot_cost
                best_last_j = j

        if best_last_j >= 0:
            idxs = [best_last_j]
            cur = best_last_j
            for k in range(n_cuts - 1, 0, -1):
                cur = int(parent[k, cur])
                idxs.append(cur)
            idxs.reverse()
            chosen_cuts = [cands[idx][0] for idx in idxs]

    if not chosen_cuts or len(chosen_cuts) != n_cuts:
        chosen_cuts = [cf * total_dur for cf in cum_fracs]

    bounds = [0] + [int(round(t * sr)) for t in chosen_cuts] + [total_len]
    segments = []
    for k in range(n_phrases):
        seg = _trim_silence_with_margin(full[bounds[k] : bounds[k + 1]], sr, pre_ms=35, post_ms=45)
        segments.append(seg)
    return segments


def _finalize_gemini_stanza(wav_np, stanza_raw, target_sr, stanza_splits):
    """Applies configured pitch-preserved Gemini speed (GEMINI_TTS_SPEED), soft edge fade, and split tracking."""
    if abs(GEMINI_TTS_SPEED - 1.0) > 0.01:
        wav_np = apply_rubberband_pitch_tempo_samples(
            wav_np, target_sr, pitch_st=0.0, tempo=GEMINI_TTS_SPEED
        )
    wav_np = apply_edge_fade(wav_np, sr=target_sr, fade_ms=4)
    _record_stanza_split(stanza_splits, stanza_raw, wav_np, target_sr)
    return wav_np


def generate_gemini_voiceover(phrase_stanzas, phrases):
    """
    Primary TTS engine: Gemini 3.8 Flash TTS (v1beta/interactions).
    Uses ONE single API request per video (`GEMINI_SINGLE_CALL=1` default) with inline `<long pause>`
    markers and silence-valley splitting so per-line video scenes & captions stay in exact sync.
    """
    global LAST_STANZA_SPLIT_OFFSETS
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not configured.")

    from scipy import signal as scipy_signal

    lava_runner, lava_backend = _get_lavasr_enhancer() if (GEMINI_USE_LAVASR and USE_LAVASR) else (None, "off")
    target_sr = 48000
    total_phrases = len(phrases)
    stanza_arrays = []
    stanza_splits = []

    if GEMINI_SINGLE_CALL:
        combined_text = "\n\n<long pause>\n\n".join(phrases)
        full_wav, sr_in, used_v, usage = _call_gemini_tts_phrase(
            GEMINI_API_KEY, combined_text, GEMINI_TTS_VOICE, allow_voice_lookup=True
        )
        print(
            f"Gemini Primary TTS -> 1 API call | model={GEMINI_TTS_MODEL} | voice={used_v} | "
            f"speed={GEMINI_TTS_SPEED:.2f}x | style='{GEMINI_TTS_STYLE or 'default'}' | "
            f"lavasr={GEMINI_USE_LAVASR} | usage={usage or {}}"
        )
        if lava_runner is not None:
            full_wav, out_sr = lava_runner(full_wav, sr_in)
            if int(out_sr) != target_sr:
                g = math.gcd(int(out_sr), target_sr)
                full_wav = scipy_signal.resample_poly(full_wav, target_sr // g, int(out_sr) // g).astype(np.float32)
        elif int(sr_in) != target_sr:
            g = math.gcd(int(sr_in), target_sr)
            full_wav = scipy_signal.resample_poly(full_wav, target_sr // g, int(sr_in) // g).astype(np.float32)

        raw_parts = _split_single_gemini_audio(full_wav, target_sr, phrases)
        for i, wav_np in enumerate(raw_parts):
            stanza_raw = phrase_stanzas[i] if phrase_stanzas and i < len(phrase_stanzas) else phrases[i]
            stanza_arrays.append(_finalize_gemini_stanza(wav_np, stanza_raw, target_sr, stanza_splits))
    else:
        print(
            f"Gemini Primary TTS (per-stanza mode) -> model={GEMINI_TTS_MODEL} | voice={GEMINI_TTS_VOICE} | "
            f"speed={GEMINI_TTS_SPEED:.2f}x | style='{GEMINI_TTS_STYLE or 'default'}' | lavasr={GEMINI_USE_LAVASR}"
        )
        active_voice = GEMINI_TTS_VOICE
        for i, phrase in enumerate(phrases):
            if i > 0 and GEMINI_TTS_DELAY > 0:
                time.sleep(GEMINI_TTS_DELAY)
            wav_np, sr_in, used_v, _ = _call_gemini_tts_phrase(
                GEMINI_API_KEY, phrase, active_voice, allow_voice_lookup=(i == 0)
            )
            active_voice = used_v
            if lava_runner is not None:
                wav_np, out_sr = lava_runner(wav_np, sr_in)
                if int(out_sr) != target_sr:
                    g = math.gcd(int(out_sr), target_sr)
                    wav_np = scipy_signal.resample_poly(wav_np, target_sr // g, int(out_sr) // g).astype(np.float32)
            elif int(sr_in) != target_sr:
                g = math.gcd(int(sr_in), target_sr)
                wav_np = scipy_signal.resample_poly(wav_np, target_sr // g, int(sr_in) // g).astype(np.float32)
            stanza_raw = phrase_stanzas[i] if phrase_stanzas and i < len(phrase_stanzas) else phrase
            stanza_arrays.append(_finalize_gemini_stanza(wav_np, stanza_raw, target_sr, stanza_splits))

    segments = []
    cumulative_samples = 0
    sentence_start_times = []
    sentence_end_times = []
    for i, (phrase, wav_np) in enumerate(zip(phrases, stanza_arrays)):
        sent_start_sec = round(VO_START_DELAY + (cumulative_samples / float(target_sr)), 2)
        sentence_start_times.append(sent_start_sec)
        print(f"Gemini stanza {i + 1}/{total_phrases} | Start={sent_start_sec:.2f}s | {phrase}")
        segments.append(wav_np)
        cumulative_samples += len(wav_np)
        sentence_end_times.append(round(VO_START_DELAY + (cumulative_samples / float(target_sr)), 2))

        if i < total_phrases - 1:
            next_is_final = (i + 1 == total_phrases - 1)
            ends_sentence = phrase.rstrip().endswith((".", "!", "?"))
            pause_sec = (FINAL_STANZA_PAUSE_SEC if next_is_final else STANZA_PAUSE_SEC) if ends_sentence else min(STANZA_PAUSE_SEC, 0.28)
            pause_samples = np.zeros(int(round(target_sr * pause_sec)), dtype=np.float32)
            segments.append(pause_samples)
            cumulative_samples += len(pause_samples)

    segments.append(np.zeros(int(round(target_sr * 0.05)), dtype=np.float32))
    sf.write("voice_raw.wav", np.concatenate(segments), target_sr, subtype="FLOAT")
    LAST_STANZA_SPLIT_OFFSETS = stanza_splits
    print(f"Gemini Primary TTS ({GEMINI_TTS_MODEL}, lavasr={lava_backend}) synthesis completed @ {target_sr} Hz.")
    return sentence_start_times, sentence_end_times


def generate_kokoro_voiceover(phrase_stanzas, phrases):
    """
    Synthesizes per-stanza blended Kokoro-82M speech, restores 48 kHz via LavaSR,
    applies Rubberband pitch/tempo (-0.5 st, 1.0x default), and tracks exact timestamps.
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
        wav_np = apply_edge_fade(wav_np, sr=target_sr, fade_ms=4)

        stanza_raw = phrase_stanzas[i] if phrase_stanzas and i < len(phrase_stanzas) else phrase
        _record_stanza_split(LAST_STANZA_SPLIT_OFFSETS, stanza_raw, wav_np, target_sr)
        segments.append(wav_np)
        cumulative_samples += len(wav_np)
        sentence_end_times.append(round(VO_START_DELAY + (cumulative_samples / float(target_sr)), 2))

        if i < total_phrases - 1:
            next_is_final = (i + 1 == total_phrases - 1)
            ends_sentence = phrase.rstrip().endswith((".", "!", "?"))
            if ends_sentence:
                pause_sec = FINAL_STANZA_PAUSE_SEC if next_is_final else STANZA_PAUSE_SEC
            else:
                pause_sec = min(STANZA_PAUSE_SEC, 0.28)
            pause_samples = np.zeros(int(round(target_sr * pause_sec)), dtype=np.float32)
            segments.append(pause_samples)
            cumulative_samples += len(pause_samples)

    segments.append(np.zeros(int(round(target_sr * 0.05)), dtype=np.float32))
    sf.write("voice_raw.wav", np.concatenate(segments), target_sr, subtype="FLOAT")
    print(f"Kokoro + LavaSR ({lava_backend}) voice synthesis completed @ {target_sr} Hz.")
    return sentence_start_times, sentence_end_times


def generate_voiceover(text):
    """Synthesizes Kokoro-82M + LavaSR speech and applies Pedalboard + R128 mastering."""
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

    used_engine = "kokoro"
    if TTS_PRIMARY == "gemini":
        try:
            sentence_start_times, sentence_end_times = generate_gemini_voiceover(
                phrase_stanzas, phrases
            )
            used_engine = "gemini"
        except Exception as e_gem:
            print(f"Gemini Primary TTS failed ({e_gem}); falling back to Kokoro + LavaSR...")
            LAST_STANZA_SPLIT_OFFSETS = []
            sentence_start_times, sentence_end_times = generate_kokoro_voiceover(
                phrase_stanzas, phrases
            )
    else:
        sentence_start_times, sentence_end_times = generate_kokoro_voiceover(
            phrase_stanzas, phrases
        )

    if not (os.path.exists("voice_raw.wav") and os.path.getsize("voice_raw.wav") > 2000):
        raise RuntimeError(f"{used_engine} voiceover generation did not produce a valid audio file.")

    # Broadcast Mastering:
    # - Gemini primary: preserve native Gemini voice timbre -> optional trim/fade -> dual-mono stereo -> -16 LUFS
    # - Kokoro secondary fallback: optional trim/fade -> Spotify Pedalboard ('nicole_adam_midnight') -> de-ess -> -16 LUFS
    raw_input = "voice_raw.wav"
    if VOICE_TRIM_START_SEC > 0 or VOICE_TRIM_END_SEC > 0 or VOICE_FADE_IN_MS > 0 or VOICE_FADE_OUT_MS > 0:
        raw_arr, raw_sr = sf.read(raw_input, dtype="float32")
        edited_arr = trim_and_fade_waveform(
            raw_arr, raw_sr,
            trim_start_sec=VOICE_TRIM_START_SEC,
            trim_end_sec=VOICE_TRIM_END_SEC,
            fade_in_ms=VOICE_FADE_IN_MS,
            fade_out_ms=VOICE_FADE_OUT_MS,
        )
        sf.write("voice_trimmed.wav", edited_arr, raw_sr, subtype="FLOAT")
        raw_input = "voice_trimmed.wav"

    if used_engine == "gemini":
        gem_master_sr = 48000
        gem_af = "aformat=sample_rates=48000:channel_layouts=mono,pan=stereo|c0=c0|c1=c0,loudnorm=I=-16.0:TP=-1.5:LRA=6.0"
        subprocess.run(
            [
                "ffmpeg", "-y", "-i", raw_input,
                "-af", gem_af,
                "-ar", str(gem_master_sr), "-ac", "2", "-c:a", "pcm_f32le", "voice.wav"
            ],
            check=True
        )
        print("Applied clean EBU R128 mastering (-16.0 LUFS @ 48000 Hz) for Gemini TTS primary.")
    else:
        effective_preset = PEDALBOARD_PRESET
        m_cfg = build_effective_master_cfg(effective_preset)
        deess_i = max(0.0, min(1.0, float(m_cfg.get("deess_i", 0.0))))
        target_lufs = float(m_cfg.get("lufs", -16.0))
        lra = float(m_cfg.get("lra", 6.0))
        master_sr = 48000 if USE_LAVASR else 44100

        post_filters = []
        if deess_i > 0.01 and effective_preset != "none":
            post_filters.append(f"deesser=i={deess_i:.2f}:m=0.38:f=0.50:s=o")
        post_filters.append("pan=stereo|c0=c0|c1=c0")
        if target_lufs < -1.0 and effective_preset != "none":
            post_filters.append(f"loudnorm=I={target_lufs:.1f}:TP=-1.5:LRA={lra:.1f}")
        post_af = ",".join(post_filters)

        pre_filters = []
        if VOICE_STRIP_SILENCE:
            pre_filters.extend([
                f"silenceremove=start_periods=1:start_duration=0.05:start_threshold={VOICE_SILENCE_DB:.1f}dB",
                "areverse",
                f"silenceremove=start_periods=1:start_duration=0.05:start_threshold={VOICE_SILENCE_DB:.1f}dB",
                "areverse",
            ])

        pb_done = False
        if USE_PEDALBOARD and effective_preset != "none":
            # Stage 1: Prepare float mono WAV at master sample rate (with optional silence strip) before Pedalboard
            pre_chain = [*pre_filters, f"aformat=sample_rates={master_sr}:channel_layouts=mono"]
            try:
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-i", raw_input,
                        "-af", ",".join(pre_chain),
                        "-ar", str(master_sr), "-ac", "1", "-c:a", "pcm_f32le",
                        "voice_pre.wav"
                    ],
                    check=True,
                    capture_output=True
                )
                # Stage 2: Spotify Pedalboard C++ studio EQ, compression, optional room, and limiter
                pb_done = apply_pedalboard_mastering(
                    "voice_pre.wav",
                    "voice_pb.wav",
                    preset=effective_preset,
                    room_amount=VOICE_ROOM,
                    cfg_override=m_cfg,
                )
            except Exception as e_pre:
                print(f"Pedalboard pre-stage skipped: {e_pre}")

        if pb_done:
            # Stage 3: FFmpeg de-esser -> dual-mono stereo -> EBU R128 loudnorm (stereo BEFORE loudnorm)
            subprocess.run(
                [
                    "ffmpeg", "-y", "-i", "voice_pb.wav",
                    "-af", post_af,
                    "-ar", str(master_sr), "-ac", "2", "-c:a", "pcm_f32le", "voice.wav"
                ],
                check=True
            )
        else:
            # Pure FFmpeg fallback chain driven from build_effective_master_cfg
            chain = [*pre_filters, f"aformat=sample_rates={master_sr}:channel_layouts=mono"]
            if effective_preset != "none":
                if float(m_cfg.get("hp", 20.0)) > 20.0:
                    chain.append(f"highpass=f={m_cfg['hp']:.0f}")
                if abs(float(m_cfg.get("ls_g", 0.0))) > 0.01:
                    chain.append(f"equalizer=f={m_cfg['ls_f']:.0f}:width_type=o:w=1.2:g={m_cfg['ls_g']:.1f}")
                if abs(float(m_cfg.get("mid_g", 0.0))) > 0.01:
                    chain.append(f"equalizer=f={m_cfg['mid_f']:.0f}:width_type=o:w={m_cfg['mid_q']:.1f}:g={m_cfg['mid_g']:.1f}")
                if abs(float(m_cfg.get("pres_g", 0.0))) > 0.01:
                    chain.append(f"equalizer=f={m_cfg['pres_f']:.0f}:width_type=o:w={m_cfg['pres_q']:.1f}:g={m_cfg['pres_g']:.1f}")
                if abs(float(m_cfg.get("hs_g", 0.0))) > 0.01:
                    chain.append(f"treble=g={m_cfg['hs_g']:.1f}:f={m_cfg['hs_f']:.0f}")
                if float(m_cfg.get("ratio", 1.0)) > 1.01:
                    chain.append(
                        f"acompressor=threshold={m_cfg['comp_thr']}:ratio={m_cfg['ratio']}:"
                        f"attack={m_cfg['att']:.0f}:release={m_cfg['rel']:.0f}:makeup={m_cfg['makeup']}"
                    )
                eff_room = max(0.0, min(0.6, VOICE_ROOM if VOICE_ROOM > 0 else float(m_cfg.get("room_wet", 0.0))))
                if eff_room > 0.005:
                    chain.append(f"aecho=0.9:0.9:40|85:{eff_room:.3f}|{eff_room / 2:.3f}")
            chain.extend(post_filters)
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
                        "-af", "pan=stereo|c0=c0|c1=c0,loudnorm=I=-16.0:TP=-1.5:LRA=6.0",
                        "-ar", str(master_sr), "-ac", "2", "-c:a", "pcm_f32le", "voice.wav"
                    ],
                    check=True
                )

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
    excluded = {
        "asmr.mp3", "voice.mp3", "voice_raw.mp3",
        "cloud_piano.mp3", "synth_piano.mp3",
        "ref.mp3", "ref.wav",
    }

    music_exts = (".mp3", ".wav", ".m4a", ".flac", ".ogg")
    folder_pools = {}
    for folder in ("music", "audio"):
        tracks = []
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
                        tracks.append(p)
        folder_pools[folder] = tracks

    music_folder_tracks = folder_pools["music"] or folder_pools["audio"]

    root_tracks = [
        f for f in sorted(glob.glob("*.mp3"), key=str.lower)
        if os.path.basename(f).lower() not in excluded
        and "voice_ref" not in os.path.basename(f).lower()
        and "classic_reader" not in os.path.basename(f).lower()
        and os.path.getsize(f) > 15_000
    ]

    track_mode = (MUSIC_TRACK or "rotate").strip().lower()
    if track_mode not in ("rotate", "random"):
        target_norm = MUSIC_TRACK.strip().replace("\\", "/").lower()
        target_base = target_norm.rsplit("/", 1)[-1]
        for tr in (music_folder_tracks + root_tracks):
            tr_norm = tr.replace("\\", "/").lower()
            if os.path.basename(tr_norm) == target_base or tr_norm == target_norm:
                print(f"Music pool ({len(music_folder_tracks or root_tracks)} tracks): pinned '{tr}'")
                return tr

    # Prioritize `music/` pool before legacy root overrides (`piano.mp3` / `bgm.mp3`)
    custom_tracks = music_folder_tracks
    if not custom_tracks:
        for filename in ["piano.mp3", "bgm.mp3", "audio/piano.mp3", "audio/default.mp3"]:
            if os.path.exists(filename) and os.path.getsize(filename) > 10_000:
                print(f"Using legacy piano fallback: {filename}")
                return filename
        custom_tracks = root_tracks

    if custom_tracks:
        if track_mode == "random":
            chosen_custom = random.choice(custom_tracks)
            print(f"Music pool ({len(custom_tracks)} tracks, random): selected '{chosen_custom}'")
            return chosen_custom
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
    motion_zoom=0.016,
    is_image=False,
):
    """
    Builds per-scene slow-motion (`setpts` + blended `framerate=fps=30`) and ultra-slow
    bidirectional camera breathing/float (`zoompan d=1`) so backgrounds never distract.
    """
    pts_prefix = "" if is_image else f"setpts={pts_mult:.4f}*(PTS-STARTPTS),"
    fps_stage = "framerate=fps=30" if (not is_image and pts_mult > 1.05) else "fps=30"
    if not motion_enabled or motion_zoom <= 0.005:
        return (
            f"[{input_idx}:v]{pts_prefix}{fps_stage},"
            f"scale=1080:1920:force_original_aspect_ratio=increase,"
            f"crop=1080:1920,setsar=1,format=yuv420p,"
            f"trim=duration={seg_dur:.3f},setpts=PTS-STARTPTS[sv{input_idx}]"
        )

    dz = max(0.008, min(0.045, float(motion_zoom)))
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
        f"[{input_idx}:v]{pts_prefix}{fps_stage},"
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
        if not is_img and clip_dur > 0.4:
            pts_mult = max(BG_SLOW_FACTOR, min(2.40, seg_dur / clip_dur)) if clip_dur < seg_dur else BG_SLOW_FACTOR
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
    lead_skip = min(detect_music_active_start(piano_file), max(0.0, piano_duration - 5.0))
    if (MUSIC_TRACK or "rotate").strip().lower() == "random" and piano_duration > total_duration + lead_skip + 4:
        piano_start = random.uniform(lead_skip, piano_duration - total_duration - 2.0)
    else:
        piano_start = lead_skip
    print(f"Music bed: '{piano_file}' | start={piano_start:.2f}s (lead_skip={lead_skip:.2f}s) | gain={MUSIC_GAIN_DB:+.1f} dB")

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
    mix_sr = 48000 if USE_LAVASR else 44100

    # Studio Audio Mix: Voice (-16 LUFS @ 48 kHz) + 0.4s Pre-roll + -21 dB music bed with gentle ~3.5-4 dB ducking
    duck_chain = (
        f"[piano_eq][voice_sc]sidechaincompress=threshold=0.055:ratio=1.5:attack=35:release=220[piano_ducked];"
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
        f"Primary TTS: {TTS_PRIMARY} (model={GEMINI_TTS_MODEL}, voice={GEMINI_TTS_VOICE}, speed={GEMINI_TTS_SPEED}x) | "
        f"Fallback: Kokoro-82M + LavaSR ({USE_LAVASR}) | Blend: {KOKORO_BLEND} | Speed: {KOKORO_SPEED}x | "
        f"Pitch: {VOICE_PITCH_SEMITONES:+.1f}st | Tempo: {VOICE_TEMPO:.2f}x | "
        f"Pedalboard: {USE_PEDALBOARD} ({PEDALBOARD_PRESET})"
    )

    print("\nSTEP 1: Generating voiceover...")
    sentence_start_times, sentence_end_times, spoken_phrases = generate_voiceover(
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
