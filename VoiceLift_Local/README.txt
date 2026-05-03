VoiceLift Local — Vocal Extractor
===================================

REQUIREMENTS
------------
Python 3.8 or later must be installed.
Download from: https://www.python.org/downloads/

SETUP (run once)
----------------
Windows:  Double-click SETUP_WINDOWS.bat
Mac:      Open Terminal, run: bash SETUP_MAC.sh

RUN
---
Windows:  Double-click RUN_WINDOWS.bat
Mac:      Open Terminal, run: python3 voicelift_local.py

HOW IT WORKS
------------
1. Paste your YouTube playlist / album / single link
2. Choose quality (320k MP3 recommended)
3. Wait — songs are saved to "VoiceLift_Output" folder
   with original names and album art embedded

SPEED (approximate for 220 songs)
----------------------------------
Windows + NVIDIA GPU  →  30-60 minutes
Mac M1/M2/M3          →  45-90 minutes
CPU only              →  4-8 hours

OUTPUT
------
VoiceLift_Output/
   Song Name.mp3   ← original name, cover art embedded
   Song Name 2.mp3
   ...
