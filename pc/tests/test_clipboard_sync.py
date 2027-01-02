import json
import sys
from contextlib import nullcontext
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import httpx
import pytest
import win32con
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from voice_pc import clipboard_sync as sync, main
from voice_pc.config import Settings
from voice_pc.config_store import save_config_bundle
from voice_pc.hud import TrayController


@pytest.fixture
def settings():
    return Settings(_env_file=None, webdav_url='http://sync.invalid/dav/', webdav_user='test',
                    webdav_password='test', clipboard_sync_max_chars=50, clipboard_sync_blocked_apps='')


def test_text_formats():
    text = '  一行\r\n另一行 😄\n '
    raw = sync.encode_text_payload(text)
    assert json.loads(raw) == {'Type': 'Text', 'Clipboard': text, 'File': ''}
    assert sync.parse_text_payload(raw) == text
    assert sync.parse_text_payload(json.dumps({'type': 'text', 'text': text, 'dataName': '',
                                               'hasData': False}).encode()) == text


@pytest.mark.parametrize('bad', [b'{', b'\xff', b'null', b'[]', b'{"Type":3}', b'{"Clipboard":"x"}',
                                 b'{"Type":"Text","Clipboard":null}', b'{"Type":"Text","Clipboard":""}',
                                 b'{"Type":"Image","Clipboard":"x"}', b'{"type":"File","text":"x"}',
                                 b'{"type":"Text","text":"x","hasData":true}',
                                 b'{"type":"Text","text":"x","dataName":"file"}',
                                 b'{"Type":"Text","Clipboard":"x","File":"x.png"}'])
def test_invalid_or_file_payload(bad):
    assert sync.parse_text_payload(bad) is None


def test_webdav_sync(settings):
    received = []
    responses = iter([
        (200, 'old', 'a'), (304, None, 'a'), (404, None, None), (201, None, None),
        (200, 'pc', 'b'), (200, 'phone\ntext', 'c'), (200, 'phone\ntext', 'd'), (204, None, 'e'),
    ])
    requests = []

    def webdav(request):
        assert str(request.url) == 'http://sync.invalid/dav/clipboard/SyncClipboard.json'
        requests.append((request.method, request.headers.get('if-none-match')))
        if request.method == 'PUT':
            assert request.headers['content-type'] == 'application/json; charset=utf-8'
            assert sync.parse_text_payload(request.content) == 'pc'
        code, text, etag = next(responses)
        return httpx.Response(code, content=sync.encode_text_payload(text) if text else b'',
                              headers={'ETag': etag} if etag else {})

    with httpx.Client(transport=httpx.MockTransport(webdav)) as client:
        worker = sync.ClipboardSync(settings, received.append, client=client)
        assert worker.poll_once(initial=True) and not received
        assert worker.poll_once() and worker.poll_once() and not received
        assert worker.upload_text('pc') and worker.poll_once() and not received
        assert worker.poll_once() and worker.poll_once() and received == ['phone\ntext']
        assert worker.upload_text('pc') and worker._etag == 'e'
        assert requests == [('GET', None), ('GET', 'a'), ('GET', 'a'), ('PUT', None),
                            ('GET', None), ('GET', 'b'), ('GET', 'c'), ('PUT', None)]
        worker.stop()
        assert not client.is_closed


def test_resume_remote_changes(settings):
    received, states = [], []
    unchanged = '已同步'
    changed = '电脑关机时复制的新文字'
    responses = iter([(200, unchanged, 'v1'), (304, '', 'v1'), (200, unchanged, 'v2'), (200, changed, 'v3')])
    tags = []
    delivered = Event()

    def webdav(request):
        tags.append(request.headers.get('If-None-Match'))
        code, text, etag = next(responses)
        return httpx.Response(code, headers={'ETag': etag}, content=sync.encode_text_payload(text))

    def receive(text):
        received.append(text)
        delivered.set()

    with httpx.Client(transport=httpx.MockTransport(webdav)) as client:
        def create_worker():
            etag, digest = states[-1] if states else (None, None)
            return sync.ClipboardSync(settings, receive, client=client, last_etag=etag, last_hash=digest,
                                      on_state_change=lambda tag, value: states.append((tag, value)))

        first = create_worker()
        assert first.poll_once(initial=True) and not received
        assert states == [('v1', sync.text_hash(unchanged))]
        first.stop()
        resumed = create_worker()
        assert resumed.poll_once() and resumed.poll_once() and not received
        resumed.stop()
        restarted = create_worker()
        restarted.start()
        try:
            assert delivered.wait(3)
        finally:
            restarted.stop()
        assert tags == [None, 'v1', 'v1', 'v2']
        assert received == [changed] and states[-1] == ('v3', sync.text_hash(changed))


def test_limits_toggle_and_recovery(settings):
    received = []
    client = Mock()
    client.get.side_effect = [httpx.ConnectError('offline'), httpx.Response(404),
                              httpx.Response(200, request=httpx.Request('GET', settings.webdav_url),
                                             content=sync.encode_text_payload('x' * 51))]
    worker = sync.ClipboardSync(settings, received.append, client=client)
    worker.set_enabled(False)
    worker.enqueue_upload('disabled')
    assert not worker.poll_once() and not worker.upload_text('disabled')
    assert worker._pending_upload is None
    client.get.assert_not_called()
    worker.set_enabled(True)
    assert not worker.poll_once() and worker._offline
    assert worker.poll_once() and not worker._offline
    assert worker.poll_once() and not received
    worker.enqueue_upload('x' * 51)
    assert worker._pending_upload is None and not worker.upload_text('x' * 51)
    client.put.assert_not_called()
    worker.enqueue_upload('first')
    worker.enqueue_upload('latest')
    assert worker._pending_upload == 'latest'
    worker.set_enabled(False)
    assert worker._pending_upload is None


