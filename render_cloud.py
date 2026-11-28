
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

from pathlib import Path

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

row_id = str(payload.get("row_id", "1")).strip()
title = str(payload.get("title", "Daily Calm")).strip()

niche = str(
    payload.get("niche", "rain")
).lower().strip()

overlay_text = str(
    payload.get(
        "overlay_text",
        "Peace comes from within.\nDo not seek it without."
    )
).strip()

search_keyword = str(
    payload.get(
        "search_keyword",
        "rain drops window dark night"
    )
).strip()

caption = str(
    payload.get(
        "caption",
        "Take a deep breath and relax. #relaxing #asmr"
    )
).strip()


PIXABAY_API_KEY = os.environ.get("PIXABAY_API_KEY", "").strip()
FREESOUND_API_KEY = os.environ.get("FREESOUND_API_KEY", "").strip()
MAKE_WEBHOOK_URL = os.environ.get("MAKE_WEBHOOK_URL", "").strip()


# ============================================================================
# 3. ENVIRONMENT HELPERS
# ============================================================================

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


# ============================================================================
# 4. VOICE GENERATION SETTINGS
# ============================================================================
#
# TARGET DELIVERY:
#
#   Warm, mature male narration
#   Calm, intimate storytelling
#   Slightly deep and resonant voice
#   Deliberate pacing
#   Natural breath and sentence pauses
#   Subtle emotional expression
#   No exaggerated theatrical delivery
#
# IMPORTANT:
#
# Use Chatterbox Standard for better control over expressive delivery.
#
# VOICE_MODEL=standard
#
# Standard downloads larger model weights than Turbo and is slower on CPU.
# ============================================================================

VOICE_MODEL = os.environ.get(
    "VOICE_MODEL", "standard"
).strip().lower()


# Chatterbox Standard controls

VOICE_TEMPERATURE = _env_float(
    "VOICE_TEMPERATURE", 0.72
)

VOICE_EXAGGERATION = _env_float(
    "VOICE_EXAGGERATION", 0.36
)

VOICE_CFG_WEIGHT = _env_float(
    "VOICE_CFG_WEIGHT", 0.45
)


# Number of generated takes per stanza

VOICE_CANDIDATES = max(
    1,
    _env_int("VOICE_CANDIDATES", 2)
)

VOICE_SEED = _env_int(
    "VOICE_SEED", 1234
)


# Strict voice matching:
# 0 = do not switch to a different voice if cloning fails
# 1 = allow Edge-TTS fallback

ALLOW_VOICE_FALLBACK = (
    os.environ.get("ALLOW_VOICE_FALLBACK", "0").strip() == "1"
)


# Used only if voice reference is not available and fallback is enabled.

DEFAULT_VOICE_GENDER = str(
    payload.get("voice_preset", "male")
).strip().lower()


# Reference speaker similarity report

VOICE_REPORT = (
    os.environ.get("VOICE_REPORT", "1").strip() != "0"
)


# ============================================================================
# 5. VOICE REFERENCE SETTINGS
# ============================================================================

VOICE_REFERENCE_FILE = os.environ.get(
    "VOICE_REFERENCE_FILE", ""
).strip()


REFERENCE_CANDIDATES = [

    # Your newly uploaded reference
    "voice_ref - Copy (3).mp3",

    # Standard reference filenames
    "voice_ref.mp3",
    "voice_ref.wav",

    # Other supported reference filenames
    "voice_ref_clean.wav",
    "voice_ref_clean.mp3",
    "voice_ref.m4a",

    "ref.wav",
    "ref.mp3",

    # Audio folders
    "audio/voice_ref - Copy (3).mp3",
    "audio/voice_ref.wav",
    "audio/voice_ref.mp3",
]


# ============================================================================
# 6. PACING AND NATURAL DELIVERY
# ============================================================================

# 1.00 = original generated speed
# 0.94 = 6% slower without changing pitch

VOICE_SPEED = min(
    1.0,
    max(
        0.6,
        _env_float("VOICE_SPEED", 0.94)
    )
)


# Pause between separate stanzas

STANZA_PAUSE_SEC = _env_float(
    "STANZA_PAUSE_SEC", 1.05
)

# Longer pause before final stanza

FINAL_STANZA_PAUSE_SEC = _env_float(
    "FINAL_PAUSE_SEC", 1.45
)


# ============================================================================
# 7. VOICE MASTERING
# ============================================================================

# Gentle spectral correction.
# Avoid heavy EQ because it can change the character of the cloned voice.

SPECTRAL_MATCH_STRENGTH = _env_float(
    "SPECTRAL_MATCH_STRENGTH", 0.35
)

SPECTRAL_MATCH_MAX_DB = 2.5


# No artificial room echo by default.

VOICE_ROOM = max(
    0.0,
    min(
        0.3,
        _env_float("VOICE_ROOM", 0.0)
    )
)


# ============================================================================
# 8. STUDIO VIDEO AND AUDIO SETTINGS
# ============================================================================

VO_START_DELAY = 0.30

EXTRA_TAIL_SECONDS = 2.8

AUDIO_FADE_DURATION = 1.50

VIDEO_FADE_DURATION = 0.35

ASMR_VOLUME = 0.05


# ============================================================================
# 9. VISUAL FILTERING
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
# 10. FONT DOWNLOAD
# ============================================================================

def ensure_assets():
    """
    Downloads a poetic serif font for video text.
    """

    font_path = "PoetrySerif.ttf"

    if (
        not os.path.exists(font_path)
        or os.path.getsize(font_path) < 40000
    ):

        font_urls = [

            "https://raw.githubusercontent.com/google/fonts/main/ofl/crimsontext/CrimsonText-Regular.ttf",

            "https://raw.githubusercontent.com/google/fonts/main/ofl/lora/Lora%5Bwght%5D.ttf",

            "https://raw.githubusercontent.com/google/fonts/main/ofl/cormorantgaramond/CormorantGaramond%5Bwght%5D.ttf"

        ]

        for f_url in font_urls:

            try:

                r = requests.get(
                    f_url,
                    timeout=25
                )

                if (
                    r.status_code == 200
                    and len(r.content) > 40000
                ):

                    with open(font_path, "wb") as f:
                        f.write(r.content)

                    print("Downloaded poetic serif font.")

                    break

            except Exception as e:

                print(f"Font download skipped: {e}")


def get_font_for_text(line_text):

    if re.search(
        r'[\u3040-\u30ff\u4e00-\u9fff]',
        line_text
    ):

        for p in [

            "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",

            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",

            "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc"

        ]:

            if os.path.exists(p):
                return p


    if re.search(
        r'[\u0900-\u097f]',
        line_text
    ):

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

        if (
            os.path.exists(path)
            and os.path.getsize(path) > 20000
        ):

            return path


    return "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"


# ============================================================================
# 11. TEXT FORMATTING
# ============================================================================

