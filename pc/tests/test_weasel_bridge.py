import ctypes as ct
import json
import logging
from concurrent.futures import Future
import subprocess
import sys
import winreg
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from queue import Queue
from threading import Event, Lock, Thread
from unittest.mock import Mock, call

import httpx
import numpy as np
import pytest
import win32clipboard
import win32con
import win32gui
from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'pc'))
from voice_pc import context_reader, injector, weasel_bridge as ipc
from voice_pc.context_reader import Context, enrich_with_bridge
from voice_pc.config import Settings
from voice_pc.direct_client import DirectClient
from voice_pc.hub_client import encode_audio
from voice_pc.hud import TrayController
from voice_pc.main import Controller
from voice_pc.weasel_bridge import BridgeReply, BridgeTarget, WeaselBridgeClient

TARGET = BridgeTarget(11, 22, 33, 44, 55)
EDITOR = Context(11, 22, (10, 20), 'editor.exe', '标题', verified=True, native_bridge=True, bridge_target=TARGET)
OK = BridgeReply(True)


def test_wire_format():
    payload = ipc.encode_replace_last('定稿🙂', '原稿\n')
    assert payload == '10\n定稿🙂原稿\n'.encode()
    assert ipc.encode_request('token', 'REPLACE_LAST', payload) == b'token\nREPLACE_LAST\n' + payload
    assert ipc.encode_request('token', 'PING') == b'token\nPING\n'
    for pair in [('', 'a'), ('b', ''), ('x\0', 'a'), ('b', '\0')]:
        with pytest.raises(ValueError):
            ipc.encode_replace_last(*pair)
    for invalid in (b'\0', b'x' * ipc.MAX_BYTES):
        with pytest.raises(ValueError):
            ipc.encode_request('token', 'COMMIT', invalid)


@pytest.mark.parametrize('raw', [b'', b'not json', b'null', b'{}', b'{"ok":1}', b'\xff'])
def test_unknown_write_outcome(raw):
    assert ipc.parse_reply(raw).ambiguous
    assert not ipc.parse_reply(raw, read_only=True).ambiguous


def test_response_status():
    assert ipc.parse_reply(b'{"ok":true}').ok
    for error in ('end_failed', 'caret_failed', 'composition_terminated'):
        reply = ipc.parse_reply(f'{{"ok":false,"error":"{error}"}}'.encode())
        assert not reply.ok and reply.error == error and reply.ambiguous == (error != 'composition_terminated')
    protected = ipc.parse_reply(b'{"ok":true,"password":true,"selected_text":"secret"}')
    assert not protected.ok and protected.error == 'password' and 'selected_text' not in protected.data


@pytest.fixture
def registry(monkeypatch):
    values = {}

    def query(key, name):
        if name not in key:
            raise FileNotFoundError
        return key[name], winreg.REG_SZ

    api = Mock(HKEY_CURRENT_USER=winreg.HKEY_CURRENT_USER, KEY_QUERY_VALUE=1, KEY_SET_VALUE=2, REG_SZ=winreg.REG_SZ)
    api.OpenKey.side_effect = api.CreateKeyEx.side_effect = lambda *a: nullcontext(values)
    api.QueryValueEx.side_effect = query
    api.SetValueEx.side_effect = lambda key, name, _, kind, value: key.update({name: value})
    api.DeleteValue.side_effect = lambda key, name: key.pop(name)
    monkeypatch.setattr(ipc, 'winreg', api)
    return values


def test_token_lifetime(registry):
    name = 'VoiceBridgeToken'
    registry[name] = 'previous'
    client = WeaselBridgeClient()
    client.start(overwrite=False)
    assert registry[name] == 'previous' and not client.discover_target()
    client.start()
    original = registry[name]
    assert len(original) == 64 and int(original, 16)
    client.start()
    assert registry[name] == original
    registry[name] = 'another-client'
    client.close()
    assert registry[name] == 'another-client'
    registry.clear()
    second = WeaselBridgeClient()
    second.start(overwrite=False)
    assert name in registry
    second.close()
    assert not registry


def test_disabled_client(registry):
    client = WeaselBridgeClient(enabled=False)
    client.start()
    assert not registry and client.discover_target() is None
    assert client.commit(TARGET, '定稿').error == 'no_bridge'
    original = replace(EDITOR, native_bridge=False, bridge_target=None)
    assert enrich_with_bridge(original, 11, client) is original
    client.close()


def test_discover_and_validate_endpoint(monkeypatch, registry):
    user = Mock()
    user.GetForegroundWindow.return_value = 11
    user.GetAncestor.return_value = 11
    user.FindWindowExW.side_effect = [31, 32, 33]
    owners = {22: (55, 44), 31: (55, 9), 32: (8, 44), 33: (55, 44)}
    monkeypatch.setattr(ipc, 'user32', user)
    monkeypatch.setattr(ipc, '_focus', lambda fg: 22)
    monkeypatch.setattr(ipc, '_owner', owners.get)
    transport = Mock()
    client = WeaselBridgeClient(transport=transport)
    client.start()
    try:
        assert client.discover_target(99) is None
        assert client.discover_target(11) == TARGET
        assert user.FindWindowExW.call_count == 3
        transport.send.return_value = b'{"ok":true,"tid":55,"pid":44,"protocol":2}'
        assert client.ping(TARGET).error == 'wrong_endpoint'
        user.GetForegroundWindow.return_value = 77
        assert client.commit(TARGET, '不应上屏').error == 'context_changed'
        transport.send.return_value = b'{"ok":true}'
        assert client.cancel(TARGET).ok
        owners[33] = (4, 5)
        assert not client.cancel(TARGET).ok
        assert transport.send.call_count == 2
    finally:
        client.close()


@pytest.fixture
def bridge():
    native = Mock(enabled=True)
    native.discover_target.return_value = TARGET
    native.is_same_focus.return_value = True
    native.get_context.return_value = BridgeReply(True, data={'selected_text': '', 'before_cursor': ''})
    native.commit.return_value = native.update_preedit.return_value = native.ping.return_value = OK
    native.replace_last.return_value = native.cancel.return_value = OK
    return native


def test_context_sources(bridge, monkeypatch):
    original = Context(11, 22, (1, 2))
    monkeypatch.setattr(context_reader, 'read_window_metadata', lambda hwnd: ('editor.exe', '标题'))
    bridge.get_context.return_value = BridgeReply(True, data={'selected_text': '稿件', 'before_cursor': '前文',
                                                             'has_pos': True, 'position': [17, 23]})
    context = enrich_with_bridge(original, 11, bridge)
    assert context.native_bridge and context.verified and context.position == (17, 23)
    assert context.payload() == dict(app_name='editor.exe', window_title='标题', selected_text='稿件', before_cursor='前文')
    bridge.get_context.return_value = BridgeReply(False, 'password', {'password': True})
    protected = enrich_with_bridge(context, 11, bridge)
    assert protected.password and not protected.verified and not protected.payload() and not protected.selected_text
    bridge.get_context.return_value = BridgeReply(False, 'disabled')
    assert enrich_with_bridge(original, 11, bridge) is original
    bridge.discover_target.return_value = None
    assert enrich_with_bridge(original, 11, bridge) is original


