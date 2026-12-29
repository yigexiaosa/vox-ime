import ctypes
import json
import logging
import re
import struct
import subprocess
import sys
from contextlib import ExitStack
from ctypes import wintypes
from pathlib import Path
from threading import Event, RLock, Thread, Timer, current_thread
from time import monotonic

import numpy as np
import win32gui
import win32pdh
import win32ui


_print_window = ctypes.windll.user32.PrintWindow
_print_window.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
_print_window.restype = wintypes.BOOL
_PRIVATE_TITLES = ('inprivate', 'incognito', '无痕', '隐私模式', '隐身', 'password', '密码')
_SENSITIVE_LINE = re.compile(r'password|密码|验证码|密钥|api[ _-]?key|bearer\s|sk-[a-z0-9._-]{8,}|[a-z0-9_-]{36,}', re.I)
_TERM = re.compile(r'(?<![A-Za-z0-9._+-])[A-Za-z][A-Za-z0-9._+-]{1,31}(?![A-Za-z0-9._+-])')
_STOP_WORDS = set('the and for with from this that have your http https www com true false none null '
                  'are you can not will was has all its our use but into out new only any then when '
                  'what or to in is as an it of on at by be if we my do'.split())


def is_privacy_blocked(app_name, window_title, blocked_apps):
    blocked = {app.strip().casefold() for app in blocked_apps.split(',') if app.strip()}
    title = window_title.casefold()
    return not app_name or app_name.casefold() in blocked or any(word in title for word in _PRIVATE_TITLES)