def wrap_stanza_lines(raw_line, width=28):

    has_dev = bool(
        re.search(r'[\u0900-\u097f]', raw_line)
    )

    has_lat = bool(
        re.search(r'[A-Za-z]', raw_line)
    )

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

                out_lines.extend(
                    textwrap.wrap(p, width=width)
                )

        return out_lines


    return textwrap.wrap(
        raw_line,
        width=width
    )


def strip_audio_tags(text):

    cleaned = PARALINGUISTIC_TAG_RE.sub(
        "",
        text
    )

    return re.sub(
        r'[ \t]{2,}',
        ' ',
        cleaned
    ).strip()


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


    raw_lines = [
        line.strip()
        for line in cleaned.split("\n")
        if line.strip()
    ]


    # A single-line quote containing several sentences
    # is separated into individual visual stanzas.

    if len(raw_lines) == 1 and ". " in cleaned:

        sentences = [
            s.strip()
            for s in re.split(
                r'(?<=[.!?])\s+',
                cleaned
            )
            if s.strip()
        ]

        return sentences


    # Multiple paragraphs are separated by blank lines.

    return [
        s.strip()
        for s in re.split(
            r'\n\s*\n',
            cleaned
        )
        if s.strip()
    ]


def prepare_poetic_lines(
    text,
    sentence_start_times=None
):

    stanzas = [
        strip_audio_tags(s)
        for s in split_stanzas(text)
    ]

    line_height = 60
    stanza_gap = 40

    current_y = 0

    line_items = []

    file_idx = 0


    for s_idx, stanza in enumerate(stanzas):

        if (
            sentence_start_times
            and s_idx < len(sentence_start_times)
        ):

            stanza_base_t = sentence_start_times[s_idx]

        elif sentence_start_times:

            stanza_base_t = (
                sentence_start_times[-1]
                + (
                    (s_idx - len(sentence_start_times) + 1)
                    * 3.0
                )
            )

        else:

            stanza_base_t = (
                VO_START_DELAY + (s_idx * 3.0)
            )


        line_in_stanza = 0


        for subline in stanza.split("\n"):

            subline = subline.strip()

            if not subline:
                continue


            wrapped = wrap_stanza_lines(
                subline,
                width=28
            )


            for w_line in wrapped:

                fname = f"quote_line_{file_idx}.txt"

                with open(
                    fname,
                    "w",
                    encoding="utf-8",
                    newline="\n"
                ) as f:

                    f.write(w_line.strip())


                is_opening_hook = (s_idx == 0)


                line_items.append({

                    "fname": fname,

                    "rel_y": current_y,

                    "fontfile": get_font_for_text(w_line),

                    "start_t": (
                        0.00
                        if is_opening_hook
                        else round(
                            stanza_base_t
                            + (line_in_stanza * 0.28),
                            2
                        )
                    ),

                    "instant_hook": is_opening_hook

                })


                current_y += line_height

                file_idx += 1

                line_in_stanza += 1


        if s_idx < len(stanzas) - 1:

            current_y += stanza_gap


    total_height = max(
        line_height,
        current_y - line_height
    )

    return line_items, total_height


# ============================================================================
# 12. AUDIO UTILITIES
# ============================================================================

def get_duration(filename):

    try:

        cmd = [

            "ffprobe",

            "-v", "error",

            "-show_entries", "format=duration",

            "-of", "default=noprint_wrappers=1:nokey=1",

            filename

        ]

        return float(
            subprocess.check_output(cmd).decode().strip()
        )

    except Exception:

        return 10.0


def apply_edge_fade(
    samples,
    sr=24000,
    fade_ms=25
):

    audio = np.asarray(
        samples,
        dtype=np.float32
    ).copy()

    n = min(
        int(sr * fade_ms / 1000.0),
        len(audio) // 4
    )

    if n > 1:

        audio[:n] *= np.linspace(
            0.0,
            1.0,
            n,
            dtype=np.float32
        )

        audio[-n:] *= np.linspace(
            1.0,
            0.0,
            n,
            dtype=np.float32
        )

    return audio


# ============================================================================
# 13. VOICE REFERENCE DETECTION
# ============================================================================

def find_reference_file():

    candidates = []

    if VOICE_REFERENCE_FILE:

        candidates.append(
            VOICE_REFERENCE_FILE
        )

    candidates.extend(
        REFERENCE_CANDIDATES
    )


    for candidate in candidates:

        if (
            os.path.isfile(candidate)
            and os.path.getsize(candidate) > 5000
        ):

            return candidate


    return None


# ============================================================================
# 14. REFERENCE AUDIO PREPARATION
# ============================================================================

def prepare_reference_voice_clip():

    """
    Prepares the uploaded reference recording.

    IMPORTANT CHANGES:

    1. Does not remove pauses throughout the recording.
    2. Does not apply artificial EQ.
    3. Does not apply compression or de-essing.
    4. Preserves the original voice character.
    5. Converts to 24 kHz mono WAV for Chatterbox.

    The model handles the conditioning duration internally.
    """

    found = find_reference_file()

    out = "voice_ref_24k.wav"


    if found:

        print(
            f"Using voice reference: {found}"
        )


        # Preserve the entire recording, including natural pauses.

        try:

            subprocess.run(

                [

                    "ffmpeg",

                    "-y",

                    "-i", found,

                    "-vn",

                    "-t", "20",

                    "-af", "anull",

                    "-ar", "24000",

                    "-ac", "1",

                    "-c:a", "pcm_s16le",

                    out

                ],

                check=True,

                capture_output=True

            )


            dur = get_duration(out)


            if (
                os.path.exists(out)
                and os.path.getsize(out) > 5000
                and dur > 5.5
            ):

                print(
                    f"Reference ready: {out} ({dur:.2f}s)"
                )

                return out


        except Exception as e:

            print(
                f"Reference preparation failed: {e}"
            )


        raise RuntimeError(
            "Voice reference could not be prepared or is too short. "
            "Please check the reference MP3 file."
        )


    if not ALLOW_VOICE_FALLBACK:

        raise FileNotFoundError(

            "No voice reference found. Upload "
            "'voice_ref - Copy (3).mp3' or rename it to "
            "'voice_ref.mp3' in the repository root."
        )


    # Optional fallback reference generation.

    try:

        import edge_tts

        is_female = (
            "female" in DEFAULT_VOICE_GENDER
        )

        seed_voice = (
            "en-US-AvaMultilingualNeural"
            if is_female
            else "en-GB-RyanNeural"
        )


        seed_text = (

            "Sometimes the quietest moments in life "
            "carry the deepest meaning. "

            "Take a slow breath, let the noise fade away, "
            "and listen closely to what your heart "
            "has been trying to tell you."

        )


        print(
            f"Creating temporary reference using {seed_voice}"
        )


        communicate = edge_tts.Communicate(

            seed_text,

            voice=seed_voice,

            rate="-8%",

            pitch="-2Hz"

        )


        asyncio.run(
            communicate.save("seed_ref.mp3")
        )


        subprocess.run(

            [

                "ffmpeg",

                "-y",

                "-i", "seed_ref.mp3",

                "-ar", "24000",

                "-ac", "1",

                "-c:a", "pcm_s16le",

                out

            ],

            check=True

        )


        if (
            os.path.exists(out)
            and os.path.getsize(out) > 5000
        ):

            return out


    except Exception as e:

        print(
            f"Automatic reference creation failed: {e}"
        )


    return None