@pytest.mark.parametrize('transitory', [True, False])
def test_document_context_for_transitory_store(bridge, transitory):
    original = replace(EDITOR, native_bridge=False, bridge_target=None, selected_text='正文选区', before_cursor='前文')
    bridge.get_context.return_value = BridgeReply(True, data=dict(transitory=transitory, selected_text='', before_cursor=''))
    result = enrich_with_bridge(original, 11, bridge)
    assert result.native_bridge and result.native_transitory is transitory
    assert result.selected_text == ('正文选区' if transitory else '')
    assert result.before_cursor == ('前文' if transitory else '')
    assert set(result.payload()) == {'selected_text', 'before_cursor', 'app_name', 'window_title'}


@pytest.mark.parametrize('reason', ['disabled', 'no_focus'])
def test_bridge_unavailable_log(bridge, caplog, reason):
    original = replace(EDITOR, native_bridge=False, bridge_target=None, selected_text='不应出现在日志的内容')
    bridge.get_context.return_value = BridgeReply(False, reason)
    with caplog.at_level('INFO'):
        assert enrich_with_bridge(original, 11, bridge) is original
    assert reason in caplog.text and original.selected_text not in caplog.text


@pytest.mark.parametrize('changed', [True, False])
def test_transitory_rewrite_checks_uia_and_saves_undo(bridge, legacy, changed):
    context = replace(EDITOR, native_transitory=True, selected_text='选区', before_cursor='前文')
    current = replace(context, native_transitory=False, native_bridge=False, bridge_target=None,
                      selected_text='另一个选区' if changed else '选区')
    after = replace(current, selected_text='', before_cursor='前文改写结果')
    legacy.read_context.side_effect = [current, after]
    writer = injector.Injector(bridge)
    assert writer.commit(context, '语音原稿', '改写结果') is (not changed)
    bridge.get_context.assert_not_called()
    legacy.paste.assert_not_called()
    assert writer.native_undo is None
    if changed:
        bridge.commit.assert_not_called()
        assert writer.after is None
    else:
        bridge.commit.assert_called_once_with(TARGET, '改写结果')
        assert writer.after is after


@pytest.fixture
def legacy(monkeypatch):
    old = Mock()
    old.paste.return_value = True
    old.read_context.return_value = replace(EDITOR, native_bridge=False, bridge_target=None)
    for name in ('paste', 'read_context', 'send_chord'):
        monkeypatch.setattr(injector, name, getattr(old, name))
    return old


@pytest.mark.parametrize('result', ['ok', 'mismatch', 'lost_focus'])
def test_native_undo(bridge, legacy, result):
    client = injector.Injector(bridge)
    assert client.commit(EDITOR, '原稿', '定稿', native_preedit_used=True)
    assert client.native_undo.refined == '定稿'
    bridge.is_same_focus.return_value = result != 'lost_focus'
    bridge.replace_last.return_value = OK if result == 'ok' else BridgeReply(False, 'mismatch')
    assert client.replace_last_with_raw() == (result == 'ok')
    if result != 'lost_focus':
        bridge.replace_last.assert_called_once_with(TARGET, '定稿', '原稿')
    else:
        bridge.replace_last.assert_not_called()
    assert not client.replace_last_with_raw()
    assert not legacy.mock_calls


@pytest.mark.parametrize('error', ['password', 'context_changed', 'composition_terminated', 'timeout',
                                   'caret_failed', 'end_failed', 'unknown'])
def test_no_paste_after_uncertain_or_blocked_commit(bridge, legacy, error):
    bridge.commit.return_value = BridgeReply(False, error, ambiguous=error in ('timeout', 'caret_failed', 'end_failed'))
    client = injector.Injector(bridge)
    assert not client.commit(EDITOR, '原稿', '定稿', native_preedit_used=True)
    assert client.last_refined_text == '定稿' and not legacy.mock_calls
    assert bridge.cancel.called == (error == 'context_changed')


@pytest.mark.parametrize('selected,before', [('新选区', '前文'), ('选区', '改动')])
def test_rewrite_requires_original_selection(bridge, legacy, selected, before):
    context = replace(EDITOR, selected_text='选区', before_cursor='前文')
    bridge.get_context.return_value = BridgeReply(True, data=dict(selected_text=selected, before_cursor=before))
    assert not injector.Injector(bridge).commit(context, '指令', '改写')
    bridge.commit.assert_not_called()
    assert not legacy.mock_calls


@pytest.mark.parametrize('preview,cancel,allowed', [(False, OK, True), (True, OK, True),
                                                  (True, BridgeReply(True, data={'pending': True}), False),
                                                  (True, BridgeReply(False, 'timeout'), False)])
def test_fallback_gate(bridge, legacy, preview, cancel, allowed):
    bridge.commit.return_value = BridgeReply(False, 'no_insert')
    bridge.cancel.return_value = cancel
    assert injector.Injector(bridge).commit(EDITOR, '稿', '稿', native_preedit_used=preview) == allowed
    assert bridge.cancel.called == preview and legacy.paste.called == allowed


def test_unavailable_before_commit(bridge, legacy):
    bridge.get_context.return_value = BridgeReply(False, 'edit_unavailable')
    assert injector.Injector(bridge).commit(EDITOR, '原稿', '原稿')
    bridge.commit.assert_not_called()
    legacy.paste.assert_called_once_with('原稿', 11)


def test_legacy_undo(legacy):
    context = replace(legacy.read_context.return_value, before_cursor='之前定稿')
    legacy.read_context.return_value = context
    client = injector.Injector()
    assert client.commit(context, '原稿', '定稿') and client.replace_last_with_raw()
    legacy.send_chord.assert_called_once_with('Z')
    legacy.paste.assert_called_with('原稿', 11)


@pytest.fixture
def controller(bridge, tmp_path):
    app = QApplication.instance() or QApplication([])
    control = Controller.__new__(Controller)
    QObject.__init__(control)
    control.number, control.state = 3, 'recording'
    control.debug = False
    control.hotwords_path = tmp_path / 'hotwords.txt'
    control._last_synced_terms = None
    control._hotwords_lock = Lock()
    control.bridge, control.cancelled, control.queue = bridge, Event(), Queue()
    for name in ('hud', 'keys', 'audio', 'injector', 'server', 'ocr', 'tray', 'pool', 'refresh'):
        setattr(control, name, Mock())
    control.audio.noise_floor_db.return_value = None
    control.root = tmp_path
    control.settings = Settings(root=tmp_path)
    control.pending_settings = control.dialog = None
    control._watch_settings()
    control.hide_native_hud = False
    control.clipboard_sync_enabled = control.settings.clipboard_sync_enabled
    control.hud.isVisible.return_value = False
    control.inline_timer = QTimer(control)
    control.inline_timer.timeout.connect(control._tick_inline)
    control._reset_native()
    yield control
    control.inline_timer.stop()
    control.config_timer.stop()
    if watched := control.config_watcher.files() + control.config_watcher.directories():
        control.config_watcher.removePaths(watched)
    assert app is not None


