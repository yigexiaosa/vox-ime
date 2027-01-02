import hashlib
import json
import logging
from threading import Event, Lock, Thread
from time import monotonic

import httpx
import pywintypes
import win32clipboard as clipboard
import win32con

from .context_reader import read_window_metadata
from .injector import exclusion_formats, open_clipboard, write_clipboard


def clipboard_endpoint(webdav_url: str) -> str:
    return f"{webdav_url.rstrip('/')}/clipboard/SyncClipboard.json"


def test_webdav_connection(webdav_url: str, user: str, password: str, *, client=None) -> tuple[bool, str]:
    url = (webdav_url or '').strip()
    if not url:
        return False, '请先填写 WebDAV 地址'
    start = monotonic()
    http = client or httpx.Client(
        auth=(user, password) if user or password else None,
        trust_env=False,
        timeout=5.0,
    )
    try:
        response = http.request('PROPFIND', url.rstrip('/') + '/', headers={'Depth': '0'})
        if response.status_code in (200, 204, 207):
            return True, f'连接成功 · {(monotonic() - start) * 1000:.0f} 毫秒'
        if response.status_code in (401, 403):
            return False, f'认证失败 · HTTP {response.status_code}'
        return False, f'服务异常 · HTTP {response.status_code}'
    except httpx.TimeoutException:
        return False, '连接超时'
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        return False, '无法连接 WebDAV 服务'
    finally:
        if client is None:
            http.close()


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def encode_text_payload(text: str) -> bytes:
    return json.dumps({'Type': 'Text', 'Clipboard': text, 'File': ''}, ensure_ascii=False).encode('utf-8')


def parse_text_payload(raw: bytes) -> str | None:
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    kind = data.get('Type', data.get('type'))
    if not isinstance(kind, str) or kind.casefold() != 'text':
        return None
    if any(data.get(key) for key in ('File', 'file', 'dataName', 'DataName', 'hasData', 'HasData')):
        return None
    text = data.get('Clipboard', data.get('text', data.get('clipboard')))
    if isinstance(text, str) and text and '\x00' not in text:
        try:
            text.encode('utf-8')
        except UnicodeEncodeError:
            return None
        return text
    return None


def blocked_app_set(settings) -> set[str]:
    names = settings.clipboard_sync_blocked_apps.strip() or settings.screen_ocr_blocked_apps
    return {name.strip().casefold() for name in names.split(',') if name.strip()}


def current_sequence_number() -> int:
    return clipboard.GetClipboardSequenceNumber()


def is_clipboard_excluded() -> bool:
    exclude, history, cloud = exclusion_formats()
    if clipboard.IsClipboardFormatAvailable(exclude):
        return True
    for fmt in (history, cloud):
        if clipboard.IsClipboardFormatAvailable(fmt):
            flag = clipboard.GetClipboardData(fmt)
            if not isinstance(flag, bytes) or len(flag) < 4 or int.from_bytes(flag[:4], 'little') == 0:
                return True
    return False


def read_local_syncable_text(blocked_apps: set[str], max_chars: int) -> tuple[int, str | None]:
    seq = current_sequence_number()
    try:
        owner = clipboard.GetClipboardOwner()
        if owner and read_window_metadata(owner)[0].casefold() in blocked_apps:
            return seq, None
        with open_clipboard(retries=2, delay=0.015):
            if seq != current_sequence_number() or is_clipboard_excluded():
                return seq, None
            if any(clipboard.IsClipboardFormatAvailable(fmt) for fmt in (
                    win32con.CF_HDROP, win32con.CF_BITMAP, win32con.CF_DIB, win32con.CF_DIBV5)):
                return seq, None
            if not clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                return seq, None
            text = clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
            if isinstance(text, str) and 0 < len(text) <= max_chars:
                return seq, text
    except (pywintypes.error, TypeError, ValueError):
        pass
    return seq, None


def write_local_text(text: str) -> int:
    return write_clipboard([(win32con.CF_UNICODETEXT, text)], exclude_from_monitors=False)


