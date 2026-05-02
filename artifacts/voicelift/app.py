import os
import uuid
import json
import threading
import time
import subprocess
import shutil
import re
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from flask import Flask, request, jsonify, send_file, render_template
from flask_cors import CORS
import yt_dlp

app = Flask(__name__)
CORS(app)

PORT = int(os.environ.get("PORT", 5000))
BASE_DIR = Path("/tmp/voicelift")
INPUT_DIR = BASE_DIR / "input"
OUTPUT_DIR = BASE_DIR / "output"

jobs = {}
jobs_lock = threading.Lock()
executor = ThreadPoolExecutor(max_workers=3)


def detect_url_type(url):
    if "spotify.com" in url:
        if "/playlist/" in url or "/album/" in url:
            return "spotify_playlist"
        return "spotify_single"
    elif "youtube.com" in url or "youtu.be" in url or "music.youtube.com" in url:
        if "list=" in url and "playlist" in url.lower():
            return "youtube_playlist"
        if "list=" in url:
            return "youtube_playlist"
        return "youtube_single"
    return None


def format_duration(seconds):
    if not seconds:
        return "0:00"
    try:
        total = int(float(seconds))
        minutes = total // 60
        secs = total % 60
        return f"{minutes}:{secs:02d}"
    except Exception:
        return "0:00"


def sanitize_filename(name):
    return re.sub(r'[<>:"/\\|?*]', '_', name)[:100]


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/resolve", methods=["POST"])
def resolve():
    data = request.get_json()
    url = (data or {}).get("url", "").strip()
    if not url:
        return jsonify({"error": "No URL provided"}), 400

    url_type = detect_url_type(url)
    if not url_type:
        return jsonify({"error": "Unsupported URL. Please use YouTube, YouTube Music, or Spotify links."}), 400

    try:
        if "spotify" in url_type:
            return resolve_spotify(url, url_type)
        else:
            return resolve_youtube(url, url_type)
    except Exception as e:
        return jsonify({"error": f"Failed to load URL: {str(e)}"}), 500


def resolve_youtube(url, url_type):
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",
        "skip_download": True,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)

    if not info:
        raise Exception("Could not extract info from URL")

    if url_type == "youtube_playlist" and "entries" in info:
        items = []
        for entry in info.get("entries", []):
            if not entry:
                continue
            vid_id = entry.get("id", "")
            vid_url = entry.get("url", f"https://www.youtube.com/watch?v={vid_id}")
            if not vid_url.startswith("http"):
                vid_url = f"https://www.youtube.com/watch?v={vid_id}"
            thumb = entry.get("thumbnail") or (
                f"https://i.ytimg.com/vi/{vid_id}/mqdefault.jpg" if vid_id else ""
            )
            items.append({
                "id": str(uuid.uuid4()),
                "title": entry.get("title", "Unknown"),
                "artist": entry.get("uploader") or entry.get("channel") or "",
                "duration": format_duration(entry.get("duration", 0)),
                "thumbnail": thumb,
                "url": vid_url,
                "source": "youtube",
            })
        return jsonify({
            "type": "playlist",
            "playlist_name": info.get("title", "YouTube Playlist"),
            "items": items,
        })
    else:
        vid_id = info.get("id", "")
        thumb = info.get("thumbnail") or (
            f"https://i.ytimg.com/vi/{vid_id}/mqdefault.jpg" if vid_id else ""
        )
        return jsonify({
            "type": "single",
            "items": [{
                "id": str(uuid.uuid4()),
                "title": info.get("title", "Unknown"),
                "artist": info.get("uploader") or info.get("channel") or "",
                "duration": format_duration(info.get("duration", 0)),
                "thumbnail": thumb,
                "url": url,
                "source": "youtube",
            }],
        })