# ============================================================================
# 15. SPEAKER EMBEDDING AND SIMILARITY
# ============================================================================

def _unit(v):

    v = np.asarray(
        v,
        dtype=np.float32
    ).reshape(-1)

    n = float(
        np.linalg.norm(v)
    )

    return (
        v / n
        if n > 0
        else v
    )


def load_reference_embedding(
    tts_model,
    ref_clip
):

    try:

        import librosa

        ref16, _ = librosa.load(
            ref_clip,
            sr=16000
        )

        emb = tts_model.ve.embeds_from_wavs(

            [ref16],

            sample_rate=16000,

            as_spk=True

        )

        return _unit(emb)

    except Exception as e:

        print(
            f"Reference embedding skipped: {e}"
        )

        return None


def voice_similarity(
    tts_model,
    ref_emb,
    wav_np,
    sr
):

    if ref_emb is None:
        return None


    try:

        import librosa

        w16 = (

            librosa.resample(
                wav_np.astype(np.float32),
                orig_sr=sr,
                target_sr=16000
            )

            if sr != 16000

            else wav_np.astype(np.float32)

        )


        emb = tts_model.ve.embeds_from_wavs(

            [w16],

            sample_rate=16000,

            as_spk=True

        )


        return float(
            np.dot(
                ref_emb,
                _unit(emb)
            )
        )


    except Exception as e:

        print(
            f"Similarity calculation skipped: {e}"
        )

        return None


# ============================================================================
# 16. SPEECH SPECTRAL ANALYSIS
# ============================================================================

MATCH_BAND_CENTERS = [

    100,
    160,
    250,
    400,
    630,
    1000,
    1600,
    2500,
    4000,
    6300,
    8000

]


def _speech_band_levels(path):

    y, sr = sf.read(
        path,
        dtype="float32"
    )

    if y.ndim > 1:

        y = y.mean(axis=1)


    n_fft = 2048

    hop = 512


    if len(y) < n_fft * 4:

        return None


    win = np.hanning(
        n_fft
    ).astype(np.float32)


    frames = (
        np.lib.stride_tricks.sliding_window_view(
            y,
            n_fft
        )[::hop]
        * win
    )


    power = np.abs(
        np.fft.rfft(
            frames,
            axis=1
        )
    ) ** 2


    frame_energy = power.sum(
        axis=1
    )

    peak = float(
        frame_energy.max()
    )


    if peak <= 0:
        return None


    keep = (
        frame_energy
        > peak * 10 ** (-3.5)
    )


    if int(keep.sum()) < 10:

        return None


    ltas = power[keep].mean(
        axis=0
    )


    freqs = np.fft.rfftfreq(
        n_fft,
        1.0 / sr
    )


    levels = {}


    for fc in MATCH_BAND_CENTERS:

        lo = fc / (2 ** 0.5)

        hi = fc * (2 ** 0.5)


        if hi > (sr / 2) * 0.95:

            continue


        sel = (
            (freqs >= lo)
            & (freqs < hi)
        )


        if sel.any():

            levels[fc] = 10.0 * np.log10(

                float(
                    ltas[sel].mean()
                ) + 1e-12

            )


    return levels


def build_spectral_match_filter(
    ref_path,
    gen_path
):

    if SPECTRAL_MATCH_STRENGTH <= 0:

        return ""


    try:

        ref = _speech_band_levels(
            ref_path
        )

        gen = _speech_band_levels(
            gen_path
        )


        if not ref or not gen:

            return ""


        common = [

            f for f in MATCH_BAND_CENTERS

            if f in ref and f in gen

        ]


        if len(common) < 5:

            return ""


        raw_diffs = {

            f: ref[f] - gen[f]

            for f in common

        }


        offset = float(
            np.median(
                list(raw_diffs.values())
            )
        )


        filters = []


        for f in common:

            diff = raw_diffs[f] - offset


            gain = float(

                np.clip(

                    diff * SPECTRAL_MATCH_STRENGTH,

                    -SPECTRAL_MATCH_MAX_DB,

                    SPECTRAL_MATCH_MAX_DB

                )

            )


            print(

                f"Tone match {f} Hz: "
                f"{gain:+.2f} dB"

            )


            if abs(gain) >= 0.4:

                filters.append(

                    f"equalizer=f={f}:"
                    f"width_type=o:w=0.8:"
                    f"g={gain:.2f}"

                )


        return ",".join(filters)


    except Exception as e:

        print(
            f"Spectral matching skipped: {e}"
        )

        return ""


# ============================================================================
# 17. PITCH ANALYSIS
# ============================================================================

def median_pitch_hz(path):

    try:

        import librosa

        y, sr = librosa.load(
            path,
            sr=16000
        )

        f0, _, _ = librosa.pyin(

            y,

            fmin=50,

            fmax=350,

            sr=sr

        )


        f0 = f0[
            ~np.isnan(f0)
        ]


        return (
            float(np.median(f0))
            if len(f0)
            else None
        )


    except Exception:

        return None


def pitch_variation(wav, sr):

    """
    Measures natural pitch variation.

    This is used as a secondary selection criterion.
    Speaker identity remains the primary criterion.
    """

    try:

        import librosa

        w = (

            librosa.resample(
                wav.astype(np.float32),
                orig_sr=sr,
                target_sr=16000
            )

            if sr != 16000

            else wav.astype(np.float32)

        )


        f0 = librosa.yin(

            w,

            fmin=60,

            fmax=300,

            sr=16000,

            frame_length=1024

        )


        rms = librosa.feature.rms(

            y=w,

            frame_length=1024,

            hop_length=256

        )[0]


        n = min(
            len(f0),
            len(rms)
        )


        f0 = f0[:n]

        rms = rms[:n]


        if not n:
            return 0.0


        ok = (

            (rms > 0.1 * rms.max())

            & (f0 > 62)

            & (f0 < 295)

        )


        if int(ok.sum()) < 20:

            return 0.0


        lf = np.log(
            f0[ok]
        )


        return float(

            np.percentile(lf, 95)
            - np.percentile(lf, 5)

        )


    except Exception:

        return 0.0


# ============================================================================
# 18. NATURAL SPEED ADJUSTMENT
# ============================================================================

