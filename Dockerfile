FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TORCH_HOME=/app/.cache/torch

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    git \
    wget \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY artifacts/voicelift/requirements.txt .

RUN pip install --upgrade pip && \
    pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu && \
    pip install flask flask-cors yt-dlp spotdl pydub soundfile mutagen python-dotenv demucs

RUN python -c "from demucs.pretrained import get_model; get_model('htdemucs')" || true

COPY artifacts/voicelift/ .

EXPOSE 5000

CMD ["python", "app.py"]
