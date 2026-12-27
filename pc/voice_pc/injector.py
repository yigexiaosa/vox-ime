import ctypes
import logging
import time
from ctypes import wintypes

from contextlib import contextmanager
from dataclasses import dataclass

import pywintypes
import win32clipboard as clipboard
import win32con
import win32gui

from .context_reader import read_context
from .weasel_bridge import BridgeTarget


class KeyboardInput(ctypes.Structure):
    _fields_ = [('vk', wintypes.WORD), ('scan', wintypes.WORD), ('flags', wintypes.DWORD),
                ('time', wintypes.DWORD), ('extra', ctypes.c_size_t)]


class InputData(ctypes.Union):
    _fields_ = [('keyboard', KeyboardInput), ('padding', ctypes.c_byte * (32 if ctypes.sizeof(ctypes.c_void_p) == 8 else 24))]


class Input(ctypes.Structure):
    _fields_ = [('kind', wintypes.DWORD), ('data', InputData)]


def send_chord(char):
    keys = (win32con.VK_CONTROL, ord(char))
    events = [Input(1, InputData(keyboard=KeyboardInput(key, 0, flags, 0, 0)))
              for flags, sequence in [(0, keys), (win32con.KEYEVENTF_KEYUP, reversed(keys))] for key in sequence]
    array = (Input * len(events))(*events)
    if ctypes.windll.user32.SendInput(len(events), array, ctypes.sizeof(Input)) != len(events):
        raise OSError('SendInput failed')


def exclusion_formats():
    return [clipboard.RegisterClipboardFormat(name) for name in (
        'ExcludeClipboardContentFromMonitorProcessing', 'CanIncludeInClipboardHistory',
        'CanUploadClipboardContentToCloud')]


@contextmanager
def open_clipboard(retries=6, delay=0.025):
    for attempt in range(retries + 1):
        try:
            clipboard.OpenClipboard()
            break
        except pywintypes.error:
            if attempt == retries:
                raise
            time.sleep(delay)
    try:
        yield
    finally:
        clipboard.CloseClipboard()


def snapshot_clipboard(max_bytes=16 * 1024 * 1024) -> list[tuple[int, str | bytes]]:
    items = []
    excluded = set(exclusion_formats())
    remaining = max_bytes
    with open_clipboard():
        fmt = 0
        while (fmt := clipboard.EnumClipboardFormats(fmt)):
            if fmt in excluded:
                continue
            # 位图句柄等对象随剪贴板清空而失效，只保留独立的文本或字节副本。
            if fmt not in (win32con.CF_UNICODETEXT, win32con.CF_DIB, win32con.CF_HDROP) and fmt < 0xC000:
                continue
            try:
                value = clipboard.GetClipboardData(fmt)
            except (pywintypes.error, TypeError):
                continue
            if fmt == win32con.CF_UNICODETEXT and isinstance(value, str):
                items.append((fmt, value))
            elif isinstance(value, bytes) and len(value) <= remaining:
                items.append((fmt, value))
                remaining -= len(value)
    return items


def write_clipboard(items, exclude_from_monitors=True) -> int:
    with open_clipboard():
        clipboard.EmptyClipboard()
        if exclude_from_monitors:
            for fmt, flag in zip(exclusion_formats(), (1, 0, 0)):
                clipboard.SetClipboardData(fmt, flag.to_bytes(4, 'little'))
        for fmt, value in items:
            if fmt == win32con.CF_UNICODETEXT:
                clipboard.SetClipboardText(value, fmt)
            else:
                clipboard.SetClipboardData(fmt, value)
    return clipboard.GetClipboardSequenceNumber()


def current_clipboard_text() -> str | None:
    with open_clipboard():
        if clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            return clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
    return None


def set_temporary(text) -> int:
    return write_clipboard([(win32con.CF_UNICODETEXT, text)], exclude_from_monitors=True)


