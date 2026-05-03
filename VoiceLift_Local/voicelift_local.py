"""
VoiceLift Local — Vocal Extractor
Paste your YouTube playlist / album / single URL and press Enter.
Works on Windows (CUDA GPU) and Mac (Apple Silicon MPS / Intel CPU).

Requirements — run ONCE before first use:
    pip install demucs yt-dlp mutagen soundfile

Usage:
    python voicelift_local.py
"""

import os, sys, time, shutil, subprocess, urllib.request, io, pathlib, re

# ── Auto-bundled ffmpeg (no manual install needed) ────────────────────────────
try:
    from imageio_ffmpeg import get_ffmpeg_exe as _get_ffmpeg
    _ffmpeg = _get_ffmpeg()
    os.environ["PATH"] = str(pathlib.Path(_ffmpeg).parent) + os.pathsep + os.environ.get("PATH", "")
    FFMPEG = _ffmpeg
except Exception:
    FFMPEG = "ffmpeg"  # fall back to system ffmpeg if available

# ── Detect best device ────────────────────────────────────────────────────────
def get_device():
    try:
        import torch
        if torch.cuda.is_available():
            print(f"  GPU found: {torch.cuda.get_device_name(0)} (CUDA) ✅")
            return "cuda"
        if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            print("  GPU found: Apple Silicon MPS ✅")
            return "mps"
    except ImportError:
        pass
    print("  No GPU found — using CPU (slower)")
    return "cpu"

# ── Embed cover art into MP3 ──────────────────────────────────────────────────
def embed_cover(mp3_path, thumb_url, title, artist=""):
    try:
        from mutagen.id3 import ID3, TIT2, TPE1, APIC, ID3NoHeaderError
        try:
            tags = ID3(str(mp3_path))
        except ID3NoHeaderError:
            tags = ID3()
        tags["TIT2"] = TIT2(encoding=3, text=title)
        if artist:
            tags["TPE1"] = TPE1(encoding=3, text=artist)
        if thumb_url:
            try:
                req = urllib.request.Request(thumb_url, headers={"User-Agent": "Mozilla/5.0"})
                data = urllib.request.urlopen(req, timeout=10).read()
                mime = "image/jpeg" if thumb_url.lower().endswith(".jpg") else "image/jpeg"
                tags["APIC"] = APIC(encoding=3, mime=mime, type=3, desc="Cover", data=data)
            except Exception:
                pass
        tags.save(str(mp3_path))
    except Exception as e:
        print(f"    (metadata skip: {e})")

# ── Sanitize filename ─────────────────────────────────────────────────────────
def safe_name(name):
    name = re.sub(r'[\\/:*?"<>|]', "_", name)
    return name.strip()[:120] or "vocals"

# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    print("=" * 60)
    print("  VoiceLift Local — Vocal Extractor")
    print("=" * 60)

    url = input("\n  Paste YouTube playlist / album / single URL:\n  > ").strip()
    if not url:
        print("No URL entered. Exiting.")
        sys.exit(1)

    quality = input("\n  Output quality? [1] 320k MP3  [2] 128k MP3  [3] WAV\n  > ").strip()
    bitrate = {"1": "320k", "2": "128k", "3": "wav"}.get(quality, "320k")

    out_dir = pathlib.Path("VoiceLift_Output")
    tmp_dir = pathlib.Path("VoiceLift_Temp")
    out_dir.mkdir(exist_ok=True)
    tmp_dir.mkdir(exist_ok=True)

    print("\n  Detecting hardware…")
    device = get_device()

    # ── Step 1: Fetch playlist info ───────────────────────────────────────────
    print("\n  Fetching playlist info…")
    try:
        import yt_dlp
    except ImportError:
        print("\n  ERROR: yt-dlp not found. Run: pip install yt-dlp demucs mutagen soundfile")
        sys.exit(1)

    ydl_opts = {"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True}
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)

    entries = info.get("entries") or [info]
    total = len(entries)
    print(f"  Found {total} song(s)\n")

    # ── Process each song ─────────────────────────────────────────────────────
    for idx, entry in enumerate(entries, 1):
        title  = entry.get("title", f"track_{idx}")
        thumb  = entry.get("thumbnail", "")
        artist = entry.get("uploader", "")
        vid_url = entry.get("url") or entry.get("webpage_url") or url
        safe   = safe_name(title)

        ext_out = ".wav" if bitrate == "wav" else ".mp3"
        final_path = out_dir / f"{safe}{ext_out}"

        if final_path.exists():
            print(f"[{idx}/{total}] Skipping (already done): {title[:55]}")
            continue

        print(f"[{idx}/{total}] {title[:55]}")

        song_tmp = tmp_dir / f"song_{idx}"
        song_tmp.mkdir(exist_ok=True)
        demucs_out = tmp_dir / f"demucs_{idx}"

        try:
            # Download
            print(f"         Downloading…", end=" ", flush=True)
            t0 = time.time()
            dl_opts = {
                "quiet": True,
                "no_warnings": True,
                "format": "bestaudio/best",
                "outtmpl": str(song_tmp / "audio.%(ext)s"),
                "ffmpeg_location": str(pathlib.Path(FFMPEG).parent),
                "postprocessors": [{
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "wav",
                    "preferredquality": "0",
                }],
            }
            with yt_dlp.YoutubeDL(dl_opts) as ydl:
                ydl.download([vid_url])

            audio_files = list(song_tmp.glob("*.wav")) + list(song_tmp.glob("*.m4a")) + list(song_tmp.glob("*.mp3"))
            if not audio_files:
                raise Exception("Download produced no audio file")
            audio_file = audio_files[0]
            print(f"{time.time()-t0:.0f}s")

            # Demucs
            print(f"         Separating vocals…", end=" ", flush=True)
            t1 = time.time()
            cmd = [
                sys.executable, "-m", "demucs.separate",
                "--two-stems=vocals",
                "-n", "mdx_extra",
                "-d", device,
                "-o", str(demucs_out),
                str(audio_file),
            ]
            result = subprocess.run(cmd, capture_output=True, text=True)
            if result.returncode != 0:
                raise Exception(result.stderr[-300:])
            print(f"{time.time()-t1:.0f}s")

            # Find vocals.wav
            vocals = list(demucs_out.rglob("vocals.wav"))
            if not vocals:
                raise Exception("vocals.wav not found")
            vocals_wav = vocals[0]

            # Convert / copy to output
            if bitrate == "wav":
                shutil.copy2(str(vocals_wav), str(final_path))
            else:
                subprocess.run(
                    [FFMPEG, "-y", "-i", str(vocals_wav),
                     "-b:a", bitrate, "-f", "mp3", str(final_path)],
                    capture_output=True, check=True
                )

            # Embed cover art + title
            if bitrate != "wav":
                embed_cover(final_path, thumb, title, artist)

            print(f"         Saved → {final_path.name}")

        except Exception as e:
            print(f"\n  ⚠️  Error on '{title[:40]}': {e}")

        finally:
            shutil.rmtree(str(song_tmp), ignore_errors=True)
            shutil.rmtree(str(demucs_out), ignore_errors=True)

    print(f"\n{'='*60}")
    print(f"  Done! Files saved to: {out_dir.resolve()}")
    print(f"{'='*60}")
    input("\n  Press Enter to exit…")

if __name__ == "__main__":
    main()
