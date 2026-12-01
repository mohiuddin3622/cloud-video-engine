name: Cloud Video Renderer

on:
  repository_dispatch:
    types: [render_video]
  workflow_dispatch:
    inputs:
      use_default_voice:
        description: "Voice mode (0 = clone voice_ref, 1 = Chatterbox built-in voice)"
        type: choice
        options:
          - "0"
          - "1"
        default: "0"
      pedalboard_preset:
        description: "Spotify Pedalboard vocal mastering preset"
        type: choice
        options:
          - "calm_whisper"
          - "warm_calm"
          - "whisper_intimate"
          - "warm_broadcast"
        default: "calm_whisper"

permissions:
  contents: write

jobs:
  build_video:
    runs-on: ubuntu-24.04
    timeout-minutes: 90

    # Shared across Step 11 (reference check) and Step 12 (render).
    # Automated Google Sheets runs default to cloned voice ('0') + 'calm_whisper'.
    env:
      USE_DEFAULT_VOICE: ${{ inputs.use_default_voice || '0' }}
      PEDALBOARD_PRESET: ${{ inputs.pedalboard_preset || 'calm_whisper' }}

    steps:
      - name: Checkout repository
        uses: actions/checkout@v4

      - name: Set up Python 3.11
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"

      - name: Cache Hugging Face and Pip Downloads
        uses: actions/cache@v4
        with:
          path: |
            ~/.cache/huggingface
            ~/.cache/pip
          key: chatterbox-standard-calm-pb-ubuntu24-py311-${{ hashFiles('.github/workflows/render.yml') }}
          restore-keys: |
            chatterbox-standard-calm-pb-ubuntu24-py311-

      - name: Install FFmpeg and System Libraries
        run: |
          ok=0
          for attempt in 1 2 3; do
            if sudo apt-get update && sudo apt-get install -y --no-install-recommends --fix-missing \
              -o Acquire::Retries=5 \
              -o Acquire::http::Timeout=30 \
              ffmpeg \
              fonts-dejavu-core \
              libsndfile1 \
              libgomp1 \
              git \
              curl \
              wget \
              ca-certificates; then
              ok=1
              break
            fi
            echo "APT attempt $attempt failed; retrying in 15s..."
            sleep 15
          done
          if [ "$ok" -ne 1 ]; then
            echo "APT install failed after 3 attempts."
            exit 1
          fi
          ffmpeg -version

      - name: Upgrade Python Build Tools
        run: |
          python -m pip install --upgrade pip setuptools wheel

      - name: Install CPU PyTorch 2.6.0
        run: |
          python -m pip install \
            torch==2.6.0 \
            torchaudio==2.6.0 \
            --index-url https://download.pytorch.org/whl/cpu

      - name: Install Chatterbox TTS Standard
        run: |
          python -m pip install --no-deps chatterbox-tts==0.1.7
          python -m pip install \
            "numpy==1.26.4" \
            "librosa==0.11.0" \
            soundfile \
            s3tokenizer \
            "transformers==5.2.0" \
            "diffusers==0.29.0" \
            "conformer==0.3.2" \
            "safetensors==0.5.3" \
            spacy-pkuseg \
            "pykakasi==2.3.0" \
            pyloudnorm \
            omegaconf \
            "resemble-perth @ git+https://github.com/resemble-ai/Perth.git@master"

      - name: Install Video, Upload, and Mastering Dependencies
        run: |
          python -m pip install requests cloudinary edge-tts pedalboard

      - name: Download Poetry Serif Fonts
        run: |
          curl -fL --retry 5 --retry-delay 5 \
            "https://raw.githubusercontent.com/google/fonts/main/ofl/crimsontext/CrimsonText-Regular.ttf" \
            -o PoetrySerif.ttf
          curl -fL --retry 5 --retry-delay 5 \
            "https://raw.githubusercontent.com/google/fonts/main/ofl/cormorantgaramond/CormorantGaramond%5Bwght%5D.ttf" \
            -o CormorantGaramond.ttf

      - name: Verify Chatterbox and Spotify Pedalboard Installation
        run: |
          python - <<'PY'
          import torch, torchaudio, numpy, librosa, soundfile, cloudinary, requests, pedalboard
          from chatterbox.tts import ChatterboxTTS
          print(
              "VERIFIED | PyTorch:", torch.__version__,
              "| NumPy:", numpy.__version__,
              "| Pedalboard:", pedalboard.__version__
          )
          PY

      - name: Verify Uploaded Voice Reference
        run: |
          if [ "$USE_DEFAULT_VOICE" = "1" ]; then
            echo "USE_DEFAULT_VOICE=1 enabled: skipping voice reference file check."
            exit 0
          fi

          if [ ! -s "voice_ref.wav" ] && [ ! -s "voice_ref.mp3" ] && [ ! -s "voice_ref - Copy (3).mp3" ] && [ ! -s "Consider_this_profound_idea_We_Marcus｜Classic_Reader.mp3" ]; then
            echo "ERROR: Voice reference file is missing in the repository root!"
            echo "Upload voice_ref.wav (recommended) or voice_ref.mp3, or run with use_default_voice=1."
            exit 1
          fi
          echo "Voice reference found successfully."

      - name: Run Video Render and Upload
        env:
          # UPLOAD & API KEYS
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
          GITHUB_REPOSITORY: ${{ github.repository }}
          UPLOAD_PROVIDER: "auto"
          PIXABAY_API_KEY: ${{ secrets.PIXABAY_API_KEY }}
          FREESOUND_API_KEY: ${{ secrets.FREESOUND_API_KEY }}
          CLOUDINARY_URL: ${{ secrets.CLOUDINARY_URL }}
          MAKE_WEBHOOK_URL: ${{ secrets.MAKE_WEBHOOK_URL }}
          PAYLOAD_JSON: ${{ toJson(github.event.client_payload) }}

          # HUGGING FACE CACHE
          HF_HOME: ~/.cache/huggingface
          HF_HUB_DISABLE_TELEMETRY: "1"

          # VOICE REFERENCE (ignored automatically when USE_DEFAULT_VOICE=1)
          VOICE_REFERENCE_FILE: ""

          # CHATTERBOX STANDARD (cloned reference voice with natural calm pacing)
          VOICE_MODEL: "standard"
          VOICE_TEMPERATURE: ""
          VOICE_EXAGGERATION: ""
          VOICE_CFG_WEIGHT: "0.48"
          VOICE_CANDIDATES: "3"
          VOICE_SEED: "1234"
          VOICE_REPORT: "1"
          ALLOW_VOICE_FALLBACK: "0"

          # PACING & SPECTRAL MATCHING (supports 0.60x to 1.50x via adjust_speed)
          VOICE_SPEED: "1.05"
          STANZA_PAUSE_SEC: "0.70"
          FINAL_PAUSE_SEC: "0.95"
          VOICE_ROOM: "0.0"
          SPECTRAL_MATCH_STRENGTH: "0.30"

          # SPOTIFY PEDALBOARD MASTERING (PEDALBOARD_PRESET inherited from job env above)
          USE_PEDALBOARD: "1"

          # CPU PERFORMANCE
          OMP_NUM_THREADS: "2"
          MKL_NUM_THREADS: "2"
          TOKENIZERS_PARALLELISM: "false"

        run: python render_cloud.py
