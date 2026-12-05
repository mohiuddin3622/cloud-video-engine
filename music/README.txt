Background Music & Vocal-Hum Pool (`music/`)
==========================================

Curated, normalized (`-17.0 LUFS`, `TP=-1.5 dB`) background tracks ready for
YouTube Shorts, Instagram Reels, and TikTok:

1. `01_forest_mist_whispers.mp3` — Ethereal vocal hum choir + warm piano
   (Mixkit Free License: "Forest Mist Whispers" by Alejandro Magaña)
2. `02_voxscape_vocal_choir.mp3` — Dreamy sustained human vocal choir pads
   (Mixkit Free License: "Voxscape" 0:05–1:29.5 by Eugenio Mininni)
3. `03_silent_descent_piano_strings.mp3` — Emotional piano + strings
   (Mixkit Free License: "Silent Descent" by Eugenio Mininni)
4. `04_smooth_meditation_pad.mp3` — Deep floating ethereal meditation pads
   (Mixkit Free License: "Smooth Meditation" by Arulo)
5. `05_midnight_hope_felt_piano.mp3` — Original CC0-safe felt piano + warm pad
6. `06_gentle_heart_felt_piano.mp3` — Original CC0-safe intimate felt piano

Mixkit License (`mixkit.co/license/#musicFree`): free for commercial & non-commercial
social media video posts and YouTube (no attribution required).

How rotation works:
- `fetch_relaxing_piano()` in `render_cloud.py` rotates sequentially through all
  valid files in `music/` (`GITHUB_RUN_NUMBER` modulo track count).
- Remove any track you don't want and the remaining pool adjusts automatically.
