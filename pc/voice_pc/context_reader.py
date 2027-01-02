import ctypes
import logging
import time
from ctypes import wintypes
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Thread

import uiautomation as uia
import win32api
import win32gui
import win32process


class GuiThreadInfo(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('flags', wintypes.DWORD)] + [
        (name, wintypes.HWND) for name in ('active', 'focus', 'capture', 'menu', 'move', 'caret')
    ] + [('rect', wintypes.RECT)]


@dataclass
class Context:
    hwnd: int
    focus: int
    position: tuple[int, int]
    app_name: str = ''
    window_title: str = ''
    before_cursor: str = ''
    selected_text: str = ''
    password: bool = False
    verified: bool = False
    element: tuple = ()
    control_type: str = ''
    has_text_pattern: bool = False
    bridge_target: object = None
    native_bridge: bool = False
    native_transitory: bool = False

    def payload(self):
        if self.password or not self.verified:
            return {}
        return {key: getattr(self, key) for key in ('app_name', 'window_title', 'before_cursor', 'selected_text')}

    def matches(self, other, check_before_cursor: bool = True) -> bool:
        return self.mismatch_reason(other, check_before_cursor=check_before_cursor) == 'ok'

    def mismatch_reason(self, other, check_before_cursor: bool = True) -> str:
        if self.password or other.password:
            return 'password'
        if not self.verified or not other.verified:
            return 'unverified'
        if self.hwnd != other.hwnd:
            return 'hwnd'
        same_element = bool(self.element) and self.element == other.element
        if self.focus != other.focus and not (same_element and (not self.focus or not other.focus)):
            return 'focus'
        if self.element != other.element:
            return 'element'
        if self.selected_text != other.selected_text:
            return 'selection'
        if check_before_cursor and self.before_cursor != other.before_cursor:
            return 'before_cursor'
        return 'ok'

    def is_cold(self) -> bool:
        containers = ('WindowControl', 'PaneControl', 'DocumentControl', 'GroupControl', '')
        return not self.verified or (not self.has_text_pattern and self.control_type in containers)


def foreground():
    hwnd = win32gui.GetForegroundWindow()
    info = GuiThreadInfo()
    info.size = ctypes.sizeof(info)
    position = win32gui.GetCursorPos()
    if hwnd and ctypes.windll.user32.GetGUIThreadInfo(0, ctypes.byref(info)) and info.caret:
        try:
            position = win32gui.ClientToScreen(info.caret, (info.rect.left, info.rect.bottom))
        except win32gui.error:
            pass
    return Context(hwnd, info.focus or 0, position)


def read_window_metadata(hwnd) -> tuple[str, str]:
    title = win32gui.GetWindowText(hwnd)[:180]
    try:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        process = win32api.OpenProcess(0x1000, False, pid)
        try:
            app = Path(win32process.GetModuleFileNameEx(process, 0)).name
        finally:
            process.Close()
    except Exception:
        app = win32gui.GetClassName(hwnd)
    return app, title


TRANSIENT_BRIDGE_ERRORS = frozenset({'edit_unavailable', 'no_focus', 'no_selection', 'timeout'})