def test_controller_inline_commit(controller, bridge):
    controller.update(3, 'context', EDITOR)
    controller.hud.set_inline_mode.assert_called_once_with(True)
    controller.update(3, 'preview', '预览')
    bridge.update_preedit.assert_called_once_with(TARGET, '预览')
    controller.hud.preview.assert_not_called()
    controller.update(3, 'done', (EDITOR, '原稿', {'text': '定稿'}))
    controller.injector.commit.assert_called_once_with(EDITOR, '原稿', '定稿', native_preedit_used=True)
    bridge.cancel.assert_not_called()
    controller.update(3, 'preview', '迟到的结果')
    assert bridge.update_preedit.call_count == 1


def test_controller_preserves_selection(controller, bridge):
    context = replace(EDITOR, selected_text='原选区')
    controller.update(3, 'context', context)
    controller.update(3, 'preview', '改写指令')
    controller.update(3, 'done', (context, '指令', {'text': '指令', 'llm_status': 'offline'}))
    bridge.update_preedit.assert_not_called()
    controller.injector.commit.assert_not_called()
    assert controller.injector.native_undo is None and controller.state == 'idle'


@pytest.mark.parametrize('event', ['cancel', 'error', 'close'])
@pytest.mark.parametrize('preview', [OK, BridgeReply(True, data={'pending': True}), BridgeReply(False, 'timeout', ambiguous=True)])
def test_controller_cleanup(controller, bridge, event, preview):
    bridge.update_preedit.return_value = preview
    controller.update(3, 'context', EDITOR)
    controller.update(3, 'preview', '预览')
    if event == 'cancel':
        controller.handle('cancel')
    elif event == 'error':
        controller.update(3, 'error', '识别失败')
    else:
        controller.close()
        bridge.close.assert_called_once()
    bridge.cancel.assert_called_once_with(TARGET)
    assert not controller.native_preedit_used


def test_controller_external_termination(controller, bridge):
    controller.update(3, 'context', EDITOR)
    controller.update(3, 'preview', '预览')
    bridge.update_preedit.return_value = BridgeReply(False, 'composition_terminated')
    controller.update(3, 'preview', '更新')
    controller.update(3, 'done', (EDITOR, '稿', {'text': '定稿'}))
    assert controller.state == 'idle' and controller.cancelled.is_set()
    controller.injector.commit.assert_not_called()
    bridge.cancel.assert_not_called()


def test_controller_hud_fallback(controller, bridge):
    controller.update(3, 'context', EDITOR)
    bridge.update_preedit.return_value = BridgeReply(False, 'no_insert')
    controller.update(3, 'preview', '预览')
    assert not controller.native_inline
    controller.hud.preview.assert_called_once_with('预览')


def test_hidden_native_dictation(controller, bridge, monkeypatch):
    monkeypatch.setattr('voice_pc.main.foreground', lambda: EDITOR)
    controller.state = 'idle'
    controller.set_hide_native_hud(True)
    controller.handle('start')
    controller.hud.show_at.assert_not_called()
    session = controller.number
    controller.update(session, 'context', EDITOR)
    assert controller.inline_timer.isActive() and controller.inline_timer.interval() == 450
    controller.inline_timer.timeout.emit()
    controller.update(session, 'preview', '你好')
    assert controller.inline_timer.isActive() and controller.inline_timer.interval() == 450
    controller.inline_timer.timeout.emit()
    controller.handle('stop')
    assert controller.inline_timer.isActive() and controller.inline_timer.interval() == 120
    controller.inline_timer.timeout.emit()
    controller.update(session, 'preview', '你好世界')
    controller.update(session, 'done', (EDITOR, '你好世界', {'text': '你好，世界！'}))
    controller.inline_timer.timeout.emit()
    controller.update(session, 'preview', '旧预览')
    assert not controller.inline_timer.isActive()
    assert bridge.update_preedit.call_args_list == [
        call(TARGET, text) for text in ('·', '•', '你好•', '你好·', '你好⣷', '你好⣯', '你好世界⣯')]
    controller.injector.commit.assert_called_once_with(EDITOR, '你好世界', '你好，世界！', native_preedit_used=True)
    bridge.cancel.assert_not_called()
    controller.hud.show_at.assert_not_called()
    controller.hud.preview.assert_not_called()
    assert controller.tray.set_activity.call_args_list == [call('recording'), call('refining'), call('idle')]


@pytest.mark.parametrize('hidden', [False, True])
def test_stop_before_native_context(controller, bridge, hidden):
    controller.hide_native_hud = hidden
    controller.handle('stop')
    bridge.update_preedit.assert_not_called()
    controller.update(3, 'context', EDITOR)
    bridge.update_preedit.assert_called_once_with(TARGET, '⣷')
    controller.update(3, 'preview', '补全')
    bridge.update_preedit.assert_called_with(TARGET, '补全⣷')
    assert controller.hud.refining and controller.inline_timer.isActive()
    assert controller.hud.show_at.called is not hidden


@pytest.mark.parametrize('status', ['ok', 'offline'])
def test_hidden_rewrite_preserves_selection(controller, bridge, status):
    context = replace(EDITOR, selected_text='原选区')
    controller.hide_native_hud = True
    controller.update(3, 'context', context)
    controller.update(3, 'preview', '润色')
    controller.handle('stop')
    controller.update(3, 'preview', '润色一下')
    controller.inline_timer.timeout.emit()
    assert not controller.inline_timer.isActive()
    controller.update(3, 'done', (context, '润色一下', {'text': '改写结果', 'llm_status': status}))
    bridge.update_preedit.assert_not_called()
    bridge.cancel.assert_not_called()
    controller.hud.show_at.assert_not_called()
    controller.hud.preview.assert_not_called()
    if status == 'ok':
        controller.injector.commit.assert_called_once_with(context, '润色一下', '改写结果', native_preedit_used=False)
        controller.hud.message.assert_not_called()
    else:
        controller.injector.commit.assert_not_called()
        controller.hud.message.assert_called_once()
        assert controller.injector.last_raw_text == '润色一下'


def test_hidden_legacy_uses_hud(controller, bridge):
    controller.hide_native_hud = True
    controller.handle('stop')
    controller.update(3, 'context', replace(EDITOR, native_bridge=False, bridge_target=None))
    controller.update(3, 'preview', '普通预览')
    controller.hud.show_at.assert_called_once_with(EDITOR.position)
    controller.hud.preview.assert_called_once_with('普通预览')
    assert controller.hud.refining and not controller.inline_timer.isActive()
    bridge.update_preedit.assert_not_called()


