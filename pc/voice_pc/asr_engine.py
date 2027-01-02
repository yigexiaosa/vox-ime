import logging
import threading
from pathlib import Path

import numpy as np
import sherpa_onnx

from .config import OFFLINE, ROOT
from .config_store import LocalAsrConfig


def model_path(directory, *patterns):
    for pattern in patterns:
        for candidate in sorted(directory.glob(pattern)):
            if candidate.is_file() and candidate.stat().st_size:
                return str(candidate)
    raise FileNotFoundError(f'{directory}: {patterns}. Run scripts/download_models.py')


class OfflineAsrEngine:
    model_name = 'sense-voice'

    def __init__(self, provider='auto', *, local_config=None):
        config = local_config or LocalAsrConfig(provider=provider)
        provider = config.provider
        directory = ROOT / config.model_dir if config.model_dir else OFFLINE
        self.lock = threading.Lock()
        self.options = dict(model=model_path(directory, 'model.int8.onnx', 'model.onnx'),
                            tokens=model_path(directory, 'tokens.txt'), num_threads=config.num_threads,
                            language=config.language, use_itn=config.use_itn)
        self.provider = 'cpu'
        if provider != 'cpu':
            # CPU wheels silently accept provider='cuda' and run on CPU.
            site_packages = Path(sherpa_onnx.__file__).resolve().parent.parent
            sherpa_packages = (path for path in site_packages.glob('sherpa_onnx*') if path.is_dir())
            if any(dll for package in sherpa_packages for dll in package.rglob('onnxruntime_providers_cuda.dll')):
                try:
                    self.recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(provider='cuda', **self.options)
                    self.provider = 'cuda'
                    return
                except (RuntimeError, OSError, ValueError):
                    logging.warning('CUDA initialization failed, falling back to CPU')
            else:
                logging.warning('No CUDA provider in sherpa-onnx installation, using CPU')
        self.recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(provider='cpu', **self.options)

    def transcribe(self, samples_16k):
        if not len(samples_16k):
            return ''
        with self.lock:
            stream = self.recognizer.create_stream()
            stream.accept_waveform(16000, np.ascontiguousarray(samples_16k, dtype=np.float32))
            self.recognizer.decode_stream(stream)
            return stream.result.text.strip()