def enrich_with_bridge(context: Context, expected_hwnd: int, bridge, *,
                       cancelled=None, retry_delays=(0.04, 0.08)) -> Context:
    if not bridge or not bridge.enabled or context.password or (expected_hwnd and context.hwnd != expected_hwnd):
        return context
    target = None
    reply = None
    last_error = ''
    for delay in (0.0, *retry_delays):
        if delay > 0:
            if cancelled is not None:
                if cancelled.wait(delay):
                    return context
            else:
                time.sleep(delay)
        target = bridge.discover_target(expected_hwnd or context.hwnd)
        if not target:
            last_error = 'no_target'
            continue
        ping = bridge.ping(target)
        if not ping.ok:
            last_error = ping.error or 'ping_failed'
            if last_error in TRANSIENT_BRIDGE_ERRORS:
                continue
            break
        if context.focus and context.focus != target.focus_hwnd:
            return replace(context, verified=False)
        reply = bridge.get_context(target)
        data = reply.data
        if reply.error == 'password' or data.get('password'):
            return replace(context, verified=False, password=True, selected_text='', before_cursor='',
                           native_bridge=False, native_transitory=False, bridge_target=None)
        if reply.ok:
            break
        last_error = reply.error or 'get_context_failed'
        if last_error not in TRANSIENT_BRIDGE_ERRORS:
            break
    if not target or not reply or not reply.ok:
        if target and last_error:
            logging.warning('Weasel bridge unavailable (%s, app=%s)', last_error, context.app_name or 'unknown')
        else:
            logging.info('Weasel bridge unavailable (%s)', last_error or 'no_target')
        return context
    data = reply.data
    selected, before = data.get('selected_text'), data.get('before_cursor')
    if not isinstance(selected, str) or not isinstance(before, str) or len(selected) > 10000 or len(before) > 300:
        return replace(context, verified=False)
    transitory = bool(data.get('transitory', False))
    if transitory:
        selected = selected or context.selected_text
        before = before or context.before_cursor
    app, title = context.app_name, context.window_title
    if not app or not title:
        window_app, window_title = read_window_metadata(context.hwnd)
        app, title = app or window_app, title or window_title
    position = data.get('position')
    if not (data.get('has_pos') and isinstance(position, (list, tuple)) and len(position) == 2
            and all(type(value) is int for value in position)):
        position = context.position
    return replace(context, focus=target.focus_hwnd, verified=True, app_name=app, window_title=title,
                   position=tuple(position), selected_text=selected, before_cursor=before,
                   bridge_target=target, native_bridge=True, native_transitory=transitory)


def read_session_context(expected_hwnd, bridge=None, cancelled=None, timeout=0.9, delays=(0.18, 0.25)) -> Context:
    context = read_stable_context(expected_hwnd, cancelled=cancelled, timeout=timeout, delays=delays)
    if cancelled is not None and cancelled.is_set():
        return context
    return enrich_with_bridge(context, expected_hwnd, bridge, cancelled=cancelled)


def inspect_control(context):
    try:
        with uia.UIAutomationInitializerInThread():
            control = uia.GetFocusedControl()
            if not control or not context.hwnd or win32gui.GetForegroundWindow() != context.hwnd:
                return
            context.password = bool(control.IsPassword)
            if context.password:
                return
            context.control_type = getattr(control, 'ControlTypeName', '') or ''
            context.element = tuple(control.GetRuntimeId() or ())
            context.app_name, context.window_title = read_window_metadata(context.hwnd)
            context.verified = True
            pattern = control.GetPattern(uia.PatternId.TextPattern)
            context.has_text_pattern = bool(pattern)
            ranges = pattern.GetSelection() if pattern else []
            if not ranges:
                return
            selection = ranges[0]
            context.selected_text = selection.GetText(10001)
            if len(context.selected_text) > 10000 or len(ranges) != 1:
                context.verified = False
                return
            start = uia.TextPatternRangeEndpoint.Start
            previous = selection.Clone()
            previous.MoveEndpointByRange(uia.TextPatternRangeEndpoint.End, selection, start, waitTime=0)
            previous.MoveEndpointByUnit(start, uia.TextUnit.Character, -300, waitTime=0)
            context.before_cursor = previous.GetText(300)
            rects = selection.GetBoundingRectangles()
            if rects:
                context.position = (rects[0].left, rects[0].bottom)
    except Exception:
        return


def read_context(timeout=0.9):
    fallback = foreground()
    context = Context(fallback.hwnd, fallback.focus, fallback.position)
    worker = Thread(target=inspect_control, args=(context,), daemon=True)
    worker.start()
    worker.join(timeout)
    return fallback if worker.is_alive() else context


def read_stable_context(expected_hwnd, cancelled=None, timeout=0.9, delays=(0.18, 0.25)) -> Context:
    context = read_context(timeout=timeout)
    if context.password or (expected_hwnd and context.hwnd != expected_hwnd) or not context.is_cold():
        return context

    # 切窗后 UIA 可能先返回外层容器，稍后才暴露真正的编辑控件。
    for delay in delays:
        if cancelled is None:
            time.sleep(delay)
        elif cancelled.wait(delay):
            return context
        if expected_hwnd and win32gui.GetForegroundWindow() != expected_hwnd:
            return context
        candidate = read_context(timeout=timeout)
        if candidate.password or (expected_hwnd and candidate.hwnd != expected_hwnd):
            return candidate
        previous_element = context.element if context.verified else ()
        if candidate.verified:
            context = candidate
            if not candidate.is_cold() or (candidate.element and candidate.element == previous_element):
                break
    return context
