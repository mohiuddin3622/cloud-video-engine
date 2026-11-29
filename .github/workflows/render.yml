name: Cloud Video Renderer

on:
  repository_dispatch:
    types: [render_video]
  workflow_dispatch:
    inputs:
      use_default_voice:
        description: "Use Chatterbox Standard built-in voice (1 = built-in, 0 = clone voice_ref)"
        type: choice
        options:
          - "1"
          - "0"
        default: "1"

permissions:
  contents: write

jobs:
  build_video:
    runs-on: ubuntu-24.04
    timeout-minutes: 90

    # Job-level toggle shared by Step 11 (reference check) and Step 12 (render).
    # Automated Google Sheets runs use the fallback ('0' = cloned voice; change to '1' for built-in voice).
    env:
      USE_DEFAULT_VOICE: ${{ inputs.use_default_voice || '0' }}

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
          key: chatterbox-standard-calm-ubuntu24-py311-${{ hashFiles('.github/workflows/render.yml') }}
          restore-keys: |
            chatterbox-standard-calm-ubuntu24-py311-

      - name: Install FFmpeg and System Libraries
        run: |
          sudo apt-get update
          sudo apt-get install -y --no-install-recommends \
            ffmpeg \
            fonts-dejavu-core \
            fonts-ebgaramond \
            libsndfile1 \
            libgomp1 \
            git \
            curl \
            wget \
            ca-certificates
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

      - name: Install Video and Upload Dependencies
        run: |
          python -m pip install requests cloudinary edge-tts

      - name: Download Poetry Serif Fonts
        run: |
          curl -fL \
            "https://raw.githubusercontent.com/google/fonts/main/ofl/crimsontext/CrimsonText-Regular.ttf" \
            -o PoetrySerif.ttf
          curl -fL \
            "https://raw.githubusercontent.com/google/fonts/main/ofl/cormorantgaramond/CormorantGaramond%5Bwght%5D.ttf" \
            -o CormorantGaramond.ttf

      - name: Verify Chatterbox Installation
        run: |
          python - <<'PY'
          import torch, torchaudio, numpy, librosa, soundfile, cloudinary, requests
          from chatterbox.tts import ChatterboxTTS
          print("CHATTERBOX STANDARD VERIFIED | PyTorch:", torch.__version__, "| NumPy:", numpy.__version__)
          PY

      - name: Verify Uploaded Voice Reference
        run: |
          if [ "$USE_DEFAULT_VOICE" = "1" ]; then
            echo "USE_DEFAULT_VOICE=1 enabled: skipping voice reference file check."
            exit 0
          fi

          if [ ! -s "voice_ref.wav" ] && [ ! -s "voice_ref.mp3" ] && [ ! -s "Consider_this_profound_idea_We_Marcus｜Classic_Reader.mp3" ]; then
            echo "ERROR: Voice reference file is missing in the repository root!"
            echo "Upload voice_ref.wav (recommended) or voice_ref.mp3, or set USE_DEFAULT_VOICE=1."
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

          # CHATTERBOX STANDARD
          # Leave VOICE_EXAGGERATION / VOICE_CFG_WEIGHT / VOICE_SPEED blank to use the
          # script's auto-tuned defaults (calm 0.32 / 0.38 / 0.94 for built-in voice,
          # or 0.42 / 0.50 / 1.00 when cloning a reference file).
          VOICE_MODEL: "standard"
          VOICE_TEMPERATURE: "0.70"
          VOICE_EXAGGERATION: ""
          VOICE_CFG_WEIGHT: ""
          VOICE_CANDIDATES: "3"
          VOICE_SEED: "1234"
          VOICE_REPORT: "1"
          ALLOW_VOICE_FALLBACK: "0"

          # PACING & MASTERING
          VOICE_SPEED: ""
          STANZA_PAUSE_SEC: "1.05"
          FINAL_PAUSE_SEC: "1.40"
          VOICE_ROOM: "0.0"
          SPECTRAL_MATCH_STRENGTH: "0.45"

          # CPU PERFORMANCE
          OMP_NUM_THREADS: "2"
          MKL_NUM_THREADS: "2"
          TOKENIZERS_PARALLELISM: "false"

        run: python render_cloud.py