def slow_down(
    samples,
    sr,
    speed
):

    """
    Slows down audio without changing pitch.

    Rubberband is preferred because it preserves formants.
    FFmpeg atempo is used as fallback.
    """

    if speed >= 0.995:

        return samples


    try:

        sf.write(

            "_slow_in.wav",

            samples.astype(np.float32),

            sr

        )


        filters = [

            (
                f"rubberband=tempo={speed:.3f}:"
                "formant=preserved:transients=smooth"
            ),

            f"atempo={speed:.3f}"

        ]


        for af in filters:

            try:

                subprocess.run(

                    [

                        "ffmpeg",

                        "-y",

                        "-i", "_slow_in.wav",

                        "-af", af,

                        "_slow_out.wav"

                    ],

                    check=True,

                    capture_output=True

                )


                out, _ = sf.read(

                    "_slow_out.wav",

                    dtype="float32"

                )


                if out.ndim > 1:

                    out = out.mean(axis=1)


                return out


            except Exception as e:

                print(
                    f"Speed filter skipped: {e}"
                )


    except Exception as e:

        print(
            f"Speed adjustment skipped: {e}"
        )


    return samples


# ============================================================================
# 19. VOICEOVER TEXT PREPARATION
# ============================================================================

def prepare_tts_text(text):

    """
    Keeps meaningful punctuation and removes non-spoken tags.

    Each complete stanza is generated in one pass.
    This helps avoid the disconnected delivery that can occur
    when every sentence starts a fresh TTS generation.
    """

    text = strip_audio_tags(text)

    text = (
        text.replace("…", "...")
        .replace("\u2014", ", ")
        .replace("\u2013", ", ")
    )

    text = re.sub(
        r"\s+",
        " ",
        text
    ).strip()

    return text


# ============================================================================
# 20. MAIN CHATTERBOX VOICE GENERATOR
# ============================================================================

