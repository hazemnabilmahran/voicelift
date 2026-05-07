import os
import uuid
import json
import io
import zipfile
import threading
import concurrent.futures
import time
import subprocess
import shutil
import re
import queue as queue_module
import urllib.request
from pathlib import Path
from flask import Flask, request, jsonify, send_file, render_template, Response
from flask_cors import CORS
import yt_dlp
from mutagen.id3 import ID3, TIT2, TPE1, TALB, APIC, ID3NoHeaderError

app = Flask(__name__)
CORS(app)

PORT = int(os.environ.get("PORT", 5000))
BASE_DIR = Path("/tmp/voicelift")
INPUT_DIR = BASE_DIR / "input"
OUTPUT_DIR = BASE_DIR / "output"
STATS_FILE = BASE_DIR / "stats.json"

BATCH_DIR = BASE_DIR / "batches"
BATCH_SIZE = 50

jobs = {}
jobs_lock = threading.Lock()

# Auto-batch state
_batch_pending = []  # list of (job_id, output_path, title, file_ext)
_batch_counter = 0  # how many batches saved so far
_batch_lock = threading.Lock()

# Track running subprocess per job for cancel support
job_processes = {}
job_processes_lock = threading.Lock()

# Single sequential queue — one song at a time
job_queue = queue_module.Queue()

# ── Global thread pool for thumbnail fetching (reused, not leaked) ────────────
_thumb_pool = concurrent.futures.ThreadPoolExecutor(
    max_workers=6, thread_name_prefix="thumb"
)

# ── Centralized deferred-cleanup queue — ONE thread, not one per job ──────────
_cleanup_queue = queue_module.Queue()


def _cleanup_worker():
    """Single long-running thread that handles all deferred file cleanup."""
    while True:
        job_id, out_dir, delay = _cleanup_queue.get()
        try:
            time.sleep(delay)
            shutil.rmtree(str(out_dir), ignore_errors=True)
            with jobs_lock:
                jobs.pop(job_id, None)
        except Exception:
            pass
        finally:
            _cleanup_queue.task_done()


# ── Look-ahead prefetch ───────────────────────────────────────
# Tracks submission order so we can find the next queued job
job_order = []  # [(job_id, item), …] in submission order
job_order_lock = threading.Lock()

prefetch_cache = {}  # job_id -> audio_file_path (download done)
prefetch_active = set()  # job_ids currently being prefetched
prefetch_lock = threading.Lock()


# ─── Stats (in-memory cache — flushed async, no disk I/O on hot path) ────────
stats_lock = threading.Lock()
_stats_cache = None  # loaded lazily on first access
_stats_dirty = False  # True when cache differs from disk


def _load_stats_from_disk():
    try:
        with open(STATS_FILE) as f:
            return json.load(f)
    except Exception:
        return {"songs_processed": 0, "total_time_seconds": 0, "jobs_count": 0}


def _flush_stats_to_disk():
    """Write cached stats to disk. Called from background thread."""
    global _stats_dirty
    with stats_lock:
        if not _stats_dirty or _stats_cache is None:
            return
        data = dict(_stats_cache)
        _stats_dirty = False
    try:
        with open(STATS_FILE, "w") as f:
            json.dump(data, f)
    except Exception:
        pass


def load_stats():
    global _stats_cache
    with stats_lock:
        if _stats_cache is None:
            _stats_cache = _load_stats_from_disk()
        return dict(_stats_cache)


def increment_stats(elapsed_seconds):
    global _stats_cache, _stats_dirty
    with stats_lock:
        if _stats_cache is None:
            _stats_cache = _load_stats_from_disk()
        _stats_cache["songs_processed"] = _stats_cache.get("songs_processed", 0) + 1
        _stats_cache["total_time_seconds"] = (
            _stats_cache.get("total_time_seconds", 0) + elapsed_seconds
        )
        _stats_cache["jobs_count"] = _stats_cache.get("jobs_count", 0) + 1
        _stats_dirty = True
    # Flush async — never block the processing thread on disk I/O
    threading.Thread(target=_flush_stats_to_disk, daemon=True).start()