def test_spinner_failure_restores_plain_previews(controller, bridge):
    controller.hide_native_hud = True
    controller.update(3, 'context', EDITOR)
    controller.update(3, 'preview', '初稿')
    controller.handle('stop')
    bridge.update_preedit.return_value = BridgeReply(False, 'edit_unavailable')
    for _ in range(3):
        controller.inline_timer.timeout.emit()
    bridge.cancel.assert_called_once_with(TARGET)
    assert not controller.inline_timer.isActive() and not controller.native_preedit_used
    controller.tray.set_health.assert_not_called()
    controller.tray.flash.assert_not_called()
    controller.hud.show_at.assert_called_once_with(EDITOR.position)
    assert controller.hud.refining
    controller.update(3, 'preview', '最新稿')
    assert controller.hud.preview.call_args_list == [call('初稿'), call('最新稿')]
    assert bridge.update_preedit.call_args[0][0] == TARGET


@pytest.mark.parametrize('error', ['context_changed', 'no_focus', 'password', 'composition_terminated', 'no_insert'])
def test_interrupted_spinner_suppresses_commit(controller, bridge, error):
    controller.update(3, 'context', EDITOR)
    controller.handle('stop')
    bridge.update_preedit.return_value = BridgeReply(False, error)
    bridge.cancel.return_value = BridgeReply(True, data={'pending': True})
    controller.inline_timer.timeout.emit()
    controller.update(3, 'done', (EDITOR, '原稿', {'text': '定稿'}))
    assert controller.state == 'idle' and not controller.inline_timer.isActive()
    controller.injector.commit.assert_not_called()
    controller.hud.message.assert_called_once()
    if error == 'composition_terminated':
        bridge.cancel.assert_not_called()
    else:
        bridge.cancel.assert_called_once_with(TARGET)


@pytest.mark.parametrize('stop', [False, True])
@pytest.mark.parametrize('event', ['cancel', 'error', 'close'])
def test_cancel_active_indicator(controller, bridge, stop, event):
    controller.hide_native_hud = True
    controller.update(3, 'context', EDITOR)
    if stop:
        controller.handle('stop')
    assert controller.inline_timer.isActive()
    if event == 'close':
        controller.close()
    elif event == 'error':
        controller.update(3, 'error', '识别失败')
        controller.hud.message.assert_called_once_with('识别失败')
    else:
        controller.handle('cancel')
    bridge.cancel.assert_called_once_with(TARGET)
    controller.inline_timer.timeout.emit()
    controller.update(3, 'context', EDITOR)
    controller.update(3, 'done', (EDITOR, '原稿', {'text': '定稿'}))
    assert not controller.inline_timer.isActive() and bridge.update_preedit.call_count == 1 + int(stop)
    controller.injector.commit.assert_not_called()


def test_toggle_while_listening(controller, bridge):
    controller.update(3, 'context', EDITOR)
    bridge.update_preedit.assert_not_called()
    controller.set_hide_native_hud(True)
    bridge.update_preedit.assert_called_once_with(TARGET, '·')
    controller.set_hide_native_hud(False)
    controller.inline_timer.timeout.emit()
    assert not controller.inline_timer.isActive() and not controller.native_preedit_used
    bridge.cancel.assert_called_once_with(TARGET)
    assert bridge.update_preedit.call_count == 1
    controller.update(3, 'preview', '正文')
    controller.set_hide_native_hud(True)
    bridge.update_preedit.assert_called_with(TARGET, '正文·')
    assert controller.inline_timer.isActive()
    controller.set_hide_native_hud(False)
    assert not controller.inline_timer.isActive()
    bridge.update_preedit.assert_called_with(TARGET, '正文')
    bridge.cancel.assert_called_once_with(TARGET)
    controller.set_hide_native_hud(True)
    controller.handle('stop')
    controller.set_hide_native_hud(False)
    controller.inline_timer.timeout.emit()
    bridge.update_preedit.assert_called_with(TARGET, '正文⣯')
    assert controller.hud.refining