def generate_chatterbox_voiceover(text):

    """
    Generates narration using the uploaded reference voice.

    KEY IMPROVEMENTS:

    1. Chatterbox Standard is the default.
    2. The reference recording is preserved without silence removal.
    3. Speaker conditionals are prepared once.
    4. Complete stanzas are synthesized in one pass.
    5. Multiple candidate takes are compared by speaker similarity.
    6. Pitch variation is used only as a secondary criterion.
    7. Speech speed is adjusted without changing pitch.
    8. Stanza timestamps are returned for visual synchronization.
    """

    ensure_assets()


    raw_stanzas = split_stanzas(
        text
    )


    phrases = [

        prepare_tts_text(
            s.replace("\n", " ")
        )

        for s in raw_stanzas

    ]


    phrases = [
        p for p in phrases if p
    ]


    if not phrases:

        phrases = [

            "Peace comes from within.",

            "Do not seek it without."

        ]


    ref_clip = prepare_reference_voice_clip()


    sentence_start_times = []

    raw_generated = False

    similarities = []


    # ------------------------------------------------------------------------
    # 1. LOAD CHATTERBOX
    # ------------------------------------------------------------------------

    try:

        if VOICE_MODEL not in ("standard", "turbo"):

            raise ValueError(
                "VOICE_MODEL must be standard or turbo."
            )


        use_standard = (
            VOICE_MODEL == "standard"
        )


        if use_standard:

            from chatterbox.tts import ChatterboxTTS

            print(
                "Loading Chatterbox Standard on CPU..."
            )

            tts_model = ChatterboxTTS.from_pretrained(
                device="cpu"
            )


        else:

            from chatterbox.tts_turbo import ChatterboxTurboTTS

            print(
                "Loading Chatterbox Turbo on CPU..."
            )

            tts_model = ChatterboxTurboTTS.from_pretrained(
                device="cpu"
            )


        sr = int(
            getattr(
                tts_model,
                "sr",
                24000
            )
        )


        # --------------------------------------------------------------------
        # 2. PREPARE SPEAKER CONDITIONING ONCE
        # --------------------------------------------------------------------

        ref_emb = None


        if ref_clip and os.path.exists(ref_clip):

            print(
                "Preparing reference speaker conditionals..."
            )


            if use_standard:

                tts_model.prepare_conditionals(

                    ref_clip,

                    exaggeration=VOICE_EXAGGERATION

                )


            else:

                tts_model.prepare_conditionals(

                    ref_clip,

                    norm_loudness=True

                )


            ref_emb = load_reference_embedding(

                tts_model,

                ref_clip

            )


        else:

            print(
                "WARNING: Chatterbox will use its default voice."
            )


        # --------------------------------------------------------------------
        # 3. GENERATION PARAMETERS
        # --------------------------------------------------------------------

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

        total_phrases = len(phrases)

        pause_rng = random.Random(
            VOICE_SEED
        )


        # --------------------------------------------------------------------
        # 4. GENERATE COMPLETE STANZAS
        # --------------------------------------------------------------------

        for i, phrase in enumerate(phrases):

            sent_start_sec = round(

                VO_START_DELAY
                + (cumulative_samples / float(sr)),

                2

            )


            sentence_start_times.append(
                sent_start_sec
            )


            print(
                f"\nGenerating stanza {i + 1}/{total_phrases}"
            )

            print(
                f"Start: {sent_start_sec:.2f}s"
            )

            print(
                f"Text: {phrase}"
            )


            n_takes = (

                VOICE_CANDIDATES

                if ref_emb is not None

                else 1

            )


            takes = []


            # Generate one continuous recording per stanza.

            for c in range(n_takes):

                if torch is not None:

                    torch.manual_seed(

                        VOICE_SEED
                        + i * 101
                        + c * 13

                    )


                wav_tensor = tts_model.generate(

                    phrase,

                    **gen_kwargs

                )


                wav_np = (

                    wav_tensor

                    .squeeze()

                    .detach()

                    .cpu()

                    .numpy()

                    .astype(np.float32)

                )


                if wav_np.ndim > 1:

                    wav_np = wav_np.mean(
                        axis=0
                    )


                if len(wav_np) < int(sr * 0.25):

                    raise RuntimeError(
                        "Generated speech segment is unexpectedly short."
                    )


                # Keep the generated natural leading/trailing
                # pauses instead of aggressively trimming silence.

                score = voice_similarity(

                    tts_model,

                    ref_emb,

                    wav_np,

                    sr

                )


                var = pitch_variation(

                    wav_np,

                    sr

                ) if n_takes > 1 else 0.0


                print(

                    f"Take {c + 1}/{n_takes}: "

                    f"similarity={score if score is None else round(score, 4)}, "

                    f"pitch variation={var:.3f}"

                )


                takes.append(

                    (wav_np, score, var)

                )


            # ----------------------------------------------------------------
            # 5. CHOOSE BEST TAKE
            # ----------------------------------------------------------------

            scored = [

                t for t in takes

                if t[1] is not None

            ]


            if scored:

                top = max(
                    t[1] for t in scored
                )


                # Similarity is the primary selection factor.
                # Pitch variety breaks close ties.

                close = [

                    t for t in scored

                    if t[1] >= top - 0.01

                ]


                best_wav, best_score, best_var = max(

                    close,

                    key=lambda t: t[2]

                )


                similarities.append(
                    best_score
                )


                print(

                    f"Selected take: "

                    f"similarity={best_score:.4f}, "

                    f"pitch variation={best_var:.3f}"

                )


            else:

                best_wav = takes[0][0]


            # ----------------------------------------------------------------
            # 6. NATURAL PACING
            # ----------------------------------------------------------------

            best_wav = slow_down(

                best_wav,

                sr,

                VOICE_SPEED

            )


            best_wav = apply_edge_fade(

                best_wav,

                sr=sr,

                fade_ms=25

            )


            segments.append(
                best_wav
            )


            cumulative_samples += len(
                best_wav
            )


            # ----------------------------------------------------------------
            # 7. PAUSE BETWEEN STANZAS
            # ----------------------------------------------------------------

            if i < total_phrases - 1:

                next_is_final = (

                    i + 1 == total_phrases - 1

                )


                pause_sec = (

                    FINAL_STANZA_PAUSE_SEC

                    if next_is_final

                    else STANZA_PAUSE_SEC

                )


                pause_sec *= pause_rng.uniform(
                    0.94,
                    1.06
                )


                pause_samples = np.zeros(

                    int(sr * pause_sec),

                    dtype=np.float32

                )


                segments.append(
                    pause_samples
                )


                cumulative_samples += len(
                    pause_samples
                )


        # Final natural tail

        segments.append(

            np.zeros(
                int(sr * 0.50),
                dtype=np.float32
            )

        )


        complete_audio = np.concatenate(
            segments
        )


        sf.write(

            "voice_raw.wav",

            complete_audio,

            sr

        )


        if (
            os.path.exists("voice_raw.wav")
            and os.path.getsize("voice_raw.wav") > 2000
        ):

            print(
                "\nChatterbox voice generation completed."
            )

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

                f"Chatterbox voice cloning failed: {e}. "

                "Strict voice matching is enabled. "

                "Check the reference recording, installed "
                "Chatterbox version, and model resources. "

                "Set ALLOW_VOICE_FALLBACK=1 to permit "
                "Edge-TTS fallback."

            ) from e


        print(
            f"Chatterbox error: {e}"
        )

        print(
            "Attempting Edge-TTS fallback..."
        )


    # =========================================================================
    # 21. EDGE-TTS FALLBACK
    # =========================================================================

    if not raw_generated and ALLOW_VOICE_FALLBACK:

        sentence_start_times = []


        try:

            import edge_tts


            is_female = (
                "female" in DEFAULT_VOICE_GENDER
            )


            fb_voice = (

                "en-US-AvaMultilingualNeural"

                if is_female

                else "en-GB-RyanNeural"

            )


            clean_fb = " ... ".join(
                phrases
            )


            print(
                f"Using Edge-TTS fallback: {fb_voice}"
            )


            communicate = edge_tts.Communicate(

                clean_fb,

                voice=fb_voice,

                rate="-8%",

                pitch="-2Hz"

            )


            asyncio.run(
                communicate.save("voice_edge.mp3")
            )


            subprocess.run(

                [

                    "ffmpeg",

                    "-y",

                    "-i", "voice_edge.mp3",

                    "-ar", "24000",

                    "-ac", "1",

                    "voice_raw.wav"

                ],

                check=True

            )


            if (
                os.path.exists("voice_raw.wav")
                and os.path.getsize("voice_raw.wav") > 2000
            ):

                raw_generated = True


        except Exception as e:

            print(
                f"Edge-TTS fallback failed: {e}"
            )


    # =========================================================================
    # 22. VOICE MASTERING
    # =========================================================================

    if raw_generated:

        match_eq = ""


        if (
            ref_clip
            and os.path.exists(ref_clip)
        ):

            print(
                "\nComparing reference and generated voice tone..."
            )


            match_eq = build_spectral_match_filter(

                ref_clip,

                "voice_raw.wav"

            )


            if VOICE_REPORT:

                f_ref = median_pitch_hz(
                    ref_clip
                )

                f_gen = median_pitch_hz(
                    "voice_raw.wav"
                )


                if f_ref and f_gen:

                    print(

                        "PITCH REPORT: "

                        f"reference={f_ref:.1f} Hz, "

                        f"generated={f_gen:.1f} Hz"

                    )


        # Gentle mastering:
        #
        # - 55 Hz high-pass preserves more low warmth.
        # - Mild reference-matched EQ.
        # - No artificial reverb by default.
        # - Loudness normalization.
        # - Stereo output for compatibility.

        chain = [

            "aformat=sample_rates=44100:channel_layouts=mono",

            "highpass=f=55"

        ]


        if match_eq:

            chain.append(
                match_eq
            )


        if VOICE_ROOM > 0:

            chain.append(

                f"aecho=0.9:0.9:40|85:"
                f"{VOICE_ROOM:.3f}|"
                f"{VOICE_ROOM / 2:.3f}"

            )


        chain += [

            "loudnorm=I=-15:TP=-1.5:LRA=10",

            "pan=stereo|c0=c0|c1=c0"

        ]


        try:

            subprocess.run(

                [

                    "ffmpeg",

                    "-y",

                    "-i", "voice_raw.wav",

                    "-af", ",".join(chain),

                    "-ar", "44100",

                    "-ac", "2",

                    "voice.mp3"

                ],

                check=True

            )


        except Exception as e:

            print(
                f"Mastering fallback: {e}"
            )


            subprocess.run(

                [

                    "ffmpeg",

                    "-y",

                    "-i", "voice_raw.wav",

                    "-af", "loudnorm=I=-15",

                    "-ar", "44100",

                    "-ac", "2",

                    "voice.mp3"

                ],

                check=True

            )


    else:

        raise RuntimeError(
            "No usable voiceover was generated."
        )


    # =========================================================================
    # 23. ESTIMATE TIMESTAMPS IF FALLBACK WAS USED
    # =========================================================================

    if len(sentence_start_times) != len(phrases):

        vo_dur = get_duration(
            "voice.mp3"
        )


        total_chars = max(

            sum(
                len(p)
                for p in phrases
            ),

            1

        )


        elapsed = 0.0

        sentence_start_times = []


        for p in phrases:

            sentence_start_times.append(

                round(
                    VO_START_DELAY + elapsed,
                    2
                )

            )


            elapsed += (

                (len(p) / total_chars)

                * vo_dur

            )


    return sentence_start_times


# ============================================================================
# 24. PIXABAY VIDEO SEARCH
# ============================================================================

def detect_niche_keyword():

    combined = (
        f"{niche} {search_keyword}"
    ).lower()


    for key in ASMR_QUERY_MAP:

        if key in combined:

            return key


    return "rain"


def is_real_camera_footage(hit):

    hit_type = str(
        hit.get("type", "")
    ).lower()


    if (
        "animation" in hit_type
        or "illustration" in hit_type
    ):

        return False


    tags_str = str(
        hit.get("tags", "")
    ).lower()


    tag_tokens = {

        t.strip()

        for t in tags_str.split(",")

        if t.strip()

    }


    for banned in BANNED_VISUAL_TAGS:

        if (
            banned in tag_tokens
            or re.search(
                rf'\b{re.escape(banned)}\b',
                tags_str
            )
        ):

            return False


    return True


