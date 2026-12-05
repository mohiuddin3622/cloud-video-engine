Multi-Voice Reference Pool (`voices/`)
=======================================

Drop clean solo speaker reference files (`.wav`, `.mp3`, `.m4a`, `.flac`, `.ogg`)
into this `voices/` folder (alongside or in addition to `voice_ref.wav` in the
repository root).

How automatic selection works:
- By default (`VOICE_SELECTION_MODE=rotate`), each new video render picks the next
  validated voice from the pool so consecutive videos do not repeat the same speaker.
- Every stanza within one video uses that single selected voice cleanly.
- Clips shorter than 5.5s, broken files, or near-silent files are automatically skipped.

Quality checklist for adding voices:
1. Length: 8-15 seconds of continuous natural speech (up to ~30s max).
2. Solo speaker only: no second speaker, audience laughter, or background music.
3. Clean audio: minimal room echo / no heavy robotic denoise artifacts.
4. Format: 24 kHz+ mono `.wav` preferred (clean `.mp3`/`.m4a` also auto-converted).