def test_hud_preferences_and_tray(controller, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QSystemTrayIcon
    assert Settings(root=tmp_path).hide_native_hud is False
    controller.set_hide_native_hud(True)
    assert Settings(root=tmp_path).hide_native_hud is True
    controller.set_hide_native_hud(False)
    assert controller.hide_native_hud is False and Settings(root=tmp_path).hide_native_hud is False
    monkeypatch.setattr('voice_pc.hud.input_devices', lambda: [])
    opened = Mock()
    tray = TrayController(Mock(), Mock(), Mock(), Mock(), open_settings=opened)
    try:
        tray.activated.emit(QSystemTrayIcon.Trigger)
        opened.assert_called_once()
        tray.open_settings_action.trigger()
        assert opened.call_count == 2
    finally:
        tray.hide()


@pytest.fixture
def tray(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr('voice_pc.hud.input_devices', lambda: [])
    icon = TrayController(Mock(), Mock(), Mock(), app.quit)
    yield icon
    icon.hide()


def tray_frame(tray, steps=0):
    from PySide6.QtCore import QSize
    for _ in range(steps):
        tray._anim_timer.timeout.emit()
    return tray.icon().pixmap(QSize(64, 64), 1.0).toImage()


def test_tray_waveform_and_spinner(tray):
    idle = tray_frame(tray)
    assert not tray._anim_timer.isActive()
    assert idle.pixelColor(32, 8).name() == '#163932'
    assert idle.pixelColor(32, 16).name() == '#71ebbf'
    assert idle.pixelColor(18, 32).name() == '#163932'

    tray.set_activity('recording')
    transition = tray_frame(tray)
    quiet = tray_frame(tray, 2)
    assert transition != idle and transition != quiet
    assert quiet.pixelColor(32, 8).name() == '#163932'
    assert quiet.pixelColor(32, 16).name() == '#163932'
    assert quiet.pixelColor(18, 32).name() == '#71ebbf'
    quiet_key = tray.icon().cacheKey()
    tray.set_level(0.005)
    tray_frame(tray, 1)
    assert tray.icon().cacheKey() == quiet_key

    tray.set_level(0.12)
    speaking = tray_frame(tray, 4)
    assert speaking.pixelColor(32, 18).name() == '#71ebbf'
    assert speaking.pixelColor(18, 32).name() == '#163932'
    assert speaking != tray_frame(tray, 1)
    tray.set_level(0.0)
    assert tray_frame(tray, 10) == quiet

    tray.set_activity('refining')
    transition = tray_frame(tray)
    ring = tray_frame(tray, 3)
    assert transition != quiet and transition != ring
    assert ring.pixelColor(32, 32).name() == '#163932'
    assert ring.pixelColor(32, 8).name() == '#163932'
    assert ring.pixelColor(32, 17).name() != '#163932'
    assert ring != tray_frame(tray, 1)
    tray.set_activity('idle')
    assert tray_frame(tray, 2) == idle
    assert not tray._anim_timer.isActive()


def test_tray_health_priority_and_cleanup(tray):
    tray.set_health('hub', 'degraded')
    assert tray_frame(tray).pixelColor(32, 8).name() == '#473412'
    for state in ('recording', 'refining'):
        tray.set_activity(state)
        assert tray_frame(tray, 4).pixelColor(32, 8).name() == '#473412'
    tray.flash('error')
    assert tray_frame(tray).pixelColor(32, 8).name() == '#4d1c24'
    tray._flash_timer.timeout.emit()
    assert tray.current_tone() == 'degraded'
    tray.flash('error')
    tray.set_activity('recording')
    assert not tray._flash_timer.isActive() and tray.current_tone() == 'degraded'
    tray.set_health('mic', 'error')
    tray.set_health('hub', None)
    assert tray.current_tone() == 'error'
    tray.set_health('mic', None)
    assert tray.current_tone() == 'normal'
    tray.flash('degraded', 3000)
    assert tray._anim_timer.isActive() and tray._flash_timer.isActive()
    tray.hide()
    assert not tray._anim_timer.isActive() and not tray._flash_timer.isActive()


def test_tray_ignores_ambient_level(tray):
    tray.set_noise_floor(0.009)
    tray.set_activity('recording')
    quiet = tray_frame(tray, 3)
    tray.set_level(0.012)
    assert tray_frame(tray, 5) == quiet
    tray.set_level(0.12)
    assert tray_frame(tray, 4) != quiet


def test_start_passes_noise_floor_to_tray_and_recognition(controller, monkeypatch):
    monkeypatch.setattr('voice_pc.main.foreground', lambda: EDITOR)
    controller.state = 'idle'
    controller.audio.noise_floor_db.return_value = -40.0
    controller.handle('start')
    controller.tray.set_noise_floor.assert_called_once_with(0.01)
    controller.pool.submit.assert_called_once_with(controller.recognize, controller.number, controller.queue,
                                                   controller.cancelled, EDITOR, -40.0)


@pytest.mark.parametrize('ambient', [0.0, 0.009])
def test_silent_recording_skips_local_and_cloud_asr(controller, monkeypatch, ambient):
    monkeypatch.setattr('voice_pc.main.read_session_context', Mock(return_value=EDITOR))
    controller.offline = Mock()
    controller.hub = Mock()
    controller.settings.screen_ocr_enabled = False
    events = []
    controller.event.connect(lambda number, kind, payload: events.append((kind, payload)))
    for _ in range(18):
        controller.queue.put(np.full(1280, ambient, dtype=np.float32))
    controller.queue.put(None)
    controller.recognize(3, controller.queue, controller.cancelled, EDITOR, -41.0)
    assert events == [('context', EDITOR), ('error', '未检测到说话')]
    controller.offline.transcribe.assert_not_called()
    controller.hub.finalize.assert_not_called()


@pytest.fixture
def released_dictation(controller, monkeypatch):
    monkeypatch.setattr('voice_pc.main.read_session_context', Mock(return_value=EDITOR))
    controller.offline = Mock()
    controller.hub = Mock()
    controller.settings.screen_ocr_enabled = False
    controller.settings.voice_route = 'hub'
    controller.queue.put(np.full(16000, 0.1, dtype=np.float32))
    controller.handle('stop')
    events = []
    previewed = Event()

    def record(number, kind, payload):
        events.append((kind, payload))
        if kind == 'preview':
            previewed.set()

    # 测试线程在模拟网络等待期间不运行 Qt 事件循环，只在发射线程记录事件。
    controller.event.connect(record, Qt.DirectConnection)
    return events, previewed


def test_three_stage_cloud_asr_preempts_slow_local_preview(controller, monkeypatch):
    monkeypatch.setattr('voice_pc.main.read_session_context', Mock(return_value=EDITOR))
    controller.settings = Settings(_env_file=None, voice_route='direct', screen_ocr_enabled=True,
                                   dashscope_api_key='q', llm_api_key='m')
    controller.offline = Mock()
    entered, release, first_preview = Event(), Event(), Event()
    ocr = Future()
    controller.pool.submit.return_value = ocr
    events, workers = [], []

    def capture_worker(**kwargs):
        worker = Thread(**kwargs)
        workers.append(worker)
        return worker

    def record(number, kind, payload):
        events.append((kind, payload))
        if kind == 'preview' and payload == '本地初稿':
            first_preview.set()
        if kind == 'preview' and payload == '阿里云准确文本':
            ocr.set_result(('识屏上下文', ['屏幕术语'], '就绪'))

    def transcribe(samples):
        if len(samples) == 16000:
            return '本地初稿'
        entered.set()
        assert release.wait(8)
        return '过时的本地尾音'

    def respond(request):
        if request.url.host == 'dashscope.aliyuncs.com':
            assert not ocr.done() and not release.is_set()
            return httpx.Response(200, json={'output': {'text': '阿里云准确文本'}})
        assert events[-1] == ('preview', '阿里云准确文本') and not release.is_set()
        data = json.loads(json.loads(request.content)['messages'][1]['content'])
        assert data['voice'] == '阿里云准确文本' and data['context']['screen_context'] == '识屏上下文'
        assert '屏幕术语' in data['context']['screen_terms']
        assert list(data) == ['hotwords', 'corrections', 'task', 'context', 'voice']
        release.set()
        for worker in workers:
            worker.join(3)
            assert not worker.is_alive()
        return httpx.Response(200, json={'choices': [{'message': {'content': '精校后的定稿。'}}]})

    monkeypatch.setattr('voice_pc.main.Thread', capture_worker)
    controller.offline.transcribe.side_effect = transcribe
    controller.event.connect(record, Qt.DirectConnection)
    http = httpx.Client(transport=httpx.MockTransport(respond))
    controller.direct = DirectClient(controller.settings, client=http)
    recognition = Thread(target=controller.recognize, args=(3, controller.queue, controller.cancelled, EDITOR, -41.0))
    recognition.start()
    try:
        controller.queue.put(np.full(16000, 0.1, dtype=np.float32))
        assert first_preview.wait(3)
        controller.queue.put(np.full(16000, 0.1, dtype=np.float32))
        assert entered.wait(3)
        controller.queue.put(np.full(3200, 0.2, dtype=np.float32))
        controller.queue.put(None)
        recognition.join(5)
        assert not recognition.is_alive()
    finally:
        release.set()
        controller.queue.put(None)
        recognition.join(3)
        for worker in workers:
            worker.join(3)
        http.close()
    assert [kind for kind, _ in events] == ['context', 'preview', 'preview', 'done']
    assert controller.offline.transcribe.call_count == 2
    assert [text for kind, text in events if kind == 'preview'] == ['本地初稿', '阿里云准确文本']
    assert events[-1][1][1] == '阿里云准确文本'
    for kind, payload in events:
        controller.update(3, kind, payload)
    controller.injector.commit.assert_called_once_with(EDITOR, '阿里云准确文本', '精校后的定稿。', native_preedit_used=True)


@pytest.mark.parametrize('selected,spoken', [('', '好的'), ('原文', '改为英文')])
def test_short_and_rewrite_skip_cloud_preview(controller, monkeypatch, selected, spoken):
    editor = replace(EDITOR, selected_text=selected)
    monkeypatch.setattr('voice_pc.main.read_session_context', Mock(return_value=editor))
    controller.settings = Settings(_env_file=None, voice_route='direct', screen_ocr_enabled=False,
                                   dashscope_api_key='q', llm_api_key='m')
    controller.offline = Mock()
    controller.offline.transcribe.return_value = ''
    events = []
    controller.event.connect(lambda number, kind, payload: events.append((kind, payload)), Qt.DirectConnection)

    def respond(request):
        if request.url.host == 'dashscope.aliyuncs.com':
            return httpx.Response(200, json={'output': {'text': spoken}})
        assert selected
        return httpx.Response(200, json={'choices': [{'message': {'content': 'Rewritten'}}]})

    http = httpx.Client(transport=httpx.MockTransport(respond))
    controller.direct = DirectClient(controller.settings, client=http)
    try:
        controller.queue.put(np.full(16000, 0.1, dtype=np.float32))
        controller.queue.put(None)
        controller.recognize(3, controller.queue, controller.cancelled, editor, -41.0)
        assert [kind for kind, _ in events] == ['context', 'done']
        assert events[-1][1][2]['text'] == ('Rewritten' if selected else spoken)
    finally:
        http.close()


def test_release_does_not_wait_for_inflight_local_preview(controller, monkeypatch):
    monkeypatch.setattr('voice_pc.main.read_session_context', Mock(return_value=EDITOR))
    encoder = Mock(wraps=encode_audio)
    monkeypatch.setattr('voice_pc.main.encode_audio', encoder)
    controller.settings.screen_ocr_enabled = False
    controller.settings.cloud_asr_finalize = True
    controller.settings.voice_route = 'hub'
    controller.offline = Mock()
    controller.hub = Mock()
    preview_entered, release_preview = Event(), Event()
    workers, events = [], []
    controller.event.connect(lambda number, kind, payload: events.append(kind), Qt.DirectConnection)

    def capture_worker(**kwargs):
        worker = Thread(**kwargs)
        workers.append(worker)
        return worker

    def transcribe(samples):
        preview_entered.set()
        assert release_preview.wait(8)
        return '迟到的预览'

    def refine(draft, asr, context, audio):
        assert audio and not release_preview.is_set()
        return dict(text='云端定稿', asr_text='云端原稿', asr_source='dashscope', llm_status='ok')

    monkeypatch.setattr('voice_pc.main.Thread', capture_worker)
    controller.offline.transcribe.side_effect = transcribe
    controller.hub.finalize.side_effect = refine
    speech = np.full(16000, 0.1, dtype=np.float32)
    tail = np.full(3200, 0.2, dtype=np.float32)
    recognition = Thread(target=controller.recognize, args=(3, controller.queue, controller.cancelled, EDITOR, -41.0))
    recognition.start()
    try:
        controller.queue.put(speech)
        assert preview_entered.wait(3)
        controller.queue.put(tail)
        controller.queue.put(None)
        recognition.join(3)
        assert not recognition.is_alive() and not release_preview.is_set()
        assert events == ['context', 'done']
        controller.hub.finalize.assert_called_once()
        np.testing.assert_array_equal(encoder.call_args.args[0], np.concatenate((speech, tail)))
    finally:
        release_preview.set()
        controller.queue.put(None)
        recognition.join(3)
        for worker in workers:
            worker.join(3)
    assert not any(worker.is_alive() for worker in workers)
    assert events == ['context', 'done']


def test_parallel_local_preview_updates_while_cloud_refines(controller, released_dictation):
    events, previewed = released_dictation
    cloud_started = Event()

    def transcribe(samples):
        assert cloud_started.wait(3)
        return '本机补全'

    def refine(draft, asr, context, audio):
        assert audio and not previewed.is_set()
        cloud_started.set()
        assert previewed.wait(3)
        return dict(text='云端定稿', asr_text='云端原稿', asr_source='dashscope', llm_status='ok')

    controller.offline.transcribe.side_effect = transcribe
    controller.hub.finalize.side_effect = refine
    controller.recognize(3, controller.queue, controller.cancelled, EDITOR, -41.0)
    assert [kind for kind, _ in events] == ['context', 'preview', 'done']
    assert events[1][1] == '本机补全'
    assert events[-1][1][2]['text'] == '云端定稿'
    controller.offline.transcribe.assert_called_once()
    controller.hub.finalize.assert_called_once()


def test_parallel_local_fallback_uses_complete_transcript(controller, released_dictation):
    events, _ = released_dictation
    offline = Event()

    def transcribe(samples):
        assert offline.wait(3)
        return '完整本机稿'

    def network_failure(*args, **kwargs):
        offline.set()
        return dict(text='', asr_text='', asr_source='local_offline', llm_status='offline')

    controller.hub.finalize.side_effect = network_failure
    controller.offline.transcribe.side_effect = transcribe
    controller.recognize(3, controller.queue, controller.cancelled, EDITOR, -41.0)
    assert [kind for kind, _ in events] == ['context', 'preview', 'done']
    for kind, payload in events:
        controller.update(3, kind, payload)
    controller.injector.commit.assert_called_once_with(EDITOR, '完整本机稿', '完整本机稿', native_preedit_used=True)
    controller.hub.finalize.assert_called_once()


def test_late_local_preview_suppressed_after_cloud_done(controller, released_dictation, monkeypatch):
    events, previewed = released_dictation
    release_local = Event()
    workers = []

    def capture_worker(**kwargs):
        worker = Thread(**kwargs)
        workers.append(worker)
        return worker

    def transcribe(samples):
        assert release_local.wait(3)
        return '迟到的草稿'

    monkeypatch.setattr('voice_pc.main.Thread', capture_worker)
    controller.offline.transcribe.side_effect = transcribe
    controller.hub.finalize.return_value = dict(text='定稿', asr_text='原稿', asr_source='dashscope', llm_status='ok')
    try:
        controller.recognize(3, controller.queue, controller.cancelled, EDITOR, -41.0)
        assert events[-1][0] == 'done' and workers[0].is_alive()
    finally:
        release_local.set()
        for worker in workers:
            worker.join(3)
    assert not workers[0].is_alive() and not previewed.is_set()
    assert [kind for kind, _ in events] == ['context', 'done']


@pytest.mark.parametrize('debug,reason', [(True, 'ok'), (True, '超时'), (True, '黑屏'), (False, 'ok')])
def test_dictation_debug_line(controller, monkeypatch, caplog, debug, reason):
    monkeypatch.setattr('voice_pc.main.read_session_context', Mock(return_value=EDITOR))
    controller.debug = debug
    controller.offline = Mock()
    controller.offline.transcribe.return_value = '本地预览'
    controller.hub = Mock()
    controller.hub.finalize.return_value = dict(asr_source='dashscope', asr_text='真没拿\n你好',
                                                text='Gemini，你好', polish_tier='light', llm_status='ok')
    controller.settings.screen_ocr_enabled = True
    controller.ocr.scan.return_value = ('私密屏幕正文', ['Gemini']) if reason == 'ok' else ('', [])
    controller.ocr.last_scan_reason = reason

    def submit(job):
        future = Future()
        if reason == '超时':
            future.set_exception(TimeoutError())
        else:
            future.set_result(job())
        return future

    controller.pool.submit.side_effect = submit
    controller.queue.put(np.full(16000, 0.1, dtype=np.float32))
    controller.queue.put(None)
    with caplog.at_level(logging.INFO):
        controller.recognize(3, controller.queue, controller.cancelled, EDITOR, -41.0)
    payload = controller.hub.finalize.call_args.args[2]
    assert payload.get('screen_terms', []) == (['Gemini'] if reason == 'ok' else [])
    lines = [line for line in caplog.messages if line.startswith('[听写]')]
    assert len(lines) == int(debug)
    if debug:
        line = lines[0]
        assert 'editor.exe(原生听写)' in line and '底噪=-41dB' in line and 'OCR=' in line
        assert "dashscope='真没拿 你好' -> light/ok='Gemini，你好'" in line
        assert ('词=[\'Gemini\']' if reason == 'ok' else reason) in line
        assert '私密屏幕正文' not in line and '标题' not in line and '\n' not in line


def test_private_field_debug_line(controller, monkeypatch, caplog):
    monkeypatch.setattr('voice_pc.main.read_session_context', Mock(return_value=replace(EDITOR, password=True)))
    controller.debug = True
    with caplog.at_level(logging.INFO):
        controller.recognize(3, controller.queue, controller.cancelled, EDITOR)
    assert caplog.messages == ['[听写] 密码框或无法确认焦点，已取消听写']
    controller.pool.submit.assert_not_called()


def test_edit_hotwords_offline_does_not_create_file(controller, monkeypatch):
    open_file = Mock()
    monkeypatch.setattr('voice_pc.main.os.startfile', open_file)
    controller.hub = Mock()
    controller.hub.get_vocabulary.return_value = None
    controller.edit_hotwords()
    assert not controller.hotwords_path.exists()
    controller.tray.showMessage.assert_called_once()
    open_file.assert_not_called()


def test_edit_hotwords_saves_and_retries(controller, monkeypatch):
    open_file = Mock()
    monkeypatch.setattr('voice_pc.main.os.startfile', open_file)
    controller._watch_hotwords()
    controller.hub = Mock()
    controller.hub.get_vocabulary.return_value = {'manual_terms': ['Codex']}
    controller.hub.health.return_value = {'asr_configured': True}
    controller.hub.hotwords.return_value = ['Gemini', 'Codex']
    controller.hub.history.return_value = []
    controller.offline = Mock(provider='cpu')
    controller.refreshed.connect(controller.show_status)
    controller.pool.submit.side_effect = lambda job: job()
    controller.refresh.side_effect = lambda reload=False: Controller.refresh(controller, reload)
    controller.edit_hotwords()
    path = controller.hotwords_path
    open_file.assert_called_once_with(str(path))
    assert 'Codex' in path.read_text('utf-8')
    controller._sync_hotwords_from_disk()
    controller.refresh.assert_not_called()
    replacement = path.with_suffix('.new')
    replacement.write_text('Gemini\nCodex\nGemini', encoding='utf-8')
    controller.hotwords_watcher.removePath(str(path))
    replacement.replace(path)
    controller._schedule_hotwords_sync()
    assert controller.hotwords_timer.isActive() and str(path) in controller.hotwords_watcher.files()
    controller.hotwords_timer.stop()
    controller.hub.update_manual_terms.side_effect = [None, {}]
    controller._sync_hotwords_from_disk()
    assert controller._last_synced_terms == ['Codex']
    controller.refresh()
    controller._sync_hotwords_from_disk()
    assert controller.hub.update_manual_terms.call_args_list == [call(['Gemini', 'Codex'])] * 2
    assert '词库 2' in controller.tray.set_status.call_args.args[0]
    path.write_bytes(b'\xff')
    controller.refresh(True)
    assert controller.hub.update_manual_terms.call_count == 2
    controller.hub.hotwords.assert_called_with(True)


def test_controller_tray_volume(controller):
    controller.set_level(0.12)
    for state in ('refining', 'idle'):
        controller.state = state
        controller.set_level(0.2)
    controller.tray.set_level.assert_called_once_with(0.12)
    controller.hud.level.setValue.assert_called_once_with(66)


@pytest.mark.parametrize('status,words,degraded', [
    ({'status': 'offline'}, [], True),
    ({'llm_configured': True}, None, True),
    ({'status': 'ok'}, [], True),
    ({'asr_configured': True}, [], False),
    ({'llm_configured': True}, [], False),
])
def test_controller_hub_status(controller, status, words, degraded):
    controller.hub = Mock()
    controller.hub.health.return_value = status
    controller.hub.hotwords.return_value = words
    controller.hub.history.return_value = []
    controller.offline = Mock(provider='cpu')
    controller.pool.submit.side_effect = lambda job: job()
    controller.refreshed.connect(controller.show_status)
    Controller.refresh(controller)
    controller.tray.set_health.assert_called_once_with('hub', 'degraded' if degraded else None)
    controller.tray.set_history.assert_called_once_with([])


@pytest.mark.parametrize('enabled', [True, False])
def test_controller_tray_fallback(controller, bridge, enabled):
    bridge.enabled = enabled
    legacy = replace(EDITOR, native_bridge=False, bridge_target=None)
    controller.update(3, 'context', legacy)
    controller.hud.show_at.assert_called_once_with(legacy.position)
    controller.finish()
    controller.tray.set_health.assert_not_called()
    controller.tray.flash.assert_not_called()


@pytest.mark.parametrize('source', ['local_offline', 'pc', 'draft_fallback'])
def test_local_recognition_without_cloud_request_keeps_normal_tray(controller, source):
    controller.settings.cloud_asr_finalize = False
    result = {'text': '定稿', 'llm_status': 'ok', 'asr_source': source}
    controller.update(3, 'done', (EDITOR, '原稿', result))
    controller.tray.flash.assert_not_called()


@pytest.mark.parametrize('result', [
    {'llm_status': 'offline'},
    {'llm_status': 'ok', 'asr_source': 'local_offline'},
    {'llm_status': 'ok', 'asr_source': 'pc'},
    {'llm_status': 'ok', 'asr_source': 'draft_fallback'},
])
def test_tray_degraded_after_successful_commit(controller, result):
    controller.update(3, 'done', (EDITOR, '原稿', dict(result, text='定稿')))
    controller.injector.commit.assert_called_once_with(EDITOR, '原稿', '定稿', native_preedit_used=False)
    controller.tray.flash.assert_called_once_with('degraded', 3000)
    controller.hud.message.assert_not_called()


@pytest.mark.parametrize('status', ['direct', 'skipped'])
def test_intentional_llm_skip_keeps_normal_tray(controller, status):
    controller.update(3, 'done', (EDITOR, '原稿', {'text': '原稿', 'llm_status': status}))
    controller.injector.commit.assert_called_once_with(EDITOR, '原稿', '原稿', native_preedit_used=False)
    controller.tray.flash.assert_not_called()


def test_tray_error_before_idle(controller):
    controller.finish('报错')
    calls = controller.tray.method_calls
    assert calls.index(call.flash('error')) < calls.index(call.set_activity('idle'))


def test_tray_mic_recovery(controller, monkeypatch):
    monkeypatch.setattr('voice_pc.main.input_devices', lambda: [(1, '不可用'), (2, '备用麦克风')])
    controller.state = 'idle'
    controller.audio.stream = None
    controller.handle('start')
    controller.tray.set_health.assert_called_once_with('mic', 'error')
    controller.audio.open.side_effect = [OSError('不可用'), None]
    controller.select_mic(1)
    controller.select_mic(2)
    assert Settings(root=controller.root).mic_device == '备用麦克风'
    assert controller.tray.set_health.call_args_list[-2:] == [call('mic', 'error'), call('mic', None)]


def token_exists():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Rime\Weasel') as key:
            winreg.QueryValueEx(key, 'VoiceBridgeToken')
            return True
    except FileNotFoundError:
        return False


def test_live_weasel_bridge_roundtrip(monkeypatch):
    executable = ROOT / 'downloads/weasel/output/test_bridge.exe'
    if not executable.is_file() or token_exists():
        pytest.skip('Build the isolated TSF host and close the voice client first')
    monkeypatch.setattr(injector, 'paste', Mock(side_effect=AssertionError('Unexpected paste')))
    monkeypatch.setattr(injector, 'send_chord', Mock(side_effect=AssertionError('Unexpected simulated key')))
    client = WeaselBridgeClient()
    process, top = None, None
    try:
        client.start(overwrite=False)
        assert token_exists()
        process = subprocess.Popen([str(executable), '--serve'], stdout=subprocess.PIPE, text=True)
        ready = Queue()
        Thread(target=lambda: ready.put(process.stdout.readline()), daemon=True).start()
        fields = ready.get(timeout=8).split()
        assert fields and fields[0] == 'READY', fields
        top, editor, password, pid, tid = map(int, fields[1:])
        assert pid == process.pid
        target = client.discover_target(top)
        assert target and (target.focus_hwnd, target.pid, target.tid) == (editor, pid, tid)
        assert client.ping(target).ok
        sequence = win32clipboard.GetClipboardSequenceNumber()

        def editor_text():
            buffer = ct.create_unicode_buffer(512)
            win32gui.SendMessage(editor, win32con.WM_GETTEXT, len(buffer), ct.addressof(buffer))
            return buffer.value

        base = Context(top, editor, (0, 0))
        context = enrich_with_bridge(base, top, client)
        assert context.native_bridge and not context.selected_text
        writer = injector.Injector(client)
        for preview in ('实时语音预览', '实时语音预览已更新'):
            assert client.update_preedit(target, preview).ok
            assert editor_text() == preview
        assert writer.commit(context, '原稿', '最终原生定稿。', native_preedit_used=True)
        assert editor_text() == '最终原生定稿。'
        assert sequence == win32clipboard.GetClipboardSequenceNumber()
        win32gui.SendMessage(editor, win32con.EM_SETSEL, 2, 6)
        rewrite = enrich_with_bridge(base, top, client)
        assert rewrite.native_bridge and rewrite.selected_text == '原生定稿' and rewrite.before_cursor == '最终'
        assert writer.commit(rewrite, '原稿内容', 'TSF改写')
        assert editor_text() == '最终TSF改写。'
        assert writer.replace_last_with_raw()
        assert editor_text() == '最终原稿内容。'
        assert client.update_preedit(target, '要取消').ok
        assert '要取消' in editor_text()
        assert client.cancel(target).ok and editor_text() == '最终原稿内容。'
        assert win32gui.SendMessage(top, win32con.WM_APP + 1, 0, 0)
        protected = client.discover_target(top)
        assert protected and protected.focus_hwnd == password
        denied = client.get_context(protected)
        assert not denied.ok and not {'before_cursor', 'selected_text'}.intersection(denied.data)
        assert sequence == win32clipboard.GetClipboardSequenceNumber()
    finally:
        try:
            if process is not None:
                if top and win32gui.IsWindow(top):
                    win32gui.PostMessage(top, win32con.WM_APP + 2, 0, 0)
                try:
                    assert process.wait(timeout=3) == 0
                except subprocess.TimeoutExpired:
                    process.terminate()
                    process.wait(timeout=3)
                    raise
                finally:
                    process.stdout.close()
        finally:
            client.close()
            assert not token_exists()


def test_bridge_retries_transient_get_context():
    bridge = Mock(enabled=True)
    bridge.discover_target.return_value = TARGET
    bridge.ping.return_value = BridgeReply(True, '', {'protocol': 1, 'pid': 44, 'tid': 55})
    bridge.get_context.side_effect = [
        BridgeReply(False, 'edit_unavailable'),
        BridgeReply(True, '', {'selected_text': '', 'before_cursor': '前文', 'has_pos': True, 'position': [10, 20]}),
    ]
    base = Context(11, 22, (0, 0), app_name='Antigravity.exe', window_title='Chat', verified=True)
    result = enrich_with_bridge(base, 11, bridge, retry_delays=(0.0, 0.0))
    assert result.native_bridge and result.before_cursor == '前文'
    assert bridge.get_context.call_count == 2


def test_bridge_does_not_retry_password_or_disabled():
    for reply in (BridgeReply(False, 'password', {'password': True}), BridgeReply(False, 'disabled')):
        bridge = Mock(enabled=True)
        bridge.discover_target.return_value = TARGET
        bridge.ping.return_value = BridgeReply(True, '', {'protocol': 1, 'pid': 44, 'tid': 55})
        bridge.get_context.return_value = reply
        base = Context(11, 22, (0, 0), app_name='QQ.exe', verified=True)
        result = enrich_with_bridge(base, 11, bridge, retry_delays=(0.0, 0.0))
        assert not result.native_bridge and bridge.get_context.call_count == 1
        assert result.password == (reply.error == 'password')


def test_inline_preedit_tolerates_transient_busy(controller, bridge):
    controller.hide_native_hud = True
    controller.update(3, 'context', EDITOR)
    bridge.update_preedit.side_effect = [
        BridgeReply(False, 'edit_unavailable'),
        BridgeReply(True),
    ]
    assert controller._push_inline_preedit('草稿') is True
    assert controller.native_inline and controller.native_target == TARGET
    controller.hud.show_at.assert_not_called()
    assert controller._push_inline_preedit('草稿更新') is True
    assert controller._inline_transient_failures == 0