def download_visual_background(
    target_duration
):

    """
    Downloads real camera footage from Pixabay.
    Uses a dark fallback background if no suitable footage is found.
    """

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


            for orientation_param in [

                "&orientation=vertical",

                ""

            ]:

                for q in real_footage_queries:

                    if not q:
                        continue


                    url = (

                        "https://pixabay.com/api/videos/"

                        f"?key={PIXABAY_API_KEY}"

                        f"&q={q}"

                        "&video_type=film"

                        f"{orientation_param}"

                        "&per_page=25"

                        "&safesearch=true"

                    )


                    r = requests.get(
                        url,
                        timeout=20
                    )


                    raw_hits = (

                        r.json().get("hits", [])

                        if r.status_code == 200

                        else []

                    )


                    real_hits = [

                        h for h in raw_hits

                        if is_real_camera_footage(h)

                    ]


                    if real_hits:

                        random.shuffle(
                            real_hits
                        )


                        for chosen in real_hits[:5]:

                            videos_dict = chosen.get(
                                "videos",
                                {}
                            )


                            video_url = (

                                videos_dict.get(
                                    "large", {}
                                ).get("url")

                                or videos_dict.get(
                                    "medium", {}
                                ).get("url")

                                or videos_dict.get(
                                    "small", {}
                                ).get("url")

                            )


                            if video_url:

                                vid_data = requests.get(

                                    video_url,

                                    timeout=60

                                ).content


                                if len(vid_data) > 50000:

                                    with open(
                                        "raw_video.mp4",
                                        "wb"
                                    ) as f:

                                        f.write(
                                            vid_data
                                        )


                                    print(
                                        "Downloaded real Pixabay footage."
                                    )


                                    return


        except Exception as e:

            print(
                f"Pixabay search warning: {e}"
            )


    # Dark fallback background

    subprocess.run(

        [

            "ffmpeg",

            "-y",

            "-f", "lavfi",

            "-i",

            f"color=c=#0d1b2a:"
            f"s=1080x1920:"
            f"r=30:"
            f"d={target_duration:.2f}",

            "-vf",

            "noise=alls=8:allf=t+u",

            "-c:v", "libx264",

            "-preset", "ultrafast",

            "-pix_fmt", "yuv420p",

            "raw_video.mp4"

        ],

        check=True

    )


# ============================================================================
# 25. ASMR AUDIO
# ============================================================================

def fetch_asmr_audio(
    matched_key,
    target_duration
):

    if (
        FREESOUND_API_KEY
        and ASMR_VOLUME > 0
    ):

        try:

            query = urllib.parse.quote(

                ASMR_QUERY_MAP.get(

                    matched_key,

                    f"{search_keyword} ambient"

                )

            )


            url = (

                "https://freesound.org/apiv2/search/text/"

                f"?query={query}"

                "&filter=duration:[15 TO 180]"

                "&fields=id,name,previews"

                "&page_size=8"

                f"&token={FREESOUND_API_KEY}"

            )


            r = requests.get(
                url,
                timeout=15
            )


            if r.status_code == 200:

                results = r.json().get(
                    "results",
                    []
                )


                if results:

                    chosen_sound = random.choice(
                        results
                    )


                    mp3_url = chosen_sound[
                        "previews"
                    ][
                        "preview-hq-mp3"
                    ]


                    audio_bytes = requests.get(

                        mp3_url,

                        timeout=20

                    ).content


                    if len(audio_bytes) > 5000:

                        with open(
                            "asmr.mp3",
                            "wb"
                        ) as f:

                            f.write(
                                audio_bytes
                            )


                        print(
                            "Downloaded Freesound ASMR."
                        )

                        return


        except Exception as e:

            print(
                f"Freesound ASMR warning: {e}"
            )


    # Generated pink noise fallback

    subprocess.run(

        [

            "ffmpeg",

            "-y",

            "-f", "lavfi",

            "-i",

            f"anoisesrc=d={target_duration:.2f}:"
            "c=pink:r=44100:a=0.10",

            "-af",

            "bandpass=f=900:width_type=h:w=700,"
            "tremolo=f=0.4:d=0.35,"
            "extrastereo=m=2.0",

            "asmr.mp3"

        ],

        check=True

    )


# ============================================================================
# 26. RELAXING PIANO
# ============================================================================

def fetch_relaxing_piano(
    target_duration
):

    # First preference: custom piano uploads.

    for filename in [

        "piano.mp3",

        "bgm.mp3",

        "audio/piano.mp3",

        "audio/default.mp3"

    ]:

        if (

            os.path.exists(filename)

            and os.path.getsize(filename) > 10000

        ):

            print(
                f"Using custom piano: {filename}"
            )

            return filename


    # Search other MP3 files.

    excluded = {

        "asmr.mp3",

        "voice.mp3",

        "voice_raw.mp3",

        "voice_edge.mp3",

        "voice_ref.mp3",

        "voice_ref.wav",

        "voice_ref - Copy (3).mp3",

        "voice_ref_clean.mp3",

        "ref.mp3",

        "seed_ref.mp3",

        "cloud_piano.mp3",

        "synth_piano.mp3"

    }


    custom_tracks = [

        f

        for f in (

            glob.glob("*.mp3")

            + glob.glob("music/*.mp3")

            + glob.glob("audio/*.mp3")

        )

        if (

            os.path.basename(f) not in excluded

            and os.path.getsize(f) > 10000

        )

    ]


    if custom_tracks:

        chosen_custom = random.choice(
            custom_tracks
        )


        print(
            f"Using uploaded music: {chosen_custom}"
        )


        return chosen_custom


    # Freesound piano search.

    if FREESOUND_API_KEY:

        try:

            query = urllib.parse.quote(

                "soft relaxing piano calm ambient instrumental"

            )


            url = (

                "https://freesound.org/apiv2/search/text/"

                f"?query={query}"

                "&filter=duration:[20 TO 240]"

                "&fields=id,name,previews"

                "&page_size=10"

                f"&token={FREESOUND_API_KEY}"

            )


            r = requests.get(
                url,
                timeout=15
            )


            if r.status_code == 200:

                results = r.json().get(
                    "results",
                    []
                )


                if results:

                    chosen_piano = random.choice(
                        results
                    )


                    mp3_url = chosen_piano[
                        "previews"
                    ][
                        "preview-hq-mp3"
                    ]


                    audio_bytes = requests.get(

                        mp3_url,

                        timeout=20

                    ).content


                    if len(audio_bytes) > 5000:

                        with open(
                            "cloud_piano.mp3",
                            "wb"
                        ) as f:

                            f.write(
                                audio_bytes
                            )


                        return "cloud_piano.mp3"


        except Exception as e:

            print(
                f"Freesound piano warning: {e}"
            )


    # Soft synthesized piano fallback.

    subprocess.run(

        [

            "ffmpeg",

            "-y",

            "-f", "lavfi",

            "-i",

            f"sine=frequency=261.63:duration={target_duration:.2f}",

            "-f", "lavfi",

            "-i",

            f"sine=frequency=329.63:duration={target_duration:.2f}",

            "-f", "lavfi",

            "-i",

            f"sine=frequency=392.00:duration={target_duration:.2f}",

            "-f", "lavfi",

            "-i",

            f"sine=frequency=493.88:duration={target_duration:.2f}",

            "-filter_complex",

            "[0:a]tremolo=f=0.25:d=0.6[a0];"

            "[1:a]tremolo=f=0.33:d=0.6[a1];"

            "[2:a]tremolo=f=0.20:d=0.6[a2];"

            "[3:a]tremolo=f=0.15:d=0.7[a3];"

            "[a0][a1][a2][a3]"

            "amix=inputs=4:duration=first,"

            "lowpass=f=650,"

            "aecho=0.8:0.88:120|240:0.4|0.3,"

            "volume=0.18",

            "synth_piano.mp3"

        ],

        check=True

    )


    return "synth_piano.mp3"


