Background Music Pool (`music/`)
===============================

This folder holds royalty-free, copyright-safe ambient felt-piano + warm pad tracks
composed for short-form calm/inspirational Reels & Shorts.

How it works:
- `fetch_relaxing_piano()` in `render_cloud.py` automatically rotates cleanly through
  all valid `.mp3`, `.wav`, and `.m4a` tracks inside `music/` (`GITHUB_RUN_NUMBER` modulo count).
- Every track is EQ-pocketed (`48 Hz` high-pass, `-4.5 dB` vocal pocket @ `2.2 kHz`)
  with smooth `420 ms` breathing sidechain compression so the warm music rises gently
  during stanza pauses without masking speech.

You can freely add or remove `.mp3` tracks here at any time.