class ClipboardSync:
    def __init__(self, settings, on_remote_text, *, client=None, debug=False,
                 last_etag: str | None = None, last_hash: str | None = None, on_state_change=None):
        self.configured = bool(settings.webdav_url and settings.webdav_user and settings.webdav_password)
        self.endpoint = clipboard_endpoint(settings.webdav_url)
        self.interval = max(0.5, settings.clipboard_sync_interval_sec)
        self.max_chars = settings.clipboard_sync_max_chars
        self.on_remote_text = on_remote_text
        self.debug = debug
        self._owns_client = client is None
        self._client = client or httpx.Client(auth=(settings.webdav_user, settings.webdav_password),
                                              trust_env=False, timeout=5.0)
        self._lock = Lock()
        self._wake = Event()
        self._thread = None
        self._stopped = False
        self.enabled = self.configured
        self._generation = 0
        self.on_state_change = on_state_change
        self._etag = last_etag or None
        self._last_hash = last_hash or None
        self._initial = not (self._etag or self._last_hash)
        self._offline = False
        self._last_synced_text = None
        self._pending_upload = None

    def start(self, enabled=True):
        self.set_enabled(enabled)
        if self.configured and not self._stopped and self._thread is None:
            self._thread = Thread(target=self._run, name='clipboard-sync', daemon=True)
            self._thread.start()

    def stop(self):
        with self._lock:
            self._stopped = True
            self.enabled = False
            self._pending_upload = self._last_synced_text = None
            self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=0.5)
        elif self._owns_client:
            self._client.close()

    def set_enabled(self, enabled: bool):
        with self._lock:
            self.enabled = enabled and self.configured and not self._stopped
            self._generation += 1
            self._initial = not (self._etag or self._last_hash)
            self._offline = False
            self._pending_upload = self._last_synced_text = None
            self._wake.set()

    def enqueue_upload(self, text: str):
        with self._lock:
            if self.enabled and 0 < len(text) <= self.max_chars:
                self._pending_upload = text
                self._wake.set()

    def _failed(self, generation, error):
        with self._lock:
            if self.enabled and generation == self._generation:
                if self.debug and not self._offline:
                    logging.info('[剪贴板] 同步失败，稍后重试 (%s)', type(error).__name__)
                self._offline = True
        return False

    def poll_once(self, *, initial=False) -> bool:
        with self._lock:
            if not self.enabled or self._pending_upload is not None:
                return False
            generation = self._generation
            headers = {'If-None-Match': self._etag} if self._etag else {}
        try:
            response = self._client.get(self.endpoint, headers=headers)
            if response.status_code not in (304, 404):
                response.raise_for_status()
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            return self._failed(generation, error)
        with self._lock:
            # A copy or toggle during GET takes precedence over the older response.
            if not self.enabled or generation != self._generation or self._pending_upload is not None:
                return False
            self._offline = self._initial = False
            if response.status_code == 304:
                return True
            if response.status_code == 404:
                self._etag = self._last_synced_text = None
                return True
            etag = response.headers.get('ETag')
            text = parse_text_payload(response.content)
            if text is None or len(text) > self.max_chars:
                self._etag = etag
                return True
            digest = text_hash(text)
            unchanged = text == self._last_synced_text or digest == self._last_hash
            if unchanged and etag == self._etag:
                return True
            self._etag, self._last_hash = etag, digest
            self._last_synced_text = text
        if self.on_state_change:
            self.on_state_change(etag or '', digest)
        if not initial and not unchanged:
            self.on_remote_text(text)
        return True

    def upload_text(self, text: str) -> bool:
        with self._lock:
            if not self.enabled or not text or len(text) > self.max_chars:
                return False
            generation = self._generation
        try:
            response = self._client.put(self.endpoint, content=encode_text_payload(text),
                                        headers={'Content-Type': 'application/json; charset=utf-8'})
            response.raise_for_status()
        except (httpx.HTTPError, httpx.InvalidURL, UnicodeError) as error:
            return self._failed(generation, error)
        with self._lock:
            if not self.enabled or generation != self._generation:
                return False
            self._offline = self._initial = False
            self._last_synced_text = text
            self._last_hash = digest = text_hash(text)
            self._etag = etag = response.headers.get('ETag')
            if self._pending_upload == text:
                self._pending_upload = None
        if self.on_state_change:
            self.on_state_change(etag or '', digest)
        return True

    def _run(self):
        try:
            while True:
                with self._lock:
                    if self._stopped:
                        return
                    self._wake.clear()
                    enabled, pending, initial = self.enabled, self._pending_upload, self._initial
                if enabled:
                    if pending is not None:
                        self.upload_text(pending)
                    else:
                        self.poll_once(initial=initial)
                with self._lock:
                    delay = max(self.interval, 5.0) if self._offline else self.interval
                self._wake.wait(delay if enabled else None)
        finally:
            if self._owns_client:
                self._client.close()