def compute_crop_rect(window_rect, caret_pos) -> tuple[int, int, int, int]:
    left, top, right, bottom = window_rect
    width, height = right - left, bottom - top
    crop_w = min(width, 1300)
    crop_h = min(height, max(840, int(height * 0.60)), 1200)
    if caret_pos and left <= caret_pos[0] < right and top <= caret_pos[1] < bottom:
        x = max(left, min(right - crop_w, caret_pos[0] - crop_w // 2))
        y = max(top, min(bottom - crop_h, caret_pos[1] - int(crop_h * 0.8)))
    else:
        x = right - crop_w
        y = top + int((height - crop_h) * 0.65)
    return x, y, x + crop_w, y + crop_h


def capture_window(hwnd, max_side=1300, caret_pos=None) -> tuple[np.ndarray, tuple[int, int, int, int]] | None:
    import cv2

    if not hwnd or not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
        return None
    rect = win32gui.GetWindowRect(hwnd)
    width, height = rect[2] - rect[0], rect[3] - rect[1]
    if min(width, height, max_side) <= 0 or width * height > 40_000_000:
        return None
    with ExitStack() as cleanup:
        handle = win32gui.GetWindowDC(hwnd)
        cleanup.callback(win32gui.ReleaseDC, hwnd, handle)
        source = win32ui.CreateDCFromHandle(handle)
        memory = source.CreateCompatibleDC()
        cleanup.callback(memory.DeleteDC)
        bitmap = win32ui.CreateBitmap()
        bitmap.CreateCompatibleBitmap(source, width, height)
        cleanup.callback(win32gui.DeleteObject, bitmap.GetHandle())
        previous = memory.SelectObject(bitmap)
        cleanup.callback(memory.SelectObject, previous)
        if not _print_window(hwnd, memory.GetSafeHdc(), 2):
            return None
        pixels = bitmap.GetBitmapBits(True)
    image = np.frombuffer(pixels, dtype=np.uint8).reshape(height, width, 4)
    crop_rect = compute_crop_rect(rect, caret_pos)
    left, top, right, bottom = crop_rect
    image = image[top - rect[1]:bottom - rect[1], left - rect[0]:right - rect[0]]
    scale = max_side / max(image.shape[:2])
    if scale < 1:
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    return np.ascontiguousarray(image[:, :, :3]), crop_rect


def extract_screen_terms(text: str, limit: int = 60) -> list[str]:
    terms = {}
    for line in text.splitlines():
        if _SENSITIVE_LINE.search(line):
            continue
        for match in _TERM.finditer(line):
            token = match[0].rstrip('.-_+')
            key = token.casefold()
            if key in _STOP_WORDS or len(token) < 2:
                continue
            if len(token) >= 3 or any(char.isupper() or char.isdigit() or char in '._+-' for char in token):
                terms.setdefault(key, token)
    return list(terms.values())[:max(0, limit)]


def caret_distance(box, window_rect, caret_pos, scale):
    left, top, right, bottom = window_rect
    x, y = caret_pos or (left - 1, top - 1)
    if not (left <= x < right and top <= y < bottom):
        x, y = (left + right) / 2, (top + bottom) / 2
    x, y = (x - left) * scale, (y - top) * scale
    xs, ys = zip(*box)
    center_y = (min(ys) + max(ys)) / 2
    distance_x = max(min(xs) - x, x - max(xs), 0)
    distance_y = abs(center_y - y) * (1.15 if center_y > y else 1)
    return distance_y + 1.6 * distance_x, min(ys), min(xs)


def select_near_caret_boxes(boxes, window_rect, caret_pos, scale, max_boxes=32):
    ranked = sorted(boxes, key=lambda box: caret_distance(box, window_rect, caret_pos, scale))
    return ranked[:max(0, min(max_boxes, 40))]


def configure_det_max_side(ocr, max_side=960):
    from rapidocr_onnxruntime.ch_ppocr_det.utils import DetPreProcess

    # RapidOCR 1.4.4 ignores the configured maximum and selects its own size buckets.
    detector = ocr.text_det
    detector.get_preprocess = lambda _max_wh: DetPreProcess(max_side, 'max', detector.mean, detector.std)


def run_near_caret_ocr(engine, image, window_rect, caret_pos, scale, max_boxes=32):
    if not hasattr(engine, 'get_crop_img_list') or not hasattr(engine, 'text_rec'):
        return ScreenOcrEngine._parse_result(engine(image))
    boxes, _ = engine(image, use_det=True, use_cls=False, use_rec=False)
    if boxes is None or not len(boxes):
        return []
    selected = select_near_caret_boxes(boxes, window_rect, caret_pos, scale, max_boxes)
    if not selected:
        return []
    crops = engine.get_crop_img_list(image, [np.asarray(box, dtype=np.float32) for box in selected])
    results, _ = engine.text_rec(crops)
    return [(box, text, score) for box, (text, score) in zip(selected, results)]


def _select_ranked_lines(items, window_rect, caret_pos, scale, max_chars=1200):
    ranked = []
    for box, text, score in items:
        text = ' '.join(text.split())
        if not text or float(score) < 0.65 or _SENSITIVE_LINE.search(text):
            continue
        ranked.append((*caret_distance(box, window_rect, caret_pos, scale), text))
    selected = []
    remaining = max_chars
    for _, row, column, text in sorted(ranked):
        if remaining <= 0:
            break
        selected.append((row, column, text[:remaining]))
        remaining -= len(text) + 1
    return selected


def select_relevant_lines(items, window_rect, caret_pos, scale, max_chars=1200) -> str:
    selected = _select_ranked_lines(items, window_rect, caret_pos, scale, max_chars)
    return '\n'.join(text for _, _, text in sorted(selected))


def select_screen_content(items, window_rect, caret_pos, scale, max_chars=1200, max_terms=60) -> tuple[str, list[str]]:
    selected = _select_ranked_lines(items, window_rect, caret_pos, scale, max_chars)
    text = '\n'.join(line for _, _, line in sorted(selected))
    terms = extract_screen_terms('\n'.join(line for _, _, line in selected), limit=max_terms)
    return text, terms


class NvmlMemory(ctypes.Structure):
    _fields_ = [('total', ctypes.c_ulonglong), ('free', ctypes.c_ulonglong), ('used', ctypes.c_ulonglong)]


class NvmlMemoryV2(ctypes.Structure):
    _fields_ = [('version', ctypes.c_uint), ('total', ctypes.c_ulonglong), ('reserved', ctypes.c_ulonglong),
                ('free', ctypes.c_ulonglong), ('used', ctypes.c_ulonglong)]


def query_cuda_vram_bytes() -> tuple[int, int] | None:
    try:
        nvml = ctypes.WinDLL('nvml.dll')
        if nvml.nvmlInit_v2() != 0:
            return None
        try:
            device = ctypes.c_void_p()
            if nvml.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(device)) != 0:
                return None
            # NVML v1 includes driver-reserved memory in the used count.
            read_v2 = getattr(nvml, 'nvmlDeviceGetMemoryInfo_v2', None)
            memory = NvmlMemoryV2(version=(2 << 24) | ctypes.sizeof(NvmlMemoryV2))
            if read_v2 is None or read_v2(device, ctypes.byref(memory)) != 0:
                memory = NvmlMemory()
                if nvml.nvmlDeviceGetMemoryInfo(device, ctypes.byref(memory)) != 0:
                    return None
            return (memory.used, memory.total) if memory.total else None
        finally:
            nvml.nvmlShutdown()
    except (OSError, AttributeError):
        return None


def query_cuda_vram_percent(exclude_bytes: int = 0) -> float | None:
    memory = query_cuda_vram_bytes()
    if memory is None:
        return None
    used, total = memory
    return max(0, used - max(0, exclude_bytes)) * 100.0 / total


class ProcessVramReader:
    def __init__(self):
        self._pid: int | None = None
        self._query = None
        self._handles = []

    def read_bytes(self, pid: int | None) -> int:
        if not isinstance(pid, int) or pid <= 0:
            self.close()
            return 0
        try:
            if pid != self._pid or self._query is None:
                self.close()
                # WDDM can register the process counter after the first CUDA allocation.
                paths = win32pdh.ExpandCounterPath(fr'\GPU Process Memory(pid_{pid}_*)\Dedicated Usage')
                if not paths:
                    return 0
                self._query = win32pdh.OpenQuery()
                self._handles = [win32pdh.AddEnglishCounter(self._query, path) for path in dict.fromkeys(paths)]
                self._pid = pid
            win32pdh.CollectQueryData(self._query)
            return sum(max(0, win32pdh.GetFormattedCounterValue(handle, win32pdh.PDH_FMT_LARGE)[1])
                       for handle in self._handles)
        except Exception:
            self.close()
            return 0

    def close(self):
        if self._query is not None:
            try:
                win32pdh.CloseQuery(self._query)
            except Exception:
                pass
        self._pid = None
        self._query = None
        self._handles = []


class GpuVramPolicy:
    def __init__(self, max_percent=70.0, recovery_sec=120.0):
        self.max_percent = max_percent
        self.recovery_sec = recovery_sec
        self.in_cpu_fallback = False
        self.below_since: float | None = None

    def evaluate(self, usage_percent: float | None, now: float) -> tuple[bool, str | None]:
        if usage_percent is None:
            self.below_since = None
            return False, None
        if usage_percent > self.max_percent:
            transition = None if self.in_cpu_fallback else 'to_cpu'
            self.in_cpu_fallback = True
            self.below_since = None
            return False, transition
        if not self.in_cpu_fallback:
            return True, None
        if usage_percent >= self.max_percent:
            self.below_since = None
            return False, None
        if self.below_since is None:
            self.below_since = now
            return False, None
        if now - self.below_since < self.recovery_sec:
            return False, None
        self.in_cpu_fallback = False
        self.below_since = None
        return True, 'to_gpu'


def write_frame(stream, data, image=None):
    payload = json.dumps(data, ensure_ascii=False).encode('utf-8')
    stream.write(struct.pack('>I', len(payload)))
    stream.write(payload)
    if image is not None:
        stream.write(memoryview(np.ascontiguousarray(image)).cast('B'))
    stream.flush()


def read_frame(stream):
    prefix = stream.read(4)
    if not prefix:
        return None
    size, = struct.unpack('>I', prefix)
    if not 0 < size <= 65536:
        raise ValueError('Invalid OCR frame length')
    data = stream.read(size)
    if len(data) != size:
        raise EOFError
    return json.loads(data)


class ScreenOcrEngine:
    def __init__(self, settings):
        self.settings = settings
        self.last_scan_reason = ''
        self._lock = RLock()
        self._engine = None
        self._worker = None
        self._worker_pid: int | None = None
        self._idle_timer = None
        self._closed = False
        self._vram_policy = GpuVramPolicy(settings.screen_ocr_cuda_max_vram_percent,
                                          settings.screen_ocr_cuda_recovery_sec)
        self._process_vram = ProcessVramReader()
        self._stop_monitor = Event()
        self._monitor_thread = None

    def _load(self):
        with self._lock:
            if self._engine is None:
                try:
                    from rapidocr_onnxruntime import RapidOCR
                except ImportError:
                    from rapidocr import RapidOCR
                    self._engine = RapidOCR(params={
                        'Global.use_cls': False, 'Det.limit_type': 'max', 'Det.limit_side_len': 736,
                        'EngineConfig.onnxruntime.intra_op_num_threads': 4,
                        'EngineConfig.onnxruntime.inter_op_num_threads': 1,
                    })
                else:
                    self._engine = RapidOCR(use_cls=False, intra_op_num_threads=4, inter_op_num_threads=1,
                                            det_limit_type='max', det_limit_side_len=960)
                    configure_det_max_side(self._engine)
            return self._engine

    @staticmethod
    def _parse_result(result):
        if isinstance(result, tuple):
            return result[0] or []
        if result is None or result.txts is None:
            return []
        return zip(result.boxes, result.txts, result.scores)

    def warmup(self):
        with self._lock:
            if self._closed or not self.settings.screen_ocr_enabled:
                return
            if self.settings.screen_ocr_device == 'cpu':
                try:
                    self._load()
                except Exception:
                    return
            else:
                allow_gpu = self._check_vram_policy()
                self._ensure_monitor()
                if allow_gpu and self._worker is None and self.settings.screen_ocr_idle_unload_sec <= 0:
                    self._scan_cuda(np.zeros((32, 32, 3), dtype=np.uint8), (0, 0, 32, 32), None, 1.0)

    def _ensure_monitor(self):
        with self._lock:
            if (self._closed or not self.settings.screen_ocr_enabled or self.settings.screen_ocr_device == 'cpu'
                    or self.settings.screen_ocr_vram_poll_sec <= 0
                    or (self._monitor_thread and self._monitor_thread.is_alive())):
                return
            self._monitor_thread = Thread(target=self._monitor_loop, name='ocr-vram', daemon=True)
            self._monitor_thread.start()

    def _monitor_loop(self):
        while not self._stop_monitor.wait(self.settings.screen_ocr_vram_poll_sec):
            with self._lock:
                if self._closed:
                    return
                try:
                    self._check_vram_policy()
                except Exception as error:
                    logging.warning('OCR VRAM monitor failed (%s)', type(error).__name__)

    def _check_vram_policy(self):
        running = self._worker is not None and self._worker.poll() is None
        worker_pid = (self._worker_pid or self._worker.pid) if running else None
        own_bytes = self._process_vram.read_bytes(worker_pid) if worker_pid is not None else 0
        usage = query_cuda_vram_percent(own_bytes)
        policy = self._vram_policy
        allow_gpu, transition = policy.evaluate(usage, monotonic())
        if not allow_gpu and self._worker is not None:
            self._stop_worker()
        if transition == 'to_cpu':
            logging.warning('OCR switched to CPU (VRAM %.2f%% > %g%%, OCR deduction %.1f MiB)',
                            usage, policy.max_percent, own_bytes / 1048576)
        elif transition == 'to_gpu':
            logging.warning('OCR re-enabled GPU after %gs below %g%% VRAM', policy.recovery_sec, policy.max_percent)
        return allow_gpu

    def _stop_worker(self):
        self._worker_pid = None
        self._process_vram.close()
        if self._idle_timer:
            self._idle_timer.cancel()
            self._idle_timer = None
        worker, self._worker = self._worker, None
        if worker is None:
            return
        try:
            worker.stdin.close()
        except OSError:
            pass
        try:
            worker.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            pass
        if worker.poll() is None:
            worker.terminate()
            try:
                worker.wait(timeout=1)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait(timeout=1)
        worker.stdout.close()

    def _unload_if_idle(self):
        with self._lock:
            if self._idle_timer is current_thread():
                self._stop_worker()

    def close(self):
        with self._lock:
            self._closed = True
            self._stop_monitor.set()
            self._stop_worker()
            monitor = self._monitor_thread
        if monitor is not None and monitor is not current_thread():
            monitor.join(timeout=1)

    def _should_use_cuda(self):
        with self._lock:
            if self._closed or self.settings.screen_ocr_device == 'cpu':
                return False
            self._ensure_monitor()
            return self._check_vram_policy()

    def _scan_cuda(self, image, rect, caret_pos, scale):
        with self._lock:
            if self._closed:
                return None
            try:
                if self._worker is None or self._worker.poll() is not None:
                    self._stop_worker()
                    self._worker = subprocess.Popen(
                        [sys.executable, '-m', 'voice_pc.screen_ocr_worker', '--mem-limit-mb',
                         str(self.settings.screen_ocr_cuda_mem_limit_mb)],
                        cwd=Path(__file__).resolve().parents[1], stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                worker = self._worker
                height, width, channels = image.shape
                header = {'h': height, 'w': width, 'c': channels, 'crop_rect': rect,
                          'caret_pos': caret_pos, 'scale': scale, 'max_boxes': self.settings.screen_ocr_max_boxes,
                          'max_chars': min(self.settings.screen_ocr_max_chars, 1200)}
                # A stalled initialization can block even the first write to the pipe.
                watchdog = Timer(12, worker.kill)
                watchdog.daemon = True
                watchdog.start()
                try:
                    write_frame(worker.stdin, header, image)
                    result = read_frame(worker.stdout)
                finally:
                    watchdog.cancel()
                if not result or not result.get('ok') or result.get('provider') != 'CUDAExecutionProvider':
                    raise RuntimeError('CUDA OCR unavailable')
                # On Windows the virtual environment launcher can have a different PID from Python.
                self._worker_pid = result['pid'] if isinstance(result.get('pid'), int) else worker.pid
                if self._idle_timer:
                    self._idle_timer.cancel()
                    self._idle_timer = None
                if self.settings.screen_ocr_idle_unload_sec > 0:
                    self._idle_timer = Timer(self.settings.screen_ocr_idle_unload_sec, self._unload_if_idle)
                    self._idle_timer.daemon = True
                    self._idle_timer.start()
                return result['text'], result['terms']
            except Exception as error:
                logging.warning('GPU OCR failed (%s), using CPU', type(error).__name__)
                self._stop_worker()
                return None

    def _scan_cpu(self, image, rect, caret_pos, scale):
        items = run_near_caret_ocr(self._load(), image, rect, caret_pos, scale, self.settings.screen_ocr_max_boxes)
        return select_screen_content(items, rect, caret_pos, scale, min(self.settings.screen_ocr_max_chars, 1200))

    def scan(self, hwnd, app_name, window_title, caret_pos) -> tuple[str, list[str]]:
        config = self.settings
        try:
            if self._closed or not config.screen_ocr_enabled:
                self.last_scan_reason = '关闭'
                return '', []
            blocked = config.screen_ocr_blocked_apps
            if (is_privacy_blocked(app_name, window_title, blocked) or
                    is_privacy_blocked(app_name, win32gui.GetWindowText(hwnd), blocked)):
                self.last_scan_reason = '隐私跳过'
                return '', []
            capture = capture_window(hwnd, config.screen_ocr_max_side, caret_pos)
            if capture is None:
                self.last_scan_reason = '截屏失败'
                return '', []
            image, rect = capture
            if image.max() == 0:
                self.last_scan_reason = '黑屏'
                return '', []
            scale = max(image.shape[:2]) / max(rect[2] - rect[0], rect[3] - rect[1])
            with self._lock:
                if self._closed:
                    self.last_scan_reason = '关闭'
                    return '', []
                result = self._scan_cuda(image, rect, caret_pos, scale) if self._should_use_cuda() else None
                if result is None:
                    result = self._scan_cpu(image, rect, caret_pos, scale)
                self.last_scan_reason = 'ok' if result[0] else '无字'
                return result
        except Exception as error:
            self.last_scan_reason = f'异常({type(error).__name__})'
            return '', []
