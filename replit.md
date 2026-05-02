# VoiceLift

## Overview

VoiceLift is a full web app for extracting vocals from YouTube, YouTube Music, and Spotify tracks. Users paste a link, pick songs, and download vocals-only MP3 files. The UI is inspired by the Seal app with a dark minimal card layout.

## Architecture

- **Frontend**: Vanilla HTML/CSS/JS served by Flask (`artifacts/voicelift/templates/index.html`)
- **Backend**: Python Flask (`artifacts/voicelift/app.py`) registered at `/`
- **Audio download**: yt-dlp (YouTube/YouTube Music), spotdl (Spotify)
- **Vocal separation**: Demucs `htdemucs` model with `--two-stems=vocals`
- **Audio conversion**: pydub (WAV → MP3 320k)
- **Parallelism**: ThreadPoolExecutor (up to 3 concurrent jobs)

## Key Files

- `artifacts/voicelift/app.py` — Flask backend with all API routes
- `artifacts/voicelift/templates/index.html` — Single-page frontend (Seal-inspired)
- `artifacts/voicelift/requirements.txt` — Python dependencies
- `artifacts/voicelift-web/.replit-artifact/artifact.toml` — Routing config (port 5000, path /)

## API Endpoints

- `POST /resolve` — Detect URL type, return track metadata
- `POST /process` — Start vocal extraction jobs (returns job IDs)
- `GET /status/<job_id>` — Poll job status (pending/downloading/processing/done/error)
- `GET /download/<job_id>` — Stream the vocals MP3 file

## Stack

- **Language**: Python 3.11
- **Framework**: Flask 3.x + Flask-CORS
- **System deps**: ffmpeg (audio processing)
- **ML**: torch (CPU), torchaudio, demucs (htdemucs model)
- **Monorepo tool**: pnpm workspaces (Node.js)

## Python Packages

Installed via uv into `.pythonlibs`:
flask, flask-cors, yt-dlp, spotdl, pydub, torch (CPU), torchaudio, demucs, python-dotenv

## Workflow

- `artifacts/voicelift-web: web` — Runs `python /home/runner/workspace/artifacts/voicelift/app.py` on port 5000