def test_missing_credentials(settings):
    settings.webdav_password = ''
    worker = sync.ClipboardSync(settings, Mock())
    worker.start()
    assert not worker.enabled and not worker.poll_once() and not worker.upload_text('disabled')
    worker.stop()
    assert worker._client.is_closed


def test_sync_thread_prefers_new_local_copy(settings):
    polling, release, uploaded = Event(), Event(), Event()
    received, sent = [], []

    def webdav(request):
        if request.method == 'GET':
            polling.set()
            assert release.wait(3)
            return httpx.Response(200, content=sync.encode_text_payload('stale'))
        sent.append(sync.parse_text_payload(request.content))
        uploaded.set()
        return httpx.Response(201)

    with httpx.Client(transport=httpx.MockTransport(webdav)) as client:
        worker = sync.ClipboardSync(settings, received.append, client=client)
        worker.start()
        try:
            assert polling.wait(3)
            worker.enqueue_upload('old')
            worker.enqueue_upload('latest')
            release.set()
            assert uploaded.wait(3)
        finally:
            release.set()
            worker.stop()
        assert sent == ['latest'] and not received and not worker._thread.is_alive()


@pytest.fixture
def clipboard_data(monkeypatch):
    data = {win32con.CF_UNICODETEXT: '复制文字'}
    monkeypatch.setattr(sync, 'current_sequence_number', lambda: 42)
    monkeypatch.setattr(sync, 'read_window_metadata', lambda hwnd: ('Editor.exe', ''))
    monkeypatch.setattr(sync, 'open_clipboard', lambda **kwargs: nullcontext())
    monkeypatch.setattr(sync, 'exclusion_formats', lambda: (1001, 1002, 1003))
    monkeypatch.setattr(sync.clipboard, 'GetClipboardOwner', lambda: 21)
    monkeypatch.setattr(sync.clipboard, 'IsClipboardFormatAvailable', data.__contains__)
    monkeypatch.setattr(sync.clipboard, 'GetClipboardData', data.__getitem__)
    return data


@pytest.mark.parametrize('fmt', [1001, 1002, 1003, win32con.CF_HDROP, win32con.CF_BITMAP, win32con.CF_DIB])
def test_skip_private_and_nontext(clipboard_data, fmt):
    clipboard_data[fmt] = bytes(4)
    assert sync.read_local_syncable_text(set(), 50) == (42, None)


def test_local_filtering(clipboard_data, settings, monkeypatch):
    clipboard_data[1002] = (1).to_bytes(4, 'little')
    assert sync.read_local_syncable_text(set(), 4) == (42, '复制文字')
    assert sync.read_local_syncable_text(set(), 3) == (42, None)
    monkeypatch.setattr(sync, 'read_window_metadata', lambda hwnd: ('KeePassXC.exe', ''))
    assert sync.read_local_syncable_text(sync.blocked_app_set(settings), 4) == (42, None)
    settings.clipboard_sync_blocked_apps = ' Test.exe , OTHER.exe '
    assert sync.blocked_app_set(settings) == {'test.exe', 'other.exe'}
    clipboard_data.clear()
    assert sync.read_local_syncable_text(set(), 50) == (42, None)


def test_incoming_text_allows_windows_history(monkeypatch):
    write = Mock(return_value=123)
    monkeypatch.setattr(sync, 'write_clipboard', write)
    assert sync.write_local_text('手机文字') == 123
    write.assert_called_once_with([(win32con.CF_UNICODETEXT, '手机文字')], exclude_from_monitors=False)


def test_controller_no_echo_or_overwrite(monkeypatch, settings, tmp_path):
    app = QApplication.instance() or QApplication([])
    controller = main.Controller.__new__(main.Controller)
    QObject.__init__(controller)
    controller.settings = settings
    controller.clipboard_sync = Mock(configured=True)
    controller.clipboard_blocked_apps = set()
    controller.clipboard_timer = Mock()
    controller.root = tmp_path
    controller.dialog = controller.pending_settings = None
    controller._watch_settings()
    seq = 10
    write = Mock(return_value=11)
    monkeypatch.setattr(main, 'current_sequence_number', lambda: seq)
    monkeypatch.setattr(main, 'write_local_text', write)
    monkeypatch.setattr(main, 'read_local_syncable_text', lambda *args: (seq, '主动复制'))
    controller.set_clipboard_sync_enabled(True)
    controller._apply_remote_clipboard('手机文字')
    seq = 11
    controller._check_local_clipboard()
    controller.clipboard_sync.enqueue_upload.assert_not_called()
    seq = 12
    controller._apply_remote_clipboard('迟到的消息')
    controller._check_local_clipboard()
    controller.clipboard_sync.enqueue_upload.assert_called_once_with('主动复制')
    controller.set_clipboard_sync_enabled(False)
    controller._apply_remote_clipboard('关闭后')
    write.assert_called_once_with('手机文字')
    assert not Settings(root=tmp_path).clipboard_sync_enabled


def test_settings_toggle_clipboard_sync(tmp_path, monkeypatch):
    from voice_pc import settings_dialog as ui
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(ui, 'input_devices', lambda: [])
    dialog = ui.SettingsDialog(tmp_path, lambda cfg, sec, *, save: save_config_bundle(tmp_path, cfg, sec), Mock())
    try:
        toggle = dialog.fields['sync.clipboard_sync_enabled']
        assert not toggle.isChecked()
        toggle.click()
        dialog.save()
        assert Settings(root=tmp_path).clipboard_sync_enabled is True
    finally:
        dialog.close()
        dialog.deleteLater()
        app.processEvents()