def paste(text, hwnd):
    if not text or not hwnd or win32gui.GetForegroundWindow() != hwnd:
        return False
    original = snapshot_clipboard()
    sequence = set_temporary(text)
    try:
        if win32gui.GetForegroundWindow() != hwnd:
            return False
        send_chord('V')
        time.sleep(0.15)
        return True
    finally:
        # 保留等待粘贴期间用户主动复制的内容。
        if sequence == clipboard.GetClipboardSequenceNumber() or current_clipboard_text() == text:
            write_clipboard(original, exclude_from_monitors=True)


@dataclass(frozen=True)
class NativeUndo:
    target: BridgeTarget
    refined: str
    raw: str


class Injector:
    def __init__(self, bridge=None):
        self.bridge = bridge
        self.native_undo = None
        self.last_raw_text = self.last_refined_text = ''
        self.after = None

    def commit(self, context, raw, refined, *, native_preedit_used=False):
        self.last_raw_text, self.last_refined_text = raw, refined
        self.after = self.native_undo = None
        if context.native_bridge and context.bridge_target and self.bridge:
            target = context.bridge_target
            if not self.bridge.is_same_focus(target):
                if native_preedit_used:
                    self.bridge.cancel(target)
                logging.warning('Native commit skipped (focus changed)')
                return False
            fallback_errors = {'disabled', 'no_focus', 'no_selection', 'no_insert', 'edit_unavailable',
                               'keyboard_busy', 'unauthorized', 'no_bridge', 'insert_failed', 'write_failed'}
            reply = None
            if not native_preedit_used and context.native_transitory:
                current = read_context(timeout=1.2)
                if not context.matches(current, check_before_cursor=False):
                    logging.warning('Native commit skipped (UIA selection or focus changed)')
                    return False
            elif not native_preedit_used:
                current = self.bridge.get_context(target)
                if current.data.get('password'):
                    return False
                if not current.ok:
                    reply = current
                elif (current.data.get('selected_text') != context.selected_text or
                      (context.selected_text and current.data.get('before_cursor') != context.before_cursor)):
                    logging.warning('Native commit skipped (selection or context changed)')
                    return False
            if reply is None:
                reply = self.bridge.commit(target, refined)
            if reply.ok:
                if raw and raw != refined:
                    if context.native_transitory:
                        # CUAS clears the transient text store on commit, so only UIA can verify the document.
                        self.after = read_context()
                    else:
                        self.native_undo = NativeUndo(target, refined, raw)
                return True
            if reply.ambiguous or reply.data.get('password') or reply.error not in fallback_errors:
                if reply.error == 'context_changed' and native_preedit_used:
                    self.bridge.cancel(target)
                logging.warning('Native commit could not be confirmed, paste suppressed')
                return False
            if native_preedit_used:
                cancelled = self.bridge.cancel(target)
                if not cancelled.ok or cancelled.data.get('pending'):
                    return False
        current = read_context(timeout=1.2)
        if not current.verified and not current.password:
            time.sleep(0.08)
            current = read_context(timeout=1.2)
        if not context.matches(current, check_before_cursor=False):
            reason = context.mismatch_reason(current, check_before_cursor=False)
            logging.warning('Commit skipped (%s, app=%s)', reason, context.app_name)
            return False
        if not paste(refined, context.hwnd):
            logging.warning('Commit skipped (foreground changed during paste, app=%s)', context.app_name)
            return False
        if raw != refined:
            self.after = read_context()
        return True

    def replace_last_with_raw(self):
        native, self.native_undo = self.native_undo, None
        after, self.after = self.after, None
        if native:
            if not self.bridge or not self.bridge.is_same_focus(native.target):
                return False
            return self.bridge.replace_last(native.target, native.refined, native.raw).ok
        if not after or not self.last_raw_text or not after.matches(read_context(timeout=1.2), check_before_cursor=True):
            return False
        if not after.before_cursor.endswith(self.last_refined_text[-300:]):
            return False
        send_chord('Z')
        time.sleep(0.1)
        return paste(self.last_raw_text, after.hwnd)
