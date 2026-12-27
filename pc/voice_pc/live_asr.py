from collections import deque
from collections.abc import Callable

import numpy as np

RATE = 16000
FRAME = 320


class PauseDetector:
    MARGIN_DB = 9.0
    TAIL_MARGIN_DB = 6.0
    MIN_SPEECH_DB = -44.0
    MAX_FLOOR_DB = -32.0
    ONSET_FRAMES = 4

    def __init__(self, initial_floor_db: float | None = None):
        self.position = 0
        self.last_speech_end = 0
        self.last_activity_end = 0
        self.speech_started = False
        self._levels = deque(maxlen=150)
        self._fixed_base_floor = isinstance(initial_floor_db, (int, float))
        if self._fixed_base_floor:
            self._floor = min(self.MAX_FLOOR_DB, float(initial_floor_db))
            # 按键声和开头的语音不应立即覆盖空闲时测得的底噪。
            self._levels.extend([self._floor] * 15)
        else:
            self._floor = -70.0
        self._base_floor = self._floor
        self._onset = 0
        self._rest = np.empty(0, dtype=np.float32)

    @property
    def silence(self):
        return (self.position - self.last_speech_end) / RATE

    def spoke_since(self, position):
        return self.speech_started and self.last_speech_end > position

    def has_tail_activity_since(self, position):
        return self.speech_started and self.last_activity_end > position

    def feed(self, chunk):
        samples = np.concatenate((self._rest, chunk))
        end = len(samples) // FRAME * FRAME
        self._rest = samples[end:].copy()
        if end == 0:
            return
        frames = samples[:end].reshape(-1, FRAME)
        for level in 10 * np.log10(np.mean(frames * frames, axis=1) + 1e-10):
            self.position += FRAME
            self._levels.append(float(level))
            if len(self._levels) >= 5 and self.position % (FRAME * 5) == 0:
                # 连续有声段不能被逐渐当成底噪，保留大音量语音的检测余量。
                self._floor = min(self.MAX_FLOOR_DB, float(np.percentile(self._levels, 15)))
                if not self._fixed_base_floor and not self.speech_started:
                    self._base_floor = self._floor
            # 连续说话会抬高动态门限，收尾时用开口前的底噪判断轻声尾音。
            if level > max(self.MIN_SPEECH_DB, self._base_floor + self.TAIL_MARGIN_DB):
                self.last_activity_end = self.position
            if level > max(self.MIN_SPEECH_DB, self._floor + self.MARGIN_DB):
                self._onset += 1
                if self._onset >= self.ONSET_FRAMES:
                    self.speech_started = True
                    self.last_speech_end = self.position
            else:
                self._onset = 0


def has_speech(text: str) -> bool:
    return any(ch.isalnum() for ch in text)


def join_segments(parts: list[str]) -> str:
    result = ''
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if result and result[-1].isascii() and result[-1].isalnum() and part[0].isascii() and part[0].isalnum():
            result += ' '
        result += part
    return result


class LiveAsrSession:
    def __init__(self, transcribe_fn: Callable[[np.ndarray], str], pause_sec=0.3, periodic_sec=1.2,
                 commit_min_sec=12.0, commit_pause_sec=0.5, commit_force_sec=24.0,
                 initial_floor_db: float | None = None):
        self.transcribe = transcribe_fn
        self.pause_sec = pause_sec
        self.periodic_sec = periodic_sec
        self.commit_min_sec = commit_min_sec
        self.commit_pause_sec = commit_pause_sec
        self.commit_force_sec = commit_force_sec
        self.detector = PauseDetector(initial_floor_db)
        self.committed_samples = 0
        self.committed_texts = []
        self.total_samples = 0
        self._chunks = []
        self._recorded = []
        self._tail_text = ''
        self._last_rec = 0
        self._preview = ''

    def _recognize_tail(self, *, final=False):
        activity_since = self.detector.has_tail_activity_since if final else self.detector.spoke_since
        has_speech_in_tail = (self.detector.speech_started if final and not self.committed_samples
                              else activity_since(self.committed_samples))
        partial_frame = self.total_samples % FRAME != 0 and self.total_samples != self._last_rec
        needs_decode = not self._tail_text or activity_since(self._last_rec) or partial_frame
        if self._chunks and has_speech_in_tail and needs_decode:
            self._tail_text = self.transcribe(np.concatenate(self._chunks)).strip()
            self._last_rec = self.total_samples
        return join_segments([*self.committed_texts, self._tail_text])

    def append(self, chunk: np.ndarray) -> None:
        if len(chunk) == 0:
            return
        self._recorded.append(chunk)
        self._chunks.append(chunk)
        self.total_samples += len(chunk)
        self.detector.feed(chunk)

    def feed(self, chunk: np.ndarray) -> str | None:
        if len(chunk) == 0:
            return None
        self.append(chunk)
        tail = self.total_samples - self.committed_samples
        elapsed = self.total_samples - self._last_rec
        silence = self.detector.silence
        commit = (tail >= RATE * self.commit_force_sec or
                  (tail >= RATE * self.commit_min_sec and silence >= self.commit_pause_sec))
        paused = tail >= 8000 and silence >= self.pause_sec and elapsed >= 3200
        periodic = elapsed >= self.periodic_sec * RATE and tail >= 8000
        if not commit and not (self.detector.spoke_since(self._last_rec) and (paused or periodic)):
            return None
        preview = self._recognize_tail()
        if commit:
            if self._tail_text:
                self.committed_texts.append(self._tail_text)
            self._chunks.clear()
            self._tail_text = ''
            self.committed_samples = self._last_rec = self.total_samples
        if preview != self._preview and has_speech(preview):
            self._preview = preview
            return preview
        return None

    def recorded_audio(self) -> np.ndarray:
        return np.concatenate(self._recorded) if self._recorded else np.empty(0, dtype=np.float32)

    def finalize(self) -> str:
        text = self._recognize_tail(final=True)
        return text if has_speech(text) else ''
