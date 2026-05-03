@echo off
echo ============================================================
echo  VoiceLift Windows Setup
echo ============================================================
echo.

python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python not found!
    echo Please install Python from https://www.python.org/downloads/
    echo Make sure to check "Add Python to PATH" during install.
    pause
    exit /b 1
)

echo Step 1/3 - Installing PyTorch with CUDA (GPU support)...
echo This may take several minutes on first run.
pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu121

echo.
echo Step 2/3 - Installing Demucs...
pip install demucs

echo.
echo Step 3/3 - Installing other dependencies (includes ffmpeg)...
pip install -r requirements.txt

echo.
echo ============================================================
echo  Setup complete! Double-click RUN.bat to start VoiceLift.
echo ============================================================
pause
