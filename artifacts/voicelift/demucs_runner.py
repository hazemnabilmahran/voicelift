"""
Wrapper around demucs that replaces torchaudio.save with soundfile.write
so torchcodec is never invoked.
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


def _sf_save(path, waveform, sample_rate, *args, **kwargs):
    """Drop-in replacement for torchaudio.save using soundfile."""
    arr = waveform.cpu().numpy()
    if arr.ndim == 2:
        arr = arr.T
    sf.write(str(path), arr, int(sample_rate))


torchaudio.save = _sf_save

from demucs.__main__ import main

if __name__ == "__main__":
    main()
