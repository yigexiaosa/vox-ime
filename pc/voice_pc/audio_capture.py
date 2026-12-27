from collections import deque
from threading import Lock

import numpy as np
import sounddevice as sd


def input_devices():
    return [(index, item['name']) for index, item in enumerate(sd.query_devices())
            if item['max_input_channels'] > 0]


class AudioCapture:
    def __init__(self, settings, on_chunk, on_level):
        self.buffer = deque(maxlen=max(0, settings.pre_roll_ms // 80))
        self._idle_db = deque(maxlen=40)
        self.on_chunk = on_chunk
        self.on_level = on_level
        self.active = False
        self.lock = Lock()
        self.stream = None
        self.device = None
        if settings.mic_device:
            self.device = next((i for i, name in input_devices() if settings.mic_device.lower() in name.lower()), None)

    def open(self, device):
        if self.stream:
            self.stream.close()
        with self.lock:
            self.buffer.clear()
            self._idle_db.clear()
        self.stream = sd.InputStream(device=device, samplerate=16000, channels=1,
                                     dtype='float32', blocksize=1280, callback=self.receive)
        self.stream.start()
        self.device = device

    def receive(self, data, frames, timing, status):
        chunk = data[:, 0].copy()
        with self.lock:
            if self.active:
                self.on_chunk(chunk)
                self.on_level(float(np.sqrt(np.mean(chunk * chunk))))
            else:
                self.buffer.append(chunk)
                self._idle_db.append(float(10 * np.log10(np.mean(chunk * chunk) + 1e-10)))

    def noise_floor_db(self) -> float | None:
        with self.lock:
            return float(np.percentile(self._idle_db, 20)) if self._idle_db else None

    def begin(self):
        with self.lock:
            for chunk in self.buffer:
                self.on_chunk(chunk)
            self.buffer.clear()
            self.active = True

    def stop(self):
        with self.lock:
            self.active = False

    def close(self):
        if self.stream:
            self.stream.close()