# ============================================================================
# 27. FINAL VIDEO RENDERING
# ============================================================================

def render_ffmpeg(
    piano_file,
    vo_duration,
    total_duration,
    sentence_start_times
):

    line_items, total_height = prepare_poetic_lines(

        overlay_text,

        sentence_start_times

    )


    audio_fade_start = max(

        total_duration - AUDIO_FADE_DURATION,

        total_duration - 2.0

    )


    video_fade_start = max(

        total_duration - VIDEO_FADE_DURATION,

        1.0

    )


    text_fade_start = max(

        video_fade_start - 0.30,

        4.0

    )


    text_fade_end = (
        text_fade_start + 0.35
    )


    raw_vid_duration = get_duration(
        "raw_video.mp4"
    )


    if (
        0.5 < raw_vid_duration < total_duration
    ):

        pts_multiplier = (

            (total_duration + 0.5)

            / raw_vid_duration

        )


        print(

            f"Stretching video: "
            f"{pts_multiplier:.3f}x"

        )


    else:

        pts_multiplier = 1.0


    adelay_ms = int(
        VO_START_DELAY * 1000
    )


    # Piano start position

    piano_duration = get_duration(
        piano_file
    )


    piano_start = (

        random.uniform(

            0,

            piano_duration - total_duration - 1

        )

        if piano_duration > total_duration + 4

        else 0

    )


    # ------------------------------------------------------------------------
    # TEXT ANIMATION
    # ------------------------------------------------------------------------

    drawtext_chain = []


    for item in line_items:

        start_t = item["start_t"]


        if item.get("instant_hook", False):

            line_alpha = (

                f"if(lt(t,{text_fade_start:.2f}),1,"

                f"if(lt(t,{text_fade_end:.2f}),"

                f"({text_fade_end:.2f}-t)/0.35,0))"

            )


        else:

            fade_in_end = start_t + 0.70


            line_alpha = (

                f"if(lt(t,{start_t:.2f}),0,"

                f"if(lt(t,{fade_in_end:.2f}),"

                f"(t-{start_t:.2f})/0.70,"

                f"if(lt(t,{text_fade_start:.2f}),1,"

                f"if(lt(t,{text_fade_end:.2f}),"

                f"({text_fade_end:.2f}-t)/0.35,0))))"

            )


        y_offset = (
            f"(h-{total_height})/2-70+{item['rel_y']}"
        )


        drawtext_chain.append(

            f"drawtext="

            f"fontfile={item['fontfile']}:"

            f"textfile={item['fname']}:"

            f"text_shaping=1:"

            f"fontcolor=#f5f5f3:"

            f"fontsize=45:"

            f"x=76:"

            f"y={y_offset}:"

            f"shadowcolor=black@0.85:"

            f"shadowx=2:"

            f"shadowy=3:"

            f"enable='gte(t,{start_t:.2f})':"

            f"alpha='{line_alpha}'"

        )


    drawtext_filters_str = ",".join(
        drawtext_chain
    )


    # ------------------------------------------------------------------------
    # VIDEO FILTER
    # ------------------------------------------------------------------------

    v_filter = (

        f"[0:v]"

        f"setpts={pts_multiplier:.4f}*(PTS-STARTPTS),"

        f"scale=1080:1920:force_original_aspect_ratio=increase,"

        f"crop=1080:1920,"

        f"setsar=1,"

        f"fps=30,"

        f"eq=brightness=-0.05:contrast=1.08:saturation=0.82,"

        f"colorbalance=rs=-0.02:bs=0.03:rh=0.03:gh=0.01:bh=-0.02,"

        f"noise=alls=4:allf=t+u,"

        f"vignette=PI/4,"

        f"drawbox=x=0:y=0:w=iw:h=ih:color=black@0.52:t=fill,"

        f"{drawtext_filters_str},"

        f"fade=t=out:"

        f"st={video_fade_start:.2f}:"

        f"d={VIDEO_FADE_DURATION}"

        f"[v]"

    )


    # ------------------------------------------------------------------------
    # AUDIO MIX
    # ------------------------------------------------------------------------
    #
    # Input 0: video
    # Input 1: piano
    # Input 2: ASMR
    # Input 3: voice
    #
    # Voice is the foreground.
    # Piano is automatically ducked while narration is active.
    # ASMR remains very subtle.
    # ------------------------------------------------------------------------

    a_filter = (

        f"[3:a]"

        f"aformat=sample_rates=44100:channel_layouts=stereo,"

        f"adelay={adelay_ms}|{adelay_ms},"

        f"apad=whole_dur={total_duration:.2f},"

        f"asplit=2[voice_main][voice_sc];"


        f"[1:a]"

        f"aformat=sample_rates=44100:channel_layouts=stereo,"

        f"highpass=f=80,"

        f"equalizer=f=1200:width_type=o:w=1.8:g=-4.5,"

        f"lowpass=f=4200,"

        f"extrastereo=m=1.30,"

        f"volume=0.34[piano_eq];"


        f"[piano_eq][voice_sc]"

        f"sidechaincompress="

        f"threshold=0.03:"

        f"ratio=5:"

        f"attack=35:"

        f"release=600:"

        f"makeup=1"

        f"[piano_ducked];"


        f"[2:a]"

        f"aformat=sample_rates=44100:channel_layouts=stereo,"

        f"apulsator=mode=sine:hz=0.08:amount=0.25,"

        f"volume={ASMR_VOLUME:.2f}"

        f"[asmr_soft];"


        f"[piano_ducked]"

        f"[asmr_soft]"

        f"[voice_main]"

        f"amix=inputs=3:"

        f"duration=first:"

        f"dropout_transition=0:"

        f"normalize=0,"

        f"alimiter=limit=0.95,"

        f"afade=t=in:st=0:d=0.35,"

        f"afade=t=out:"

        f"st={audio_fade_start:.2f}:"

        f"d={AUDIO_FADE_DURATION}"

        f"[a]"

    )


    filter_complex = (
        f"{v_filter};{a_filter}"
    )


    # ------------------------------------------------------------------------
    # FINAL FFMPEG COMMAND
    # ------------------------------------------------------------------------

    cmd = [

        "ffmpeg",

        "-y",

        "-i", "raw_video.mp4",


        "-ss", f"{piano_start:.2f}",

        "-stream_loop", "-1",

        "-i", piano_file,


        "-stream_loop", "-1",

        "-i", "asmr.mp3",


        "-i", "voice.mp3",


        "-filter_complex", filter_complex,


        "-map", "[v]",

        "-map", "[a]",


        "-t", f"{total_duration:.2f}",


        "-c:v", "libx264",

        "-preset", "veryfast",

        "-crf", "21",

        "-pix_fmt", "yuv420p",


        "-c:a", "aac",

        "-b:a", "192k",


        "-movflags", "+faststart",


        "final_output.mp4"

    ]


    print(
        "\nRendering final video..."
    )


    subprocess.run(
        cmd,
        check=True
    )


    print(
        "Video rendering completed."
    )