def resolve_spotify(url, url_type):
    save_file = f"/tmp/spotdl_{uuid.uuid4()}.spotdl"
    try:
        result = subprocess.run(
            ["spotdl", "save", url, "--save-file", save_file],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if not os.path.exists(save_file):
            raise Exception(f"spotdl failed: {result.stderr[-400:]}")

        with open(save_file) as f:
            data = json.load(f)
    finally:
        if os.path.exists(save_file):
            os.remove(save_file)

    if not data:
        raise Exception("No tracks found at this Spotify URL")

    items = []
    for song in data:
        artists = song.get("artists", [])
        if isinstance(artists, list):
            artist = ", ".join(a if isinstance(a, str) else a.get("name", "") for a in artists)
        else:
            artist = str(artists)
        duration_ms = song.get("duration", 0) or 0
        items.append({
            "id": str(uuid.uuid4()),
            "title": song.get("name", "Unknown"),
            "artist": artist,
            "duration": format_duration(duration_ms / 1000),
            "thumbnail": song.get("cover_url", ""),
            "url": song.get("url", url),
            "source": "spotify",
        })

    playlist_name = "Spotify Track"
    if url_type == "spotify_playlist" and data:
        first = data[0]
        playlist_name = first.get("album_name") or first.get("list_name") or "Spotify Playlist"

    return jsonify({
        "type": "playlist" if url_type == "spotify_playlist" else "single",
        "playlist_name": playlist_name,
        "items": items,
    })


@app.route("/process", methods=["POST"])
def process():
    data = request.get_json()
    items = (data or {}).get("items", [])
    if not items:
        return jsonify({"error": "No items provided"}), 400

    job_results = []
    for item in items:
        job_id = str(uuid.uuid4())
        with jobs_lock:
            jobs[job_id] = {
                "status": "pending",
                "progress": 0,
                "error": None,
                "output_file": None,
                "title": item.get("title", "Unknown"),
                "created_at": time.time(),
            }
        executor.submit(process_item, job_id, item)
        job_results.append({"item_id": item.get("id", ""), "job_id": job_id})

    return jsonify({"jobs": job_results})


def update_job(job_id, **kwargs):
    with jobs_lock:
        if job_id in jobs:
            jobs[job_id].update(kwargs)


def process_item(job_id, item):
    job_input_dir = INPUT_DIR / job_id
    job_output_dir = OUTPUT_DIR / job_id

    try:
        job_input_dir.mkdir(parents=True, exist_ok=True)
        job_output_dir.mkdir(parents=True, exist_ok=True)

        update_job(job_id, status="downloading", progress=10)

        url = item.get("url", "")
        source = item.get("source", "youtube")
        title = item.get("title", "vocals")

        if source == "spotify":
            audio_file = download_spotify(job_id, url, job_input_dir)
        else:
            audio_file = download_youtube(job_id, url, job_input_dir)

        if not audio_file or not Path(audio_file).exists():
            raise Exception("Download failed — audio file not found")

        update_job(job_id, status="processing", progress=40)

        result = subprocess.run(
            [
                "python", "/home/runner/workspace/artifacts/voicelift/demucs_runner.py",
                "--two-stems=vocals",
                "-n", "htdemucs",
                "-o", str(job_output_dir),
                str(audio_file),
            ],
            capture_output=True,
            text=True,
            timeout=1200,
        )

        if result.returncode != 0:
            raise Exception(f"Separation failed: {result.stderr[-600:]}")

        update_job(job_id, progress=85)

        vocals_wav = None
        for wav in job_output_dir.rglob("vocals.wav"):
            vocals_wav = wav
            break

        if not vocals_wav:
            raise Exception("Vocals file not found after processing")

        safe_title = sanitize_filename(title)
        mp3_path = job_output_dir / f"{safe_title} (vocals).mp3"

        from pydub import AudioSegment
        audio = AudioSegment.from_wav(str(vocals_wav))
        audio.export(str(mp3_path), format="mp3", bitrate="320k")

        update_job(job_id, status="done", progress=100, output_file=str(mp3_path))

    except Exception as e:
        update_job(job_id, status="error", progress=0, error=str(e))
        try:
            shutil.rmtree(str(job_input_dir), ignore_errors=True)
        except Exception:
            pass


def download_youtube(job_id, url, output_dir):
    output_template = str(output_dir / "%(title)s.%(ext)s")
    ydl_opts = {
        "format": "bestaudio/best",
        "outtmpl": output_template,
        "quiet": True,
        "postprocessors": [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "wav",
        }],
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([url])

    for f in output_dir.iterdir():
        if f.suffix.lower() in (".wav", ".mp3", ".webm", ".m4a", ".opus", ".ogg"):
            return str(f)
    return None


def download_spotify(job_id, url, output_dir):
    result = subprocess.run(
        ["spotdl", "--output", str(output_dir), "--format", "wav", url],
        capture_output=True,
        text=True,
        timeout=300,
    )
    for f in output_dir.iterdir():
        if f.suffix.lower() in (".wav", ".mp3"):
            return str(f)
    return None


@app.route("/status/<job_id>", methods=["GET"])
def get_status(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
    if not job:
        return jsonify({"error": "Job not found"}), 404
    return jsonify({
        "status": job["status"],
        "progress": job["progress"],
        "error": job.get("error"),
    })


@app.route("/download/<job_id>", methods=["GET"])
def download_file(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
    if not job or job["status"] != "done":
        return jsonify({"error": "File not ready"}), 404

    output_file = job.get("output_file")
    if not output_file or not Path(output_file).exists():
        return jsonify({"error": "File not found"}), 404

    title = job.get("title", "vocals")
    safe_title = sanitize_filename(title)
    dl_name = f"{safe_title} (vocals).mp3"

    def cleanup():
        time.sleep(10)
        parent = Path(output_file).parent
        shutil.rmtree(str(parent), ignore_errors=True)
        input_dir = INPUT_DIR / job_id
        shutil.rmtree(str(input_dir), ignore_errors=True)
        with jobs_lock:
            jobs.pop(job_id, None)

    threading.Thread(target=cleanup, daemon=True).start()

    return send_file(output_file, as_attachment=True, download_name=dl_name, mimetype="audio/mpeg")


def cleanup_old_jobs():
    while True:
        try:
            time.sleep(300)
            cutoff = time.time() - 3600
            with jobs_lock:
                old_ids = [jid for jid, j in list(jobs.items()) if j.get("created_at", 0) < cutoff]
            for jid in old_ids:
                shutil.rmtree(str(INPUT_DIR / jid), ignore_errors=True)
                shutil.rmtree(str(OUTPUT_DIR / jid), ignore_errors=True)
                with jobs_lock:
                    jobs.pop(jid, None)
        except Exception:
            pass


threading.Thread(target=cleanup_old_jobs, daemon=True).start()

if __name__ == "__main__":
    INPUT_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    app.run(host="0.0.0.0", port=PORT, debug=False)