@app.route("/cancel/<job_id>", methods=["POST"])
def cancel_job(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
    if not job:
        return jsonify({"error": "Job not found"}), 404
    update_job(job_id, status="cancelled", progress=0)
    with job_processes_lock:
        proc = job_processes.pop(job_id, None)
    if proc:
        try:
            proc.kill()
        except Exception:
            pass
    return jsonify({"ok": True})


@app.route("/stats")
def get_stats():
    s = load_stats()
    jobs_count = s.get("jobs_count", 0)
    avg_secs = (s.get("total_time_seconds", 0) / jobs_count) if jobs_count > 0 else 0
    return jsonify(
        {
            "songs_processed": s.get("songs_processed", 0),
            "avg_time_minutes": round(avg_secs / 60, 1),
            "avg_time_seconds": int(avg_secs),
        }
    )


# ─── Helpers ──────────────────────────────────────────────────
def detect_url_type(url):
    if "youtube.com" in url or "youtu.be" in url or "music.youtube.com" in url:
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
    return re.sub(r'[<>:"/\\|?*]', "_", name)[:100]


def update_job(job_id, **kwargs):
    with jobs_lock:
        if job_id in jobs:
            # Never overwrite a cancelled job with a non-terminal status
            if jobs[job_id].get("status") == "cancelled" and kwargs.get(
                "status"
            ) not in ("cancelled", "error"):
                return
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
        return jsonify(
            {"error": "Unsupported URL. Please use YouTube or YouTube Music links."}
        ), 400
    try:
        return resolve_youtube(url, url_type)
    except Exception as e:
        return jsonify({"error": f"Failed to load URL: {str(e)}"}), 500


def resolve_youtube(url, url_type):
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",
        "skip_download": True,
        "extractor_args": {"youtube": {"player_client": ["android", "web"]}},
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
            items.append(
                {
                    "id": str(uuid.uuid4()),
                    "title": entry.get("title", "Unknown"),
                    "artist": entry.get("uploader") or entry.get("channel") or "",
                    "duration": format_duration(entry.get("duration", 0)),
                    "thumbnail": thumb,
                    "url": vid_url,
                    "source": "youtube",
                }
            )
        return jsonify(
            {
                "type": "playlist",
                "playlist_name": info.get("title", "YouTube Playlist"),
                "items": items,
            }
        )
    else:
        vid_id = info.get("id", "")
        thumb = info.get("thumbnail") or (
            f"https://i.ytimg.com/vi/{vid_id}/mqdefault.jpg" if vid_id else ""
        )
        return jsonify(
            {
                "type": "single",
                "items": [
                    {
                        "id": str(uuid.uuid4()),
                        "title": info.get("title", "Unknown"),
                        "artist": info.get("uploader") or info.get("channel") or "",
                        "duration": format_duration(info.get("duration", 0)),
                        "thumbnail": thumb,
                        "url": url,
                        "source": "youtube",
                    }
                ],
            }
        )


MAX_SONGS_PER_BATCH = 400


def _dedup_items(items):
    """Remove exact/near-duplicate songs before queuing. O(n) — hash-based.
    Normalises: lowercase, strip non-alphanumeric (keeps Arabic Unicode).
    """

    def _norm(s):
        return re.sub(r"[^\w\u0600-\u06ff]", "", (s or "").lower())

    seen = set()
    result = []
    for item in items:
        key = _norm(item.get("title", "")) + "|" + _norm(item.get("artist", ""))
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


@app.route("/process", methods=["POST"])
def process():
    data = request.get_json()
    items = (data or {}).get("items", [])
    if not items:
        return jsonify({"error": "No items provided"}), 400
    # Server-side deduplication — O(n) safety net
    items = _dedup_items(items)
    if len(items) > MAX_SONGS_PER_BATCH:
        return jsonify(
            {"error": f"Too many songs. Maximum is {MAX_SONGS_PER_BATCH} per batch."}
        ), 400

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
        with job_order_lock:
            job_order.append((job_id, item))
        job_queue.put((job_id, item))
        job_results.append({"item_id": item.get("id", ""), "job_id": job_id})

    return jsonify({"jobs": job_results})


@app.route("/status/<job_id>", methods=["GET"])
def get_status(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
    if not job:
        # Fallback: if output file exists on disk, job completed before this restart
        out_dir = OUTPUT_DIR / job_id
        if out_dir.exists():
            for f in out_dir.iterdir():
                if f.suffix in (".mp3", ".wav") and "_waveform" not in f.name:
                    return jsonify({"status": "done", "progress": 100, "error": None})
        return jsonify({"error": "Job not found"}), 404
    return jsonify(
        {
            "status": job["status"],
            "progress": job["progress"],
            "error": job.get("error"),
        }
    )


def _serve_audio_range(filepath, mimetype):
    """Serve an audio file with full HTTP Range support.

    The browser MUST receive Accept-Ranges + Content-Length on the first
    response (or a proper 206) before it can display duration or seek.
    Flask's send_file does not implement this — so we do it manually.
    """
    file_size = os.path.getsize(filepath)
    range_header = request.headers.get("Range", "")

    if range_header:
        # Parse "bytes=start-end" (end is optional)
        byte_range = range_header.strip().replace("bytes=", "")
        parts = byte_range.split("-")
        start = int(parts[0]) if parts[0] else 0
        end = int(parts[1]) if len(parts) > 1 and parts[1] else file_size - 1
        end = min(end, file_size - 1)
        length = end - start + 1

        def generate_chunk():
            with open(filepath, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(65536, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk

        return Response(
            generate_chunk(),
            status=206,
            mimetype=mimetype,
            headers={
                "Content-Range": f"bytes {start}-{end}/{file_size}",
                "Accept-Ranges": "bytes",
                "Content-Length": str(length),
                "Cache-Control": "no-cache",
            },
        )
    else:
        # Non-range request — send full file but advertise range support
        # so the browser immediately knows it can seek + compute duration.
        def generate_full():
            with open(filepath, "rb") as f:
                while True:
                    chunk = f.read(65536)
                    if not chunk:
                        break
                    yield chunk

        return Response(
            generate_full(),
            status=200,
            mimetype=mimetype,
            headers={
                "Accept-Ranges": "bytes",
                "Content-Length": str(file_size),
                "Cache-Control": "no-cache",
            },
        )


@app.route("/download/<job_id>", methods=["GET"])
def download_file(job_id):
    with jobs_lock:
        job = jobs.get(job_id)

    output_file = None
    ext = ".mp3"
    title = "vocals"

    if job and job.get("output_file") and Path(job["output_file"]).exists():
        output_file = job["output_file"]
        ext = job.get("file_ext", ".mp3")
        title = job.get("title", "vocals")
    else:
        # Fallback: scan disk in case server was restarted
        out_dir = OUTPUT_DIR / job_id
        if out_dir.exists():
            for f in out_dir.iterdir():
                if f.suffix in (".mp3", ".wav") and "_waveform" not in f.name:
                    output_file = str(f)
                    ext = f.suffix
                    title = f.stem
                    break

    if not output_file:
        return "Not found", 404, {"Content-Type": "text/plain"}

    mimetype = "audio/wav" if ext == ".wav" else "audio/mpeg"
    dl_name = f"{sanitize_filename(title)}{ext}"
    preview = request.args.get("preview") == "1"

    if preview:
        # Range-aware streaming — required for <audio> duration + seeking
        return _serve_audio_range(output_file, mimetype)

    return send_file(
        output_file, mimetype=mimetype, as_attachment=True, download_name=dl_name
    )


@app.route("/download-zip", methods=["GET", "POST"])
def download_zip():
    """Pack all requested done jobs into a single ZIP and stream it back.
    GET  ?jobs=id1,id2,id3
    POST JSON {job_ids: [...]}
    """
    if request.method == "GET":
        jobs_param = request.args.get("jobs", "")
        job_ids = [j.strip() for j in jobs_param.split(",") if j.strip()]
    else:
        job_ids = (request.json or {}).get("job_ids", [])

    buf = io.BytesIO()
    seen_names = {}  # handle duplicate titles gracefully

    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        with jobs_lock:
            snapshot = [(jid, jobs.get(jid)) for jid in job_ids]

        for jid, job in snapshot:
            # Resolve output file: prefer in-memory job, fall back to disk scan
            out_path = None
            if job and job.get("output_file"):
                p = Path(job["output_file"])
                if p.exists():
                    out_path = p
            if out_path is None:
                # Fallback: scan the job's output directory on disk
                out_dir = OUTPUT_DIR / jid
                if out_dir.exists():
                    for f in out_dir.iterdir():
                        if f.suffix in (".mp3", ".wav") and "_waveform" not in f.name:
                            out_path = f
                            break
            if out_path is None:
                continue

            ext = out_path.suffix
            base = sanitize_filename(out_path.stem)
            name = f"{base}{ext}"
            # Deduplicate names within the same ZIP
            if name in seen_names:
                seen_names[name] += 1
                name = f"{base} ({seen_names[name]}){ext}"
            else:
                seen_names[name] = 0
            zf.write(str(out_path), name)

    buf.seek(0)
    if buf.getbuffer().nbytes <= 22:  # 22 bytes = empty ZIP end-of-central-directory
        return jsonify(
            {"error": "no_files", "message": "Files have expired or not found"}
        ), 404
    return send_file(
        buf,
        mimetype="application/zip",
        as_attachment=True,
        download_name="VoiceLift_Vocals.zip",
    )


@app.route("/upload", methods=["POST"])
def upload_file_route():
    f = request.files.get("file")
    if not f:
        return jsonify({"error": "No file provided"}), 400
    filename = f.filename or "upload"
    ext = Path(filename).suffix.lower()
    if ext not in {".mp3", ".wav", ".m4a", ".ogg", ".flac"}:
        return jsonify(
            {"error": "Unsupported format. Use MP3, WAV, M4A, OGG, or FLAC."}
        ), 400
    item_id = str(uuid.uuid4())
    upload_dir = INPUT_DIR / item_id
    upload_dir.mkdir(parents=True, exist_ok=True)
    save_path = upload_dir / f"upload{ext}"
    f.save(str(save_path))
    title = Path(filename).stem
    return jsonify(
        {
            "type": "single",
            "items": [
                {
                    "id": item_id,
                    "title": title,
                    "artist": "",
                    "duration": "",
                    "thumbnail": "",
                    "url": str(save_path),
                    "source": "local",
                }
            ],
        }
    )


@app.route("/waveform/<job_id>", methods=["GET"])
def get_waveform(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
    wf = None
    if job and job.get("waveform_file") and Path(job["waveform_file"]).exists():
        wf = job["waveform_file"]
    else:
        out_dir = OUTPUT_DIR / job_id
        if out_dir.exists():
            for f in out_dir.iterdir():
                if f.name.endswith("_waveform.png"):
                    wf = str(f)
                    break
    if not wf:
        return "Not found", 404
    return send_file(wf, mimetype="image/png")


# ─── 2 parallel songs (htdemucs uses ~1.5 GB each, safe on 8 GB machines) ─────
MAX_WORKERS = 3
_TOTAL_CPU = os.cpu_count() or 4
# -j controls RAM-expensive chunk parallelism inside Demucs → keep at 1
# Torch threads: give each worker half the cores for actual compute speed
_DEMUCS_J = 1
_TORCH_THREADS = max(1, _TOTAL_CPU // MAX_WORKERS)

_DEMUCS_ENV = {
    **os.environ,
    "OMP_NUM_THREADS": str(_TORCH_THREADS),
    "MKL_NUM_THREADS": str(_TORCH_THREADS),
    "OPENBLAS_NUM_THREADS": str(_TORCH_THREADS),
    "NUMEXPR_NUM_THREADS": str(_TORCH_THREADS),
}


def queue_worker():
    while True:
        job_id, item = job_queue.get()
        try:
            process_item(job_id, item)
        except Exception as e:
            update_job(job_id, status="error", progress=0, error=str(e))
        finally:
            job_queue.task_done()


def _shm_dir(job_id):
    """Use RAM disk when enough space is available, else fall back to disk."""
    shm = Path(f"/dev/shm/vl_{job_id}")
    try:
        st = os.statvfs("/dev/shm")
        free_mb = (st.f_frsize * st.f_bavail) // (1024 * 1024)
        if free_mb >= 500:  # mdx needs ~400-500 MB (lighter than mdx_extra)
            return shm
    except Exception:
        pass
    return BASE_DIR / "output" / job_id / "demucs"


def process_item(job_id, item):
    # Bail out immediately if cancelled while queued
    with jobs_lock:
        if jobs.get(job_id, {}).get("status") == "cancelled":
            return

    job_input_dir = INPUT_DIR / job_id
    job_output_dir = OUTPUT_DIR / job_id
    demucs_out_dir = _shm_dir(job_id)  # RAM disk when space allows
    started_at = time.time()

    try:
        job_input_dir.mkdir(parents=True, exist_ok=True)
        job_output_dir.mkdir(parents=True, exist_ok=True)
        demucs_out_dir.mkdir(parents=True, exist_ok=True)

        # ── Stage 1: Download (or use prefetched file) ─────────
        url = item.get("url", "")
        source = item.get("source", "youtube")
        title = item.get("title", "vocals")
        quality = item.get("quality", "320k")

        with prefetch_lock:
            prefetched = prefetch_cache.pop(job_id, None)

        if prefetched and Path(prefetched).exists():
            # Already downloaded by the previous job's prefetch thread
            update_job(job_id, status="downloading", progress=28)
            dst = job_input_dir / Path(prefetched).name
            shutil.move(prefetched, str(dst))
            shutil.rmtree(str(INPUT_DIR / f"pre_{job_id}"), ignore_errors=True)
            audio_file = str(dst)
        else:
            update_job(job_id, status="downloading", progress=10)
            if source == "local":
                src = Path(url)
                if not src.exists():
                    raise Exception("Uploaded file not found on server")
                dst = job_input_dir / src.name
                shutil.copy2(str(src), str(dst))
                audio_file = str(dst)
                shutil.rmtree(str(src.parent), ignore_errors=True)
            else:
                audio_file = download_youtube(job_id, url, job_input_dir)

        # Check if cancelled during/after download (download_youtube returns None on cancel)
        with jobs_lock:
            if jobs.get(job_id, {}).get("status") == "cancelled":
                return

        if not audio_file or not Path(audio_file).exists():
            raise Exception("Download failed — audio file not found")

        # ── Pre-convert to WAV if needed (soundfile backend requires WAV/FLAC/OGG) ─
        if not audio_file.lower().endswith(".wav"):
            wav_path = str(Path(audio_file).with_suffix(".wav"))
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-i",
                    audio_file,
                    "-ar",
                    "44100",
                    "-ac",
                    "2",
                    wav_path,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
            )
            try:
                os.remove(audio_file)
            except Exception:
                pass
            audio_file = wav_path

        update_job(job_id, status="processing", progress=35)

        # ── Kick off prefetch only when running sequentially ───
        # With 2+ workers each worker downloads its own song, so prefetch
        # would make the 2nd song's download invisible in the UI.
        if MAX_WORKERS == 1:
            threading.Thread(target=_prefetch_next, args=(job_id,), daemon=True).start()

        # ── Stage 2: Separate (Demucs) ─────────────────────────
        # Stream stderr so it is never buffered in Python RAM
        # Check if cancelled before starting Demucs
        with jobs_lock:
            if jobs.get(job_id, {}).get("status") == "cancelled":
                return

        proc = subprocess.Popen(
            [
                "python",
                "/home/runner/workspace/artifacts/voicelift/demucs_runner.py",
                "--two-stems=vocals",
                "-n",
                "htdemucs",
                "--overlap",
                "0.1",
                "-j",
                str(_DEMUCS_J),
                "-o",
                str(demucs_out_dir),
                str(audio_file),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            env=_DEMUCS_ENV,
        )

        # Store process handle for cancel support
        with job_processes_lock:
            job_processes[job_id] = proc

        update_job(job_id, progress=45)

        stderr_tail = []
        for line in proc.stderr:
            stderr_tail.append(line)
            if len(stderr_tail) > 40:  # keep only last 40 lines
                stderr_tail.pop(0)
            m = re.search(r"(\d+)%", line)
            if m:
                pct = int(m.group(1))
                mapped = 45 + int(pct * (82 - 45) / 100)
                update_job(job_id, progress=mapped)

        proc.wait(timeout=1200)

        # Remove process handle after completion
        with job_processes_lock:
            job_processes.pop(job_id, None)

        # Delete input only AFTER Demucs has finished reading it
        shutil.rmtree(str(job_input_dir), ignore_errors=True)

        # Check if cancelled during processing
        with jobs_lock:
            if jobs.get(job_id, {}).get("status") == "cancelled":
                return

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

        # Kick off thumbnail download via shared pool — overlaps with ffmpeg conversion.
        thumb_future = _thumb_pool.submit(_fetch_cover, item.get("thumbnail", ""))

        # Direct ffmpeg call: WAV→MP3 or WAV→WAV copy based on quality
        if quality == "wav":
            output_path = job_output_dir / f"{safe_title}.wav"
            shutil.copy2(str(vocals_wav), str(output_path))
        else:
            output_path = job_output_dir / f"{safe_title}.mp3"
            bitrate = "128k" if quality == "128k" else "320k"
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(vocals_wav),
                    "-b:a",
                    bitrate,
                    "-f",
                    "mp3",
                    str(output_path),
                ],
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
                [
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(output_path),
                    "-filter_complex",
                    "showwavespic=s=600x80:colors=#22c55e",
                    "-frames:v",
                    "1",
                    str(waveform_path),
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
            )
            if not waveform_path.exists():
                waveform_path = None
        except Exception:
            waveform_path = None

        elapsed = time.time() - started_at
        increment_stats(elapsed)

        file_ext = ".wav" if quality == "wav" else ".mp3"
        update_job(
            job_id,
            status="done",
            progress=100,
            output_file=str(output_path),
            waveform_file=str(waveform_path) if waveform_path else None,
            file_ext=file_ext,
        )

        # Register in auto-batch — must happen BEFORE deferred cleanup deletes the file
        _register_batch_song(job_id, str(output_path), title, file_ext)

        # Enqueue cleanup — single shared worker thread handles all jobs
        _cleanup_queue.put((job_id, job_output_dir, 3600))

    except Exception as e:
        update_job(job_id, status="error", progress=0, error=str(e))
        shutil.rmtree(str(job_input_dir), ignore_errors=True)
        shutil.rmtree(str(job_output_dir), ignore_errors=True)


def _register_batch_song(job_id, output_path, title, file_ext):
    """Add a completed song to the pending batch. Flush to disk when BATCH_SIZE reached."""
    global _batch_counter
    with _batch_lock:
        _batch_pending.append((job_id, output_path, title, file_ext))
        if len(_batch_pending) >= BATCH_SIZE:
            _flush_batch()


def _flush_batch(force=False):
    """Write current pending songs to a ZIP on disk. Must be called with _batch_lock held."""
    global _batch_counter, _batch_pending
    if not _batch_pending:
        return None
    _batch_counter += 1
    n = _batch_counter
    count = len(_batch_pending)
    zip_name = f"batch_{n:03d}_{count}songs.zip"
    zip_path = BATCH_DIR / zip_name

    seen_names = {}
    try:
        with zipfile.ZipFile(str(zip_path), "w", zipfile.ZIP_STORED) as zf:
            for jid, out_path, t, ext in _batch_pending:
                p = Path(out_path)
                if not p.exists():
                    continue
                base = sanitize_filename(t or "vocals")
                name = f"{base}{ext}"
                if name in seen_names:
                    seen_names[name] += 1
                    name = f"{base} ({seen_names[name]}){ext}"
                else:
                    seen_names[name] = 0
                zf.write(str(p), name)
        _batch_pending = []
        return zip_name
    except Exception:
        return None


@app.route("/batches", methods=["GET"])
def list_batches():
    """Return list of saved batch ZIPs ordered newest-first."""
    try:
        files = sorted(BATCH_DIR.iterdir(), key=lambda p: p.stat().st_mtime)
        result = []
        for p in files:
            if p.suffix == ".zip":
                result.append(
                    {
                        "filename": p.name,
                        "size_mb": round(p.stat().st_size / 1_048_576, 1),
                        "created_at": int(p.stat().st_mtime),
                    }
                )
        return jsonify({"batches": result})
    except Exception:
        return jsonify({"batches": []})


@app.route("/batch/<filename>", methods=["GET"])
def download_batch(filename):
    """Serve a saved batch ZIP."""
    safe = re.sub(r"[^A-Za-z0-9_.\\-]", "", filename)
    p = BATCH_DIR / safe
    if not p.exists() or p.suffix != ".zip":
        return "Not found", 404
    return send_file(
        str(p), mimetype="application/zip", as_attachment=True, download_name=safe
    )


@app.route("/flush-batch", methods=["POST"])
def flush_batch_now():
    """Manually flush whatever songs are pending into a batch ZIP."""
    with _batch_lock:
        name = _flush_batch()
    if name:
        return jsonify({"ok": True, "filename": name})
    return jsonify({"ok": False, "message": "No pending songs"})


def _fetch_cover(thumbnail_url):
    """Fetch cover art bytes + MIME type. Returns (data, mime) or (None, None)."""
    if not thumbnail_url:
        return None, None
    try:
        req = urllib.request.Request(
            thumbnail_url, headers={"User-Agent": "Mozilla/5.0"}
        )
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


def _prefetch_next(current_job_id):
    """While Demucs runs on current_job_id, download the next queued job's audio."""
    with job_order_lock:
        order_snapshot = list(job_order)

    ids = [jid for jid, _ in order_snapshot]
    try:
        idx = ids.index(current_job_id)
    except ValueError:
        return

    for next_jid, next_item in order_snapshot[idx + 1 :]:
        with jobs_lock:
            next_status = jobs.get(next_jid, {}).get("status")
        if next_status != "queued":
            continue

        with prefetch_lock:
            if next_jid in prefetch_active or next_jid in prefetch_cache:
                return
            prefetch_active.add(next_jid)

        source = next_item.get("source", "youtube")
        url = next_item.get("url", "")
        prefetch_dir = INPUT_DIR / f"pre_{next_jid}"

        try:
            prefetch_dir.mkdir(parents=True, exist_ok=True)
            if source == "local":
                audio_file = url  # already on disk
            else:
                audio_file = download_youtube(next_jid, url, prefetch_dir)

            if audio_file and Path(audio_file).exists():
                with prefetch_lock:
                    prefetch_cache[next_jid] = audio_file
            else:
                shutil.rmtree(str(prefetch_dir), ignore_errors=True)
        except Exception:
            shutil.rmtree(str(prefetch_dir), ignore_errors=True)
        finally:
            with prefetch_lock:
                prefetch_active.discard(next_jid)
        return  # Only prefetch the very next queued job


def download_youtube(job_id, url, output_dir):
    """Download audio via yt-dlp CLI subprocess so cancel can kill it."""
    output_template = str(output_dir / "%(title)s.%(ext)s")

    import base64, tempfile

    cookies_env = os.environ.get("YOUTUBE_COOKIES", "")
    if cookies_env:
        _cookies_tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".txt")
        _cookies_tmp.write(base64.b64decode(cookies_env))
        _cookies_tmp.close()
        cookies_path = _cookies_tmp.name
    else:
        cookies_path = ""

    cmd = [
        "yt-dlp",
        "--format",
        "bestaudio[ext=m4a]/bestaudio/best",
        "--output",
        output_template,
        "--quiet",
        "--no-warnings",
        "--extract-audio",
        "--audio-format",
        "wav",
        "--extractor-args",
        "youtube:player_client=tv_embedded,android,web",
        *(["--cookies", cookies_path] if os.path.exists(cookies_path) else []),
        url,
    ]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    # Register so /cancel can kill this process immediately
    with job_processes_lock:
        job_processes[job_id] = proc

    stderr_out = ""
    try:
        _, stderr_out = proc.communicate(timeout=600)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise Exception("YouTube download timed out (10 min)")
    finally:
        with job_processes_lock:
            job_processes.pop(job_id, None)

    # Return None silently if cancelled (process was killed)
    with jobs_lock:
        if jobs.get(job_id, {}).get("status") == "cancelled":
            return None

    if proc.returncode != 0:
        raise Exception(
            f"yt-dlp failed (exit {proc.returncode}): {(stderr_out or '').strip()}"
        )

    for f in output_dir.iterdir():
        if f.suffix.lower() in (".wav", ".mp3", ".webm", ".m4a", ".opus", ".ogg"):
            return str(f)
    return None


# ─── Cleanup thread ───────────────────────────────────────────
def cleanup_old_jobs():
    while True:
        try:
            time.sleep(300)
            cutoff = time.time() - 3600
            with jobs_lock:
                old_ids = [
                    jid
                    for jid, j in list(jobs.items())
                    if j.get("created_at", 0) < cutoff
                ]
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
    BATCH_DIR.mkdir(parents=True, exist_ok=True)

    for _ in range(MAX_WORKERS):
        threading.Thread(target=queue_worker, daemon=True).start()

    # Single cleanup worker — replaces per-job deferred threads
    threading.Thread(target=_cleanup_worker, daemon=True, name="cleanup").start()

    threading.Thread(target=cleanup_old_jobs, daemon=True).start()

    app.run(host="0.0.0.0", port=PORT, debug=False)
