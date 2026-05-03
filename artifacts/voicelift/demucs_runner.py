"""
Wrapper around demucs that replaces torchaudio.load / torchaudio.save
with soundfile equivalents so torchcodec is never invoked.
"""
import os
import sys

# Threads per process — app.py divides total cores across MAX_WORKERS
_NCPU = str(max(1, (os.cpu_count() or 4) // 2))
os.environ.setdefault("OMP_NUM_THREADS",      _NCPU)
os.environ.setdefault("MKL_NUM_THREADS",      _NCPU)
os.environ.setdefault("OPENBLAS_NUM_THREADS", _NCPU)

import torch
torch.set_num_threads(int(_NCPU))
torch.set_num_interop_threads(max(1, int(_NCPU) // 2))

import numpy as np
import soundfile as sf
import torchaudio


def _sf_load(path, frame_offset=0, num_frames=-1,
             normalize=True, channels_first=True,
             format=None, backend=None):
    """Drop-in replacement for torchaudio.load using soundfile."""
    data, sample_rate = sf.read(str(path), always_2d=True, dtype="float32")
    # soundfile returns (frames, channels) → transpose to (channels, frames)
    waveform = torch.from_numpy(data.T.copy())
    if frame_offset > 0:
        waveform = waveform[:, frame_offset:]
    if num_frames != -1:
        waveform = waveform[:, :num_frames]
    return waveform, sample_rate


def _sf_save(path, waveform, sample_rate, *args, **kwargs):
    """Drop-in replacement for torchaudio.save using soundfile."""
    arr = waveform.cpu().numpy()
    if arr.ndim == 2:
        arr = arr.T
    sf.write(str(path), arr, int(sample_rate))


torchaudio.load = _sf_load
torchaudio.save = _sf_save

from demucs.__main__ import main

if __name__ == "__main__":
    main()
