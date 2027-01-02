from collections import deque
from collections.abc import Callable
from threading import Lock

import numpy as np

RATE = 16000
FRAME = 320


class PauseDetector:
    def __init__(self, initial_floor_db: float | None = None, *, margin_db=9.0, tail_margin_db=6.0,
                 min_speech_db=-44.0, max_floor_db=-32.0, onset_frames=4):
        self.margin_db = margin_db
        self.tail_margin_db = tail_margin_db
        self.min_speech_db = min_speech_db
        self.max_floor_db = max_floor_db
        self.onset_frames = onset_frames
        self.position = 0
        self.last_speech_end = 0
        self.last_activity_end = 0
        self.speech_started = False
        self._levels = deque(maxlen=150)
        self._fixed_base_floor = isinstance(initial_floor_db, (int, float))
        if self._fixed_base_floor:
            self._floor = min(self.max_floor_db, float(initial_floor_db))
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
                self._floor = min(self.max_floor_db, float(np.percentile(self._levels, 15)))
                if not self._fixed_base_floor and not self.speech_started:
                    self._base_floor = self._floor
            # 连续说话会抬高动态门限，收尾时用开口前的底噪判断轻声尾音。
            if level > max(self.min_speech_db, self._base_floor + self.tail_margin_db):
                self.last_activity_end = self.position
            if level > max(self.min_speech_db, self._floor + self.margin_db):
                self._onset += 1
                if self._onset >= self.onset_frames:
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
                 initial_floor_db: float | None = None, *, vad_margin_db=9., vad_tail_margin_db=6.,
                 vad_min_speech_db=-44., vad_max_floor_db=-32., vad_onset_frames=4):
        self.transcribe = transcribe_fn
        self.pause_sec = pause_sec
        self.periodic_sec = periodic_sec
        self.commit_min_sec = commit_min_sec
        self.commit_pause_sec = commit_pause_sec
        self.commit_force_sec = commit_force_sec
        self.detector = PauseDetector(initial_floor_db, margin_db=vad_margin_db, tail_margin_db=vad_tail_margin_db,
                                      min_speech_db=vad_min_speech_db, max_floor_db=vad_max_floor_db,
                                      onset_frames=vad_onset_frames)
        self.committed_samples = 0
        self.committed_texts = []
        self.total_samples = 0
        self._chunks = []
        self._recorded = []
        self._tail_text = ''
        self._last_rec = 0
        self._preview = ''
        self._state_lock = Lock()
        self._decode_lock = Lock()

    def _should_commit_locked(self) -> bool:
        tail = self.total_samples - self.committed_samples
        return (tail >= RATE * self.commit_force_sec or
                (tail >= RATE * self.commit_min_sec and self.detector.silence >= self.commit_pause_sec))

    def _should_preview_locked(self) -> bool:
        tail = self.total_samples - self.committed_samples
        elapsed = self.total_samples - self._last_rec
        paused = tail >= 8000 and self.detector.silence >= self.pause_sec and elapsed >= 3200
        periodic = elapsed >= self.periodic_sec * RATE and tail >= 8000
        return self._should_commit_locked() or (self.detector.spoke_since(self._last_rec) and (paused or periodic))

    def append(self, chunk: np.ndarray) -> bool:
        if len(chunk) == 0:
            return False
        with self._state_lock:
            self._recorded.append(chunk)
            self._chunks.append(chunk)
            self.total_samples += len(chunk)
            self.detector.feed(chunk)
            return self._should_preview_locked()

    def should_preview(self) -> bool:
        with self._state_lock:
            return self._should_preview_locked()

    def current_draft(self) -> str:
        with self._state_lock:
            return self._preview

    def speech_started(self) -> bool:
        with self._state_lock:
            return self.detector.speech_started

    def recorded_audio(self) -> np.ndarray:
        with self._state_lock:
            chunks = list(self._recorded)
        return np.concatenate(chunks) if chunks else np.empty(0, dtype=np.float32)

    def _decode(self, *, final: bool, should_abort: Callable[[], bool] | None = None) -> str | None:
        # 本地预览和收尾共用解码器，推理期间仍允许追加和导出录音。
        with self._decode_lock:
            if should_abort and should_abort():
                return None
            with self._state_lock:
                if not final and not self._should_preview_locked():
                    return None
                end = self.total_samples
                commit = not final and self._should_commit_locked()
                chunk_count = len(self._chunks)
                activity_since = self.detector.has_tail_activity_since if final else self.detector.spoke_since
                has_speech_in_tail = (self.detector.speech_started if final and not self.committed_samples
                                      else activity_since(self.committed_samples))
                partial_frame = end % FRAME != 0 and end != self._last_rec
                needs_decode = not self._tail_text or activity_since(self._last_rec) or partial_frame
                audio = np.concatenate(self._chunks) if chunk_count and has_speech_in_tail and needs_decode else None

            if audio is not None:
                if should_abort and should_abort():
                    return None
                decoded = self.transcribe(audio).strip()
            if should_abort and should_abort():
                return None

            with self._state_lock:
                if audio is not None:
                    self._tail_text = decoded
                    self._last_rec = end
                preview = join_segments([*self.committed_texts, self._tail_text])
                if commit:
                    if self._tail_text:
                        self.committed_texts.append(self._tail_text)
                    # 推理期间新收到的音频属于下一段。
                    del self._chunks[:chunk_count]
                    self._tail_text = ''
                    self.committed_samples = self._last_rec = end
                if final:
                    return preview if has_speech(preview) else ''
                if preview != self._preview and has_speech(preview):
                    self._preview = preview
                    return preview
                return None

    def recognize_latest_preview(self, should_abort: Callable[[], bool] | None = None) -> str | None:
        return self._decode(final=False, should_abort=should_abort)

    def finalize(self, should_abort: Callable[[], bool] | None = None) -> str:
        return self._decode(final=True, should_abort=should_abort) or ''

    def feed(self, chunk: np.ndarray) -> str | None:
        return self.recognize_latest_preview() if self.append(chunk) else None
