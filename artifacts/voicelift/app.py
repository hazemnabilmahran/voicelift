import os
import uuid
import json
import threading
import concurrent.futures
import time
import subprocess
import shutil
import re
import queue as queue_module
import urllib.request
from pathlib import Path
from flask import Flask, request, jsonify, send_file, render_template, session, redirect
from flask_cors import CORS
import yt_dlp
from mutagen.id3 import ID3, TIT2, TPE1, TALB, APIC, ID3NoHeaderError

app = Flask(__name__)
CORS(app)
app.secret_key = os.environ.get("SESSION_SECRET", "dev-secret-fallback")
os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")

PORT = int(os.environ.get("PORT", 5000))
BASE_DIR = Path("/tmp/voicelift")
INPUT_DIR = BASE_DIR / "input"
OUTPUT_DIR = BASE_DIR / "output"
STATS_FILE = BASE_DIR / "stats.json"

jobs = {}
jobs_lock = threading.Lock()

# Single sequential queue — one song at a time
job_queue = queue_module.Queue()


# ─── Stats ────────────────────────────────────────────────────
stats_lock = threading.Lock()

def load_stats():
    try:
        with open(STATS_FILE) as f:
            return json.load(f)
    except Exception:
        return {"songs_processed": 0, "total_time_seconds": 0, "jobs_count": 0}

def increment_stats(elapsed_seconds):
    with stats_lock:
        s = load_stats()
        s["songs_processed"] = s.get("songs_processed", 0) + 1
        s["total_time_seconds"] = s.get("total_time_seconds", 0) + elapsed_seconds
        s["jobs_count"] = s.get("jobs_count", 0) + 1
        try:
            with open(STATS_FILE, "w") as f:
                json.dump(s, f)
        except Exception:
            pass

@app.route("/stats")
def get_stats():
    s = load_stats()
    jobs_count = s.get("jobs_count", 0)
    avg_secs = (s.get("total_time_seconds", 0) / jobs_count) if jobs_count > 0 else 0
    return jsonify({
        "songs_processed": s.get("songs_processed", 0),
        "avg_time_minutes": round(avg_secs / 60, 1),
        "avg_time_seconds": int(avg_secs),
    })


# ─── Helpers ──────────────────────────────────────────────────
def detect_url_type(url):
    if "spotify.com" in url:
        if "/playlist/" in url or "/album/" in url:
            return "spotify_playlist"
        return "spotify_single"
    elif "youtube.com" in url or "youtu.be" in url or "music.youtube.com" in url:
        if "list=" in url:
            return "youtube_playlist"
        return "youtube_single"
    return None

def format_duration(seconds):
    if not seconds:
        return "0:00"
    try:
        total = int(float(seconds))
        return f"{total // 60}:{total % 60:02d}"
    except Exception:
        return "0:00"

def sanitize_filename(name):
    return re.sub(r'[<>:"/\\|?*]', '_', name)[:100]

def update_job(job_id, **kwargs):
    with jobs_lock:
        if job_id in jobs:
            jobs[job_id].update(kwargs)


# ─── Routes ───────────────────────────────────────────────────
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
            capture_output=True, text=True, timeout=120,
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
            "album": song.get("album_name", ""),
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
                "status": "queued",
                "progress": 0,
                "error": None,
                "output_file": None,
                "title": item.get("title", "Unknown"),
                "artist": item.get("artist", ""),
                "album": item.get("album", ""),
                "thumbnail": item.get("thumbnail", ""),
                "created_at": time.time(),
            }
        job_queue.put((job_id, item))
        job_results.append({"item_id": item.get("id", ""), "job_id": job_id})

    return jsonify({"jobs": job_results})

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

    if not job or not job.get("output_file"):
        return "Not found", 404, {"Content-Type": "text/plain"}

    output_file = job["output_file"]
    ext = job.get("file_ext", ".mp3")
    mimetype = "audio/wav" if ext == ".wav" else "audio/mpeg"
    dl_name = f"{sanitize_filename(job.get('title', 'vocals'))}{ext}"

    return send_file(output_file, mimetype=mimetype, as_attachment=True, download_name=dl_name)


