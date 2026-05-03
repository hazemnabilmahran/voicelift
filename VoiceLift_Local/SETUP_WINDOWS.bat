@echo off
echo ============================================
echo  VoiceLift Local - Windows Setup
echo ============================================
echo.
echo Installing required packages (including ffmpeg)...
pip install demucs yt-dlp mutagen soundfile "imageio[ffmpeg]"
echo.
echo Setup complete!
echo.
echo To run, double-click RUN_WINDOWS.bat
pause
