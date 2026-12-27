import atexit
import ctypes as ct
import json
import secrets
import winreg
from concurrent.futures import Future
from ctypes import wintypes as wt
from dataclasses import dataclass, field
from queue import Queue
from threading import Lock, Thread

from .context_reader import GuiThreadInfo

MAGIC = 0x43494D45
MAX_BYTES = 256 * 1024
BRIDGE_CLASS = 'CrossImeWeaselBridge'
WM_COPYDATA = 0x004A
SMTO_ABORTIFHUNG = 2
SMTO_NORMAL = 0
GA_ROOT, GA_ROOTOWNER = 2, 3
HWND_MESSAGE = ct.c_void_p(-3)
LRESULT, WPARAM, LPARAM = ct.c_ssize_t, ct.c_size_t, ct.c_ssize_t
WNDPROC = ct.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, WPARAM, LPARAM)


class COPYDATASTRUCT(ct.Structure):
    _fields_ = [('dwData', ct.c_size_t), ('cbData', wt.DWORD), ('lpData', ct.c_void_p)]


class WindowClass(ct.Structure):
    _fields_ = [('style', wt.UINT), ('proc', WNDPROC), ('class_extra', ct.c_int), ('window_extra', ct.c_int),
                ('instance', wt.HINSTANCE), ('icon', wt.HANDLE), ('cursor', wt.HANDLE), ('background', wt.HANDLE),
                ('menu', wt.LPCWSTR), ('name', wt.LPCWSTR)]


def _bind(function, result, *arguments):
    function.restype = result
    function.argtypes = arguments
    return function


user32 = ct.WinDLL('user32', use_last_error=True)
kernel32 = ct.WinDLL('kernel32', use_last_error=True)
_bind(kernel32.GetModuleHandleW, wt.HMODULE, wt.LPCWSTR)
_bind(user32.RegisterClassW, wt.WORD, ct.POINTER(WindowClass))
_bind(user32.UnregisterClassW, wt.BOOL, wt.LPCWSTR, wt.HINSTANCE)
_bind(user32.CreateWindowExW, wt.HWND, wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
      ct.c_int, ct.c_int, ct.c_int, ct.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, ct.c_void_p)
_bind(user32.DestroyWindow, wt.BOOL, wt.HWND)
_bind(user32.DefWindowProcW, LRESULT, wt.HWND, wt.UINT, WPARAM, LPARAM)
_bind(user32.FindWindowExW, wt.HWND, wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR)
_bind(user32.GetGUIThreadInfo, wt.BOOL, wt.DWORD, ct.POINTER(GuiThreadInfo))
_bind(user32.GetWindowThreadProcessId, wt.DWORD, wt.HWND, ct.POINTER(wt.DWORD))
_bind(user32.GetForegroundWindow, wt.HWND)
_bind(user32.GetAncestor, wt.HWND, wt.HWND, wt.UINT)
_bind(user32.IsWindow, wt.BOOL, wt.HWND)
_bind(user32.SendMessageTimeoutW, LRESULT, wt.HWND, wt.UINT, WPARAM, LPARAM,
      wt.UINT, wt.UINT, ct.POINTER(ct.c_size_t))


@dataclass(frozen=True)
class BridgeTarget:
    foreground_hwnd: int
    focus_hwnd: int
    bridge_hwnd: int
    pid: int
    tid: int


@dataclass(frozen=True)
class BridgeReply:
    ok: bool
    error: str = ''
    data: dict = field(default_factory=dict)
    ambiguous: bool = False


def encode_request(token: str, command: str, payload: bytes = b'') -> bytes:
    if not token or not command or '\n' in token or '\n' in command:
        raise ValueError('Invalid request header')
    request = f'{token}\n{command}\n'.encode('utf-8') + payload
    if b'\0' in request or len(request) > MAX_BYTES:
        raise ValueError('Invalid request payload')
    return request


def encode_replace_last(expected: str, replacement: str) -> bytes:
    if not expected or not replacement or '\0' in expected or '\0' in replacement:
        raise ValueError('Invalid replacement')
    previous = expected.encode('utf-8')
    return f'{len(previous)}\n'.encode('ascii') + previous + replacement.encode('utf-8')