# ============================================================================
# 28. CLOUDINARY / BACKUP UPLOAD
# ============================================================================

def upload_video_with_fallback():

    try:

        upload_result = cloudinary.uploader.upload(

            "final_output.mp4",

            resource_type="video",

            folder="auto_relaxing_videos"

        )


        video_url = upload_result[
            "secure_url"
        ]


        print(
            f"Cloudinary upload successful: {video_url}"
        )


        return video_url


    except Exception as e:

        print(
            f"Cloudinary upload skipped: {e}"
        )


    # Litterbox backup

    try:

        with open(
            "final_output.mp4",
            "rb"
        ) as f:

            r = requests.post(

                "https://litterbox.catbox.moe/resources/internals/api.php",

                data={

                    "reqtype": "fileupload",

                    "time": "72h"

                },

                files={

                    "fileToUpload": (

                        "final_output.mp4",

                        f,

                        "video/mp4"

                    )

                },

                timeout=60

            )


            if (

                r.status_code == 200

                and r.text.strip().startswith("http")

            ):

                print(
                    "Uploaded to Litterbox."
                )

                return r.text.strip()


    except Exception as e:

        print(
            f"Litterbox upload failed: {e}"
        )


    # Catbox final backup

    with open(
        "final_output.mp4",
        "rb"
    ) as f:

        r = requests.post(

            "https://catbox.moe/user/api.php",

            data={

                "reqtype": "fileupload"

            },

            files={

                "fileToUpload": (

                    "final_output.mp4",

                    f,

                    "video/mp4"

                )

            },

            timeout=60

        )


        if (
            r.status_code != 200
            or not r.text.strip().startswith("http")
        ):

            raise RuntimeError(
                f"Backup upload failed: {r.text[:300]}"
            )


        print(
            "Uploaded to Catbox."
        )


        return r.text.strip()


# ============================================================================
# 29. MAIN AUTOMATION
# ============================================================================

def main():

    print("=" * 65)

    print("AUTOMATED EMOTIONAL STORYTELLING VIDEO GENERATOR")

    print("=" * 65)


    print(
        f"Title: {title}"
    )

    print(
        f"Niche: {niche}"
    )

    print(
        f"Voice model: {VOICE_MODEL}"
    )

    print(
        f"Voice speed: {VOICE_SPEED}"
    )

    print(
        f"Voice temperature: {VOICE_TEMPERATURE}"
    )

    print(
        f"Voice exaggeration: {VOICE_EXAGGERATION}"
    )

    print(
        f"Voice cfg weight: {VOICE_CFG_WEIGHT}"
    )


    # ------------------------------------------------------------------------
    # STEP 1: GENERATE VOICEOVER
    # ------------------------------------------------------------------------

    print(
        "\nSTEP 1: Generating reference-matched voiceover..."
    )


    sentence_start_times = generate_chatterbox_voiceover(
        overlay_text
    )


    vo_duration = get_duration(
        "voice.mp3"
    )


    # ------------------------------------------------------------------------
    # STEP 2: DYNAMIC VIDEO DURATION
    # ------------------------------------------------------------------------

    total_duration = max(

        12.0,

        round(

            VO_START_DELAY

            + vo_duration

            + EXTRA_TAIL_SECONDS,

            2

        )

    )


    print(

        f"Voiceover length: {vo_duration:.2f}s"

    )


    print(

        f"Total video duration: {total_duration:.2f}s"

    )


    # ------------------------------------------------------------------------
    # STEP 3: BACKGROUND FOOTAGE
    # ------------------------------------------------------------------------

    print(
        "\nSTEP 3: Downloading background footage..."
    )


    matched_key = detect_niche_keyword()


    download_visual_background(
        total_duration
    )


    # ------------------------------------------------------------------------
    # STEP 4: ASMR AUDIO
    # ------------------------------------------------------------------------

    print(
        "\nSTEP 4: Preparing ASMR audio..."
    )


    fetch_asmr_audio(

        matched_key,

        total_duration

    )


    # ------------------------------------------------------------------------
    # STEP 5: PIANO MUSIC
    # ------------------------------------------------------------------------

    print(
        "\nSTEP 5: Preparing background piano..."
    )


    piano_file = fetch_relaxing_piano(
        total_duration
    )


    # ------------------------------------------------------------------------
    # STEP 6: RENDER FINAL VIDEO
    # ------------------------------------------------------------------------

    print(
        "\nSTEP 6: Rendering final video..."
    )


    render_ffmpeg(

        piano_file,

        vo_duration,

        total_duration,

        sentence_start_times

    )


    # ------------------------------------------------------------------------
    # STEP 7: UPLOAD VIDEO
    # ------------------------------------------------------------------------

    print(
        "\nSTEP 7: Uploading final video..."
    )


    video_url = upload_video_with_fallback()


    if not video_url:

        raise RuntimeError(
            "Video upload did not return a valid URL."
        )


    print(
        f"Final video URL: {video_url}"
    )


    # ------------------------------------------------------------------------
    # STEP 8: MAKE.COM WEBHOOK
    # ------------------------------------------------------------------------

    if (

        MAKE_WEBHOOK_URL

        and MAKE_WEBHOOK_URL.startswith("http")

    ):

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


        print(

            "Make.com webhook completed. "

            f"HTTP status: {resp.status_code}"

        )


    else:

        print(
            "MAKE_WEBHOOK_URL is missing. Webhook skipped."
        )


    print("\n" + "=" * 65)

    print("VIDEO AUTOMATION COMPLETED SUCCESSFULLY")

    print("=" * 65)


# ============================================================================
# 30. EXECUTION
# ============================================================================

if __name__ == "__main__":

    main()