@app.route("/upload", methods=["POST"])
def upload_file_route():
    f = request.files.get("file")
    if not f:
        return jsonify({"error": "No file provided"}), 400
    filename = f.filename or "upload"
    ext = Path(filename).suffix.lower()
    if ext not in {".mp3", ".wav", ".m4a", ".ogg", ".flac"}:
        return jsonify({"error": "Unsupported format. Use MP3, WAV, M4A, OGG, or FLAC."}), 400
    item_id = str(uuid.uuid4())
    upload_dir = INPUT_DIR / item_id
    upload_dir.mkdir(parents=True, exist_ok=True)
    save_path = upload_dir / f"upload{ext}"
    f.save(str(save_path))
    title = Path(filename).stem
    return jsonify({
        "type": "single",
        "items": [{
            "id": item_id,
            "title": title,
            "artist": "",
            "duration": "",
            "thumbnail": "",
            "url": str(save_path),
            "source": "local",
        }],
    })


@app.route("/waveform/<job_id>", methods=["GET"])
def get_waveform(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
    if not job or not job.get("waveform_file"):
        return "Not found", 404
    wf = job["waveform_file"]
    if not Path(wf).exists():
        return "Not found", 404
    return send_file(wf, mimetype="image/png")


# ─── Sequential Worker ────────────────────────────────────────
def queue_worker():
    while True:
        job_id, item = job_queue.get()
        try:
            process_item(job_id, item)
        except Exception as e:
            update_job(job_id, status="error", progress=0, error=str(e))
        finally:
            job_queue.task_done()

def process_item(job_id, item):
    job_input_dir = INPUT_DIR / job_id
    job_output_dir = OUTPUT_DIR / job_id
    demucs_out_dir = job_output_dir / "demucs"   # isolated subdir for demucs
    started_at = time.time()

    try:
        job_input_dir.mkdir(parents=True, exist_ok=True)
        job_output_dir.mkdir(parents=True, exist_ok=True)
        demucs_out_dir.mkdir(parents=True, exist_ok=True)

        # ── Stage 1: Download ──────────────────────────────────
        update_job(job_id, status="downloading", progress=10)

        url = item.get("url", "")
        source = item.get("source", "youtube")
        title = item.get("title", "vocals")
        quality = item.get("quality", "320k")

        if source == "local":
            src = Path(url)
            if not src.exists():
                raise Exception("Uploaded file not found on server")
            dst = job_input_dir / src.name
            shutil.copy2(str(src), str(dst))
            audio_file = str(dst)
            shutil.rmtree(str(src.parent), ignore_errors=True)
        elif source == "spotify":
            audio_file = download_spotify(job_id, url, job_input_dir)
        else:
            audio_file = download_youtube(job_id, url, job_input_dir)

        if not audio_file or not Path(audio_file).exists():
            raise Exception("Download failed — audio file not found")

        update_job(job_id, status="processing", progress=35)

        # ── Stage 2: Separate (Demucs) ─────────────────────────
        # Stream stderr so it is never buffered in Python RAM
        proc = subprocess.Popen(
            [
                "python", "/home/runner/workspace/artifacts/voicelift/demucs_runner.py",
                "--two-stems=vocals",
                "-n", "htdemucs",
                "-o", str(demucs_out_dir),
                str(audio_file),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )

        update_job(job_id, progress=45)

        stderr_tail = []
        for line in proc.stderr:
            stderr_tail.append(line)
            if len(stderr_tail) > 40:       # keep only last 40 lines
                stderr_tail.pop(0)
            m = re.search(r'(\d+)%', line)
            if m:
                pct = int(m.group(1))
                mapped = 45 + int(pct * (82 - 45) / 100)
                update_job(job_id, progress=mapped)

        proc.wait(timeout=1200)

        # Delete input only AFTER Demucs has finished reading it
        shutil.rmtree(str(job_input_dir), ignore_errors=True)

        if proc.returncode != 0:
            raise Exception(f"Separation failed: {''.join(stderr_tail[-20:])[-600:]}")

        update_job(job_id, progress=82)

        # ── Stage 3: Locate vocals.wav ─────────────────────────
        vocals_wav = None
        for wav in demucs_out_dir.rglob("vocals.wav"):
            vocals_wav = wav
            break

        if not vocals_wav:
            raise Exception("Vocals file not found after processing")

        # ── Stage 4: Convert WAV→MP3 (ffmpeg direct) + fetch cover art in parallel ─
        safe_title = sanitize_filename(title)
        mp3_path = job_output_dir / f"{safe_title}.mp3"

        # Kick off thumbnail download in a background thread so it overlaps
        # with the ffmpeg conversion — both finish around the same time.
        thumb_future = concurrent.futures.ThreadPoolExecutor(max_workers=1).submit(
            _fetch_cover, item.get("thumbnail", "")
        )

        # Direct ffmpeg call: WAV→MP3 or WAV→WAV copy based on quality
        if quality == "wav":
            output_path = job_output_dir / f"{safe_title}.wav"
            shutil.copy2(str(vocals_wav), str(output_path))
        else:
            output_path = job_output_dir / f"{safe_title}.mp3"
            bitrate = "128k" if quality == "128k" else "320k"
            subprocess.run(
                ["ffmpeg", "-y", "-i", str(vocals_wav),
                 "-b:a", bitrate, "-f", "mp3", str(output_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
            )

        # Delete the entire demucs working directory now that ffmpeg is done
        shutil.rmtree(str(demucs_out_dir), ignore_errors=True)

        update_job(job_id, progress=92)

        # ── Stage 5: Embed metadata (cover art should be ready by now) ────────
        cover_data, cover_mime = thumb_future.result()
        if quality != "wav":
            embed_metadata(
                output_path,
                title=item.get("title", ""),
                artist=item.get("artist", ""),
                album=item.get("album", ""),
                cover_data=cover_data,
                cover_mime=cover_mime,
            )

        # ── Stage 6: Generate waveform image ─────────────────────────────────
        waveform_path = job_output_dir / f"{safe_title}_waveform.png"
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-i", str(output_path),
                 "-filter_complex", "showwavespic=s=600x80:colors=#22c55e",
                 "-frames:v", "1", str(waveform_path)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30,
            )
            if not waveform_path.exists():
                waveform_path = None
        except Exception:
            waveform_path = None

        elapsed = time.time() - started_at
        increment_stats(elapsed)

        file_ext = ".wav" if quality == "wav" else ".mp3"
        update_job(job_id, status="done", progress=100, output_file=str(output_path),
                   waveform_file=str(waveform_path) if waveform_path else None,
                   file_ext=file_ext)

        # Cleanup runs 120 s after job completes — fully independent of download
        def _deferred_cleanup(jid, out_dir):
            time.sleep(120)
            shutil.rmtree(str(out_dir), ignore_errors=True)
            with jobs_lock:
                jobs.pop(jid, None)

        threading.Thread(
            target=_deferred_cleanup,
            args=(job_id, job_output_dir),
            daemon=True,
        ).start()

    except Exception as e:
        update_job(job_id, status="error", progress=0, error=str(e))
        shutil.rmtree(str(job_input_dir), ignore_errors=True)
        shutil.rmtree(str(job_output_dir), ignore_errors=True)

def _fetch_cover(thumbnail_url):
    """Fetch cover art bytes + MIME type. Returns (data, mime) or (None, None)."""
    if not thumbnail_url:
        return None, None
    try:
        req = urllib.request.Request(thumbnail_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            data = r.read()
            ct = r.headers.get("Content-Type", "image/jpeg").split(";")[0].strip()
            mime = ct if ct.startswith("image/") else "image/jpeg"
            return data, mime
    except Exception:
        return None, None


def embed_metadata(mp3_path, title, artist, album, cover_data=None, cover_mime=None):
    """Write ID3 tags and embed pre-fetched cover art into the MP3."""
    try:
        try:
            tags = ID3(str(mp3_path))
        except ID3NoHeaderError:
            tags = ID3()
        if title:
            tags["TIT2"] = TIT2(encoding=3, text=title)
        if artist:
            tags["TPE1"] = TPE1(encoding=3, text=artist)
        if album:
            tags["TALB"] = TALB(encoding=3, text=album)
        if cover_data:
            tags["APIC"] = APIC(
                encoding=3,
                mime=cover_mime or "image/jpeg",
                type=3,
                desc="Cover",
                data=cover_data,
            )
        tags.save(str(mp3_path))
    except Exception:
        pass  # Never fail the job over metadata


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
    # spotdl v4 — use youtube-music as audio source (most reliable in this env)
    result = subprocess.run(
        [
            "spotdl", "download", url,
            "--output", str(output_dir),
            "--format", "mp3",
            "--audio", "youtube-music",
            "--bitrate", "320k",
        ],
        capture_output=True, text=True, timeout=600,
    )
    # Pick the most-recently-modified audio file produced
    audio_exts = {".mp3", ".wav", ".m4a", ".ogg", ".opus", ".webm"}
    candidates = sorted(
        (f for f in output_dir.iterdir() if f.suffix.lower() in audio_exts),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        raise Exception(f"Spotify download failed: {result.stderr[-400:]}")
    return str(candidates[0])


# ─── YouTube OAuth & Upload ────────────────────────────────────
YOUTUBE_SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]

yt_uploads = {}
yt_uploads_lock = threading.Lock()


def _yt_client_config():
    return {
        "web": {
            "client_id": os.environ.get("GOOGLE_CLIENT_ID", ""),
            "client_secret": os.environ.get("GOOGLE_CLIENT_SECRET", ""),
            "redirect_uris": [],
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    }


def _yt_redirect_uri():
    domains = os.environ.get("REPLIT_DOMAINS", "")
    if domains:
        primary = domains.split(",")[0].strip()
        return f"https://{primary}/auth/youtube/callback"
    return request.url_root.rstrip("/") + "/auth/youtube/callback"


@app.route("/auth/youtube")
def auth_youtube():
    if not os.environ.get("GOOGLE_CLIENT_ID"):
        return "Google credentials not configured.", 503
    from google_auth_oauthlib.flow import Flow
    job_id = request.args.get("job_id", "")
    flow = Flow.from_client_config(_yt_client_config(), scopes=YOUTUBE_SCOPES)
    flow.redirect_uri = _yt_redirect_uri()
    auth_url, state = flow.authorization_url(prompt="consent", access_type="offline")
    session["yt_oauth_state"] = state
    session["yt_pending_job"] = job_id
    return redirect(auth_url)


@app.route("/auth/youtube/callback")
def auth_youtube_callback():
    from google_auth_oauthlib.flow import Flow
    state = session.get("yt_oauth_state", "")
    flow = Flow.from_client_config(_yt_client_config(), scopes=YOUTUBE_SCOPES, state=state)
    flow.redirect_uri = _yt_redirect_uri()
    flow.fetch_token(authorization_response=request.url.replace("http://", "https://"))
    creds = flow.credentials
    session["yt_credentials"] = {
        "token": creds.token,
        "refresh_token": creds.refresh_token,
        "token_uri": creds.token_uri,
        "client_id": creds.client_id,
        "client_secret": creds.client_secret,
        "scopes": list(creds.scopes) if creds.scopes else YOUTUBE_SCOPES,
    }
    return "<script>window.close();</script><p>Authenticated! You can close this window.</p>"


def _do_yt_upload(upload_id, job, creds_data):
    video_path = None
    try:
        import tempfile
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload
        import google.auth.transport.requests

        with yt_uploads_lock:
            yt_uploads[upload_id]["status"] = "preparing"
            yt_uploads[upload_id]["progress"] = 5

        creds = Credentials(
            token=creds_data["token"],
            refresh_token=creds_data.get("refresh_token"),
            token_uri=creds_data["token_uri"],
            client_id=creds_data["client_id"],
            client_secret=creds_data["client_secret"],
            scopes=creds_data["scopes"],
        )
        if not creds.valid and creds.refresh_token:
            creds.refresh(google.auth.transport.requests.Request())

        vocals_path = Path(job["output_file"])
        title = job.get("title", "Vocals")

        with yt_uploads_lock:
            yt_uploads[upload_id]["status"] = "creating_video"
            yt_uploads[upload_id]["progress"] = 15

        tmp = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False)
        video_path = tmp.name
        tmp.close()

        ffmpeg_cmd = [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=#111111:s=1280x720:r=1",
            "-i", str(vocals_path),
            "-c:v", "libx264", "-tune", "stillimage", "-preset", "ultrafast",
            "-c:a", "aac", "-b:a", "192k",
            "-shortest", "-pix_fmt", "yuv420p",
            video_path,
        ]
        result = subprocess.run(ffmpeg_cmd, capture_output=True, timeout=300)
        if result.returncode != 0:
            raise RuntimeError(f"ffmpeg error: {result.stderr.decode()[:300]}")

        with yt_uploads_lock:
            yt_uploads[upload_id]["status"] = "uploading"
            yt_uploads[upload_id]["progress"] = 30

        youtube = build("youtube", "v3", credentials=creds)
        body = {
            "snippet": {
                "title": f"{title} (Vocals)",
                "description": "Extracted using VoiceLift — vocals separated from background music.",
                "tags": ["vocals", "acapella", "voicelift"],
                "categoryId": "10",
            },
            "status": {"privacyStatus": "private"},
        }
        media = MediaFileUpload(video_path, mimetype="video/mp4", resumable=True, chunksize=5 * 1024 * 1024)
        insert_req = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

        response = None
        while response is None:
            status, response = insert_req.next_chunk()
            if status:
                pct = int(status.resumable_progress / status.total_size * 60) + 30
                with yt_uploads_lock:
                    yt_uploads[upload_id]["progress"] = min(pct, 89)

        video_id = response["id"]
        Path(video_path).unlink(missing_ok=True)

        with yt_uploads_lock:
            yt_uploads[upload_id]["status"] = "done"
            yt_uploads[upload_id]["progress"] = 100
            yt_uploads[upload_id]["video_id"] = video_id
            yt_uploads[upload_id]["video_url"] = f"https://youtube.com/watch?v={video_id}"

    except Exception as e:
        if video_path:
            Path(video_path).unlink(missing_ok=True)
        with yt_uploads_lock:
            yt_uploads[upload_id]["status"] = "error"
            yt_uploads[upload_id]["error"] = str(e)


@app.route("/upload-to-youtube/<job_id>", methods=["POST"])
def upload_to_youtube(job_id):
    creds_data = session.get("yt_credentials")
    if not creds_data:
        if not os.environ.get("GOOGLE_CLIENT_ID"):
            return jsonify({"error": "YouTube upload not configured — add GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in Secrets."}), 503
        return jsonify({"needs_auth": True})

    with jobs_lock:
        job = jobs.get(job_id)
    if not job or not job.get("output_file"):
        return jsonify({"error": "Job not found."}), 404
    if not Path(job["output_file"]).exists():
        return jsonify({"error": "File was cleaned up. Download it first before uploading."}), 410

    upload_id = uuid.uuid4().hex[:12]
    with yt_uploads_lock:
        yt_uploads[upload_id] = {"status": "queued", "progress": 0}
    threading.Thread(target=_do_yt_upload, args=(upload_id, dict(job), creds_data), daemon=True).start()
    return jsonify({"upload_id": upload_id})


@app.route("/upload-status/<upload_id>")
def yt_upload_status_route(upload_id):
    with yt_uploads_lock:
        info = yt_uploads.get(upload_id)
    if not info:
        return jsonify({"error": "Not found"}), 404
    return jsonify(info)



# ─── Cleanup thread ───────────────────────────────────────────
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


if __name__ == "__main__":
    INPUT_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    worker_thread = threading.Thread(target=queue_worker, daemon=True)
    worker_thread.start()

    threading.Thread(target=cleanup_old_jobs, daemon=True).start()

    app.run(host="0.0.0.0", port=PORT, debug=False)