def parse_reply(raw: bytes, *, read_only: bool = False) -> BridgeReply:
    if not raw:
        return BridgeReply(False, 'timeout', ambiguous=not read_only)
    try:
        data = json.loads(raw.decode('utf-8'))
        if not isinstance(data, dict):
            raise ValueError
        if data.get('password') is True:
            return BridgeReply(False, 'password', {'password': True})
        if not isinstance(data.get('ok'), bool) or not isinstance(data.get('error', ''), str):
            raise ValueError
    except (ValueError, RecursionError):
        return BridgeReply(False, 'invalid_reply', ambiguous=not read_only)
    error = data.get('error', '')
    return BridgeReply(data['ok'], error, data, error in ('caret_failed', 'end_failed'))


class _IpcTransport:
    def __init__(self):
        self._lock = Lock()
        self._requests = Queue()
        self._thread = None
        self._closed = False
        self._expected_sender = None
        self._reply_bytes = b''

    def _receive(self, window, message, sender, address):
        if message != WM_COPYDATA:
            return user32.DefWindowProcW(window, message, sender, address)
        if not address or sender != self._expected_sender or self._reply_bytes:
            return 0
        packet = COPYDATASTRUCT.from_address(address)
        if packet.dwData != MAGIC or not packet.lpData or not 0 < packet.cbData <= MAX_BYTES:
            return 0
        self._reply_bytes = ct.string_at(packet.lpData, packet.cbData)
        return 1

    def _send(self, receiver, destination, request, timeout_ms):
        buffer = ct.create_string_buffer(request)
        packet = COPYDATASTRUCT(MAGIC, len(request), ct.addressof(buffer))
        result = ct.c_size_t()
        self._expected_sender = destination
        self._reply_bytes = b''
        try:
            # SMTO_BLOCK would prevent delivery of the synchronous WM_COPYDATA reply.
            delivered = user32.SendMessageTimeoutW(destination, WM_COPYDATA, receiver, ct.addressof(packet),
                                                   SMTO_ABORTIFHUNG | SMTO_NORMAL, timeout_ms, ct.byref(result))
            return self._reply_bytes if delivered and result.value else b''
        finally:
            self._expected_sender = None
            self._reply_bytes = b''

    def _run(self):
        instance = kernel32.GetModuleHandleW(None)
        name = f'CrossImeVoiceReceiver_{secrets.token_hex(8)}'
        window_class = WindowClass(proc=WNDPROC(self._receive), instance=instance, name=name)
        registered = user32.RegisterClassW(ct.byref(window_class))
        receiver = None
        try:
            if registered:
                receiver = user32.CreateWindowExW(0, name, '', 0, 0, 0, 0, 0, HWND_MESSAGE, None, instance, None)
            while (request := self._requests.get()) is not None:
                future, destination, payload, timeout = request
                if not future.set_running_or_notify_cancel():
                    continue
                try:
                    result = self._send(receiver, destination, payload, timeout) if receiver else b''
                except OSError:
                    result = b''
                future.set_result(result)
        finally:
            if receiver:
                user32.DestroyWindow(receiver)
            if registered:
                user32.UnregisterClassW(name, instance)

    def send(self, bridge_hwnd, payload_bytes, timeout_ms):
        future = Future()
        with self._lock:
            if self._closed:
                return b''
            if not self._thread:
                self._thread = Thread(target=self._run, name='Weasel IPC', daemon=True)
                self._thread.start()
            self._requests.put((future, bridge_hwnd, payload_bytes, timeout_ms))
        try:
            return future.result(timeout=timeout_ms / 1000 + 0.25)
        except TimeoutError:
            future.cancel()
            return b''

    def close(self):
        with self._lock:
            self._closed = True
            if self._thread:
                self._requests.put(None)
                self._thread.join(timeout=1.5)


def _owner(hwnd):
    pid = wt.DWORD()
    tid = user32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
    return tid, pid.value


def _focus(foreground):
    info = GuiThreadInfo(size=ct.sizeof(GuiThreadInfo))
    if not user32.GetGUIThreadInfo(0, ct.byref(info)):
        return 0
    return info.focus or foreground


