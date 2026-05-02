"""
Wrapper around demucs that replaces torchaudio.save with soundfile.write
so torchcodec is never invoked.
"""
import sys
import numpy as np
import soundfile as sf
import torchaudio


def _sf_save(path, waveform, sample_rate, *args, **kwargs):
    """Drop-in replacement for torchaudio.save using soundfile."""
    arr = waveform.cpu().numpy()
    if arr.ndim == 2:
        arr = arr.T
    sf.write(str(path), arr, int(sample_rate))


torchaudio.save = _sf_save
import torchaudio.backend.common
torchaudio.backend.common.AudioMetaData  # keep imports alive

from demucs.__main__ import main

if __name__ == "__main__":
    main()