def _owns_bridge(target):
    return bool(user32.IsWindow(target.bridge_hwnd) and _owner(target.bridge_hwnd) == (target.tid, target.pid))


class WeaselBridgeClient:
    def __init__(self, enabled=True, timeout_ms=800, transport=None,
                 registry_path=r'Software\Rime\Weasel', value_name='VoiceBridgeToken'):
        self.enabled = enabled
        self.timeout_ms = timeout_ms
        self._transport = transport or _IpcTransport()
        self._registry_path = registry_path
        self._value_name = value_name
        self._token = ''

    def start(self, *, overwrite: bool = True):
        if not self.enabled or self._token:
            return
        token = secrets.token_hex(32)
        try:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, self._registry_path, 0,
                                    winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
                if not overwrite:
                    try:
                        winreg.QueryValueEx(key, self._value_name)
                    except FileNotFoundError:
                        pass
                    else:
                        return
                winreg.SetValueEx(key, self._value_name, 0, winreg.REG_SZ, token)
        except OSError:
            return
        self._token = token
        atexit.register(self.close)

    def close(self):
        self._transport.close()
        if not self._token:
            return
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self._registry_path, 0,
                                winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
                if winreg.QueryValueEx(key, self._value_name) == (self._token, winreg.REG_SZ):
                    winreg.DeleteValue(key, self._value_name)
        except OSError:
            pass
        self._token = ''
        atexit.unregister(self.close)

    def discover_target(self, expected_foreground_hwnd=0) -> BridgeTarget | None:
        if not self.enabled or not self._token:
            return None
        fg = user32.GetForegroundWindow()
        if not fg or (expected_foreground_hwnd and expected_foreground_hwnd != fg):
            return None
        focus = _focus(fg)
        if not focus or (focus != fg and user32.GetAncestor(focus, GA_ROOT) != fg and
                         user32.GetAncestor(focus, GA_ROOTOWNER) != fg):
            return None
        tid, pid = _owner(focus)
        if not tid or not pid:
            return None
        candidate = None
        while candidate := user32.FindWindowExW(HWND_MESSAGE, candidate, BRIDGE_CLASS, f'tid:{tid}'):
            if _owner(candidate) == (tid, pid):
                return BridgeTarget(fg, focus, candidate, pid, tid)
        return None

    def is_same_focus(self, target):
        return (self.enabled and bool(self._token) and user32.GetForegroundWindow() == target.foreground_hwnd
                and _focus(target.foreground_hwnd) == target.focus_hwnd
                and _owner(target.focus_hwnd) == (target.tid, target.pid) and _owns_bridge(target))

    def _request(self, target, command, payload=b'', timeout_ms=None):
        if not self.enabled or not self._token:
            return BridgeReply(False, 'no_bridge')
        if not (_owns_bridge(target) if command == 'CANCEL' else self.is_same_focus(target)):
            return BridgeReply(False, 'context_changed')
        try:
            request = encode_request(self._token, command, payload)
        except ValueError:
            return BridgeReply(False, 'invalid_text')
        raw = self._transport.send(target.bridge_hwnd, request, timeout_ms or self.timeout_ms)
        return parse_reply(raw, read_only=command in ('PING', 'GET_CONTEXT'))

    def ping(self, target):
        reply = self._request(target, 'PING')
        if reply.ok and (reply.data.get('protocol'), reply.data.get('pid'), reply.data.get('tid')) != (1, target.pid, target.tid):
            return BridgeReply(False, 'wrong_endpoint')
        return reply

    def get_context(self, target):
        return self._request(target, 'GET_CONTEXT')

    def update_preedit(self, target, text):
        return self._request(target, 'UPDATE_PREEDIT', text.replace('\0', '').encode('utf-8'), 300)

    def commit(self, target, text):
        return self._request(target, 'COMMIT', text.encode('utf-8'))

    def cancel(self, target):
        return self._request(target, 'CANCEL', timeout_ms=400)

    def replace_last(self, target, expected, replacement):
        try:
            payload = encode_replace_last(expected, replacement)
        except ValueError:
            return BridgeReply(False, 'invalid_text')
        return self._request(target, 'REPLACE_LAST', payload)
