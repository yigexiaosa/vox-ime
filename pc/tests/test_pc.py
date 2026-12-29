import io
import json
import subprocess
from dataclasses import replace
from pathlib import Path
import sys
from threading import Event, Thread
from time import perf_counter
from unittest.mock import Mock

import httpx
import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from voice_pc import context_reader, hotkey, injector
from voice_pc.asr_engine import OfflineAsrEngine
from voice_pc.asr_server import create_app, decode_audio, server_for
from voice_pc.audio_capture import AudioCapture
from voice_pc.config import OFFLINE, Settings
from voice_pc.context_reader import Context, read_context
from voice_pc.hotkey import Hotkeys
from voice_pc.hub_client import HubClient, encode_audio, ensure_hotwords_file, parse_hotwords
from voice_pc.injector import exclusion_formats
from voice_pc.live_asr import LiveAsrSession, join_segments


def test_worker_without_console(monkeypatch):
    monkeypatch.setattr(sys, 'stderr', None)
    server = server_for(Mock(), Settings(_env_file=None))
    assert server.config.log_config is None
    assert not server.config.access_log


def test_background_logging_without_console(tmp_path):
    script = """
import logging
import sys
from pathlib import Path
from voice_pc import main

main.ROOT = Path(sys.argv[1])
sys.stdout = sys.stderr = None
main.configure_logging(False)
logging.info('private dictation sample')
logging.warning('后台运行')
"""
    subprocess.run([sys.executable, '-c', script, str(tmp_path)], check=True,
                   cwd=Path(__file__).resolve().parents[1], timeout=30)
    log = (tmp_path / 'logs' / 'voice_pc.log').read_text('utf-8')
    assert '后台运行' in log
    assert 'private dictation sample' not in log


def test_hotwords_file(tmp_path):
    path = tmp_path / 'manual' / 'hotwords.txt'
    ensure_hotwords_file(path, ['Gemini', 'Codex'])
    assert parse_hotwords(path.read_text('utf-8')) == ['Gemini', 'Codex']
    text = '\ufeff # 说明\n  Codex  \r\n\nGemini\nCodex\n' + '\n'.join(map(str, range(1000)))
    path.write_text(text, encoding='utf-8')
    ensure_hotwords_file(path, ['其他'])
    assert parse_hotwords(path.read_text('utf-8')) == ['Codex', 'Gemini', *map(str, range(998))]
    assert parse_hotwords('# 清空\n') == []


@pytest.mark.parametrize('status,vocabulary', [(200, {'corrections': {'旧词': '专名'}}), (200, {}), (503, {})])
def test_manual_terms_preserve_corrections(status, vocabulary):
    methods = []

    def respond(request):
        assert request.url.path == '/v1/hotwords'
        methods.append(request.method)
        if request.method == 'GET':
            return httpx.Response(status, json=vocabulary)
        assert json.loads(request.content) == {'manual_terms': ['Gemini'], 'corrections': {'旧词': '专名'}}
        return httpx.Response(200, json={'terms': ['Gemini']})

    hub = HubClient(Settings(_env_file=None, hub_url='https://test.invalid'))
    hub.client.close()
    with httpx.Client(base_url='https://test.invalid', transport=httpx.MockTransport(respond)) as hub.client:
        result = hub.update_manual_terms(['Gemini'])
    if vocabulary:
        assert methods == ['GET', 'PUT'] and result == {'terms': ['Gemini']}
    else:
        assert methods == ['GET'] and result is None


def sample(folder):
    paths = sorted(folder.rglob('*.wav'))
    assert paths, f'No test WAVs in {folder}'
    return paths[0].read_bytes()


@pytest.fixture(scope='module')
def offline():
    if not (OFFLINE / 'model.int8.onnx').is_file():
        pytest.skip('Offline SenseVoice model not downloaded')
    return OfflineAsrEngine(Settings().asr_provider)


def test_idle_noise_floor_resets_on_mic_change(monkeypatch):
    monkeypatch.setattr('voice_pc.audio_capture.sd.InputStream', Mock())
    capture = AudioCapture(Mock(pre_roll_ms=400, mic_device=''), Mock(), Mock())
    assert capture.noise_floor_db() is None
    ambient = np.full((1280, 1), 0.01, dtype=np.float32)
    for _ in range(8):
        capture.receive(ambient, 1280, None, None)
    capture.receive(ambient * 10, 1280, None, None)
    assert capture.noise_floor_db() == pytest.approx(-40.0, abs=0.01)
    capture.begin()
    for _ in range(10):
        capture.receive(ambient * 0, 1280, None, None)
    assert capture.noise_floor_db() == pytest.approx(-40.0, abs=0.01)
    capture.stop()
    capture.open(2)
    assert capture.noise_floor_db() is None and not capture.buffer
    capture.close()


def test_room_noise_and_key_click_never_reach_asr():
    transcribe = Mock(return_value='Yeah.')
    session = LiveAsrSession(transcribe, initial_floor_db=-41.0)
    samples = np.full(16000 * 13, 10 ** (-41 / 20), dtype=np.float32)
    samples[4050:4690] = 0.1
    for i in range(0, len(samples), 1280):
        assert session.feed(samples[i:i+1280]) is None
    assert not session.detector.speech_started
    assert session.finalize() == ''
    transcribe.assert_not_called()


def test_short_voice_above_room_noise_is_kept():
    transcribe = Mock(return_value='Yeah.')
    session = LiveAsrSession(transcribe, initial_floor_db=-41.0)
    ambient = np.full(1280, 10 ** (-41 / 20), dtype=np.float32)
    for _ in range(5):
        assert session.feed(ambient) is None
    assert session.feed(np.full(1280, 0.1, dtype=np.float32)) is None
    assert session.detector.speech_started
    previews = [session.feed(ambient) for _ in range(5)]
    assert 'Yeah.' in previews and session.finalize() == 'Yeah.'
    transcribe.assert_called_once()


@pytest.mark.parametrize('tail_level,expected', [(0.04, '下午五点'), (10 ** (-42 / 20), '下午')])
def test_finalize_transcribes_soft_trailing_speech_after_loud_body(tail_level, expected):
    transcribe = Mock(side_effect=['下午', '下午五点'])
    session = LiveAsrSession(transcribe, initial_floor_db=-42.0)
    assert session.feed(np.full(56000, 0.15, dtype=np.float32)) == '下午'
    for _ in range(5):
        assert session.feed(np.full(1280, tail_level, dtype=np.float32)) is None
    transcribe.assert_called_once()
    assert session.finalize() == expected
    assert session.finalize() == expected
    assert transcribe.call_count == (2 if expected == '下午五点' else 1)


def test_silent_tail_after_commit_skips_asr():
    transcribe = Mock(side_effect=['前段', '误识别'])
    session = LiveAsrSession(transcribe, commit_force_sec=0.8)
    for _ in range(10):
        session.feed(np.full(1280, 0.1, dtype=np.float32))
    assert session.committed_texts == ['前段']
    session.feed(np.zeros(8000, dtype=np.float32))
    assert session.finalize() == '前段'
    transcribe.assert_called_once()


def test_live_asr_incremental_and_commit(offline):
    samples = decode_audio((OFFLINE / 'test_wavs/zh.wav').read_bytes())
    session = LiveAsrSession(offline.transcribe)
    start = perf_counter()
    updates = [text for i in range(0, len(samples), 1280) if (text := session.feed(samples[i:i+1280]))]
    final = session.finalize()
    print(f'SenseVoice {len(updates)} updates in {perf_counter()-start:.3f}s, {final}')
    assert len(updates) >= 2 and final
    calls = []
    def fake(samples):
        calls.append(len(samples))
        return '前段' if len(samples) >= 12 * 16000 else '尾段'
    session = LiveAsrSession(fake)
    speech = np.full(1280, 0.1, dtype='float32')
    silence = np.zeros_like(speech)
    for _ in range(151):
        session.feed(speech)
    for _ in range(7):
        session.feed(silence)
    assert session.committed_samples == 158 * 1280
    assert session.committed_texts == ['前段']
    calls.clear()
    for _ in range(5):
        session.feed(speech)
    assert session.finalize() == '前段尾段'
    assert calls == [5 * 1280]
    np.testing.assert_array_equal(session.recorded_audio(), np.concatenate([speech] * 151 + [silence] * 7 + [speech] * 5))
    assert session.finalize() == '前段尾段' and len(calls) == 1


def test_live_commit_preserves_audio_appended_during_decode():
    entered, resume = Event(), Event()
    decoded = []

    def transcribe(samples):
        decoded.append(samples)
        if len(decoded) == 1:
            entered.set()
            assert resume.wait(5)
            return '开头'
        return '尾音'

    session = LiveAsrSession(transcribe, commit_force_sec=1, initial_floor_db=-41.0)
    speech = np.full(16000, 0.1, dtype=np.float32)
    tail = np.full(3200, 0.2, dtype=np.float32)
    assert session.append(speech)
    preview = Thread(target=session.recognize_latest_preview)
    preview.start()
    try:
        assert entered.wait(3)
        session.append(tail)
        np.testing.assert_array_equal(session.recorded_audio(), np.concatenate((speech, tail)))
    finally:
        resume.set()
        preview.join(3)
    assert not preview.is_alive()
    assert session.finalize() == '开头尾音'
    np.testing.assert_array_equal(decoded[0], speech)
    np.testing.assert_array_equal(decoded[1], tail)


def test_live_pause_and_reuse():
    calls = []
    def fake(samples):
        calls.append(len(samples))
        return 'Hello'
    session = LiveAsrSession(fake)
    speech = np.full(1280, 0.15, dtype='float32')
    punctuation = LiveAsrSession(lambda _: '.')
    for _ in range(16):
        assert punctuation.feed(speech) is None
    assert punctuation.finalize() == ''
    assert LiveAsrSession(lambda _: '.').finalize() == ''
    for _ in range(7):
        assert session.feed(speech) is None
    silence = np.zeros_like(speech)
    for _ in range(3):
        assert session.feed(silence) is None
    assert session.feed(silence) == 'Hello'
    session.feed(silence)
    assert session.finalize() == 'Hello' and len(calls) == 1
    assert join_segments(['Hello', 'world', '你好', '测试']) == 'Hello world你好测试'


def test_force_commit():
    session = LiveAsrSession(lambda _: '已锁定')
    for _ in range(300):
        session.feed(np.full(1280, 0.15, dtype='float32'))
    assert session.committed_samples == 24 * 16000
    assert session.finalize() == '已锁定'
    assert len(session.recorded_audio()) == 24 * 16000


@pytest.mark.parametrize('seconds', [0.3, 5])
def test_encode_opus(seconds):
    samples = np.full(int(seconds * 16000), 0.1, dtype=np.float32)
    name, content, mime = encode_audio(samples)
    assert (name, mime) == ('voice.ogg', 'audio/ogg')
    assert content.startswith(b'OggS') and b'OpusHead' in content
    assert len(decode_audio(content)) == len(samples)


def test_hub_finalize(monkeypatch):
    hub = HubClient(Settings(_env_file=None, hub_url='https://example.org', hub_auth_token='test'))
    context = {'app_name': '测试', 'before_cursor': '上下文'}
    audio = encode_audio(np.zeros(4800, dtype=np.float32))
    def respond(request):
        assert request.url.path == '/v1/voice/finalize'
        if request.headers['content-type'] == 'application/json':
            assert json.loads(request.content)['asr_text'] == '本地'
            raise httpx.ConnectError('offline')
        assert request.headers['content-type'].startswith('multipart/form-data')
        assert b'name="audio"; filename="voice.ogg"' in request.content
        assert audio[1] in request.content and b'name="context"' in request.content
        assert json.dumps(context, ensure_ascii=False).encode() in request.content
        if '草稿'.encode() in request.content:
            raise httpx.ReadTimeout('offline')
        return httpx.Response(200, json={'text': '云端', 'asr_source': 'dashscope'})
    hub.client.close()
    with httpx.Client(base_url='https://example.org', transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(hub, 'client', client)
        assert hub.finalize('', '', context, audio=audio)['asr_source'] == 'dashscope'
        result = hub.finalize('草稿', '', context, audio=audio)
        assert result == {'text': '草稿', 'asr_text': '草稿', 'asr_source': 'local_offline', 'llm_status': 'offline'}
        assert hub.finalize('草稿', '本地', context)['text'] == '本地'


def test_offline(offline):
    samples = decode_audio(sample(OFFLINE))
    start = perf_counter()
    text = offline.transcribe(samples)
    print(f'SenseVoice {offline.provider}, {len(samples)/16000:.2f}s, {perf_counter()-start:.3f}s, {text}')
    assert text


def test_worker(offline):
    config = Settings(pc_asr_auth_token='testing')
    with TestClient(create_app(offline, config)) as client:
        assert client.get('/health').json()['status'] == 'ok'
        files = {'audio': ('clip.wav', sample(OFFLINE), 'audio/wav')}
        assert client.post('/v1/transcribe', files=files).status_code == 401
        client.headers.update({'Authorization': 'Bearer testing'})
        assert client.post('/v1/transcribe', files=files).json()['text']
        assert client.post('/v1/transcribe', files={'audio': ('bad', b'bad')}).status_code == 422


@pytest.mark.parametrize('format', ['WAV', 'FLAC', 'OGG'])
def test_convert(format):
    target = io.BytesIO()
    sf.write(target, np.zeros((4410, 2)), 44100, format=format)
    assert decode_audio(target.getvalue()).shape == (1600,)


def test_context():
    actual = read_context()
    assert isinstance(actual, Context) and len(actual.position) == 2
    assert len(actual.before_cursor) <= 300
    protected = Context(123, 1, (0, 0), password=True, verified=True)
    assert not protected.payload() and not protected.matches(protected)
    normal = Context(123, 1, (0, 0), verified=True)
    assert normal.matches(normal) and not normal.matches(protected)


def test_first_focus_warmup(monkeypatch):
    container = Context(123, 42, (0, 0), element=(1,), verified=True, control_type='PaneControl')
    editor = replace(container, element=(1, 2), control_type='EditControl', has_text_pattern=True, before_cursor='前文')
    monkeypatch.setattr(context_reader.win32gui, 'GetForegroundWindow', lambda: 123)
    for readings in ([container, editor], [container, container], [replace(container, password=True)],
                     [replace(container, verified=False), editor], [editor], [container, replace(editor, hwnd=456)]):
        read = Mock(side_effect=readings)
        monkeypatch.setattr(context_reader, 'read_context', read)
        assert context_reader.read_stable_context(123, delays=(0, 0)) is readings[-1]
        assert read.call_count == len(readings)
    cancelled = Event()
    cancelled.set()
    read = Mock(return_value=container)
    monkeypatch.setattr(context_reader, 'read_context', read)
    assert context_reader.read_stable_context(123, cancelled=cancelled) is container
    assert read.call_count == 1
    assert set(editor.payload()) == {'app_name', 'window_title', 'before_cursor', 'selected_text'}


def test_context_mismatch_reasons():
    editor = Context(123, 42, (0, 0), verified=True, element=(1, 2), before_cursor='前文')
    pending = replace(editor, focus=0)
    assert pending.matches(editor) and editor.matches(pending)
    assert not replace(pending, element=()).matches(replace(editor, element=()))
    for reason, changes in [('password', {'password': True}), ('unverified', {'verified': False}),
                            ('hwnd', {'hwnd': 456}), ('focus', {'focus': 11}), ('element', {'element': (1, 3)}),
                            ('selection', {'selected_text': '私密选区'}), ('before_cursor', {'before_cursor': '新前文'})]:
        changed = replace(editor, **changes)
        assert not editor.matches(changed)
        assert editor.mismatch_reason(changed, check_before_cursor=True) == reason
        assert editor.matches(changed, check_before_cursor=False) == (reason == 'before_cursor')
        assert editor.mismatch_reason(changed, check_before_cursor=False) == ('ok' if reason == 'before_cursor' else reason)


def test_commit_retries_only_unverified(monkeypatch, caplog):
    editor = Context(123, 42, (0, 0), verified=True, element=(1, 2), app_name='editor.exe')
    read = Mock(side_effect=[replace(editor, verified=False), editor, replace(editor, element=(1, 3)),
                             replace(editor, verified=False, password=True)])
    paste = Mock(return_value=True)
    monkeypatch.setattr(injector, 'read_context', read)
    monkeypatch.setattr(injector, 'paste', paste)
    client = injector.Injector()
    assert client.commit(editor, '原稿', '原稿')
    assert read.call_count == 2
    assert not client.commit(editor, '原稿', '定稿')
    assert not client.commit(editor, '原稿', '定稿')
    paste.assert_called_once_with('原稿', 123)
    assert 'element' in caplog.text and 'password' in caplog.text
    assert '原稿' not in caplog.text and '定稿' not in caplog.text


def test_commit_accepts_updated_prefix_only(monkeypatch):
    editor = Context(123, 42, (0, 0), verified=True, element=(1, 2), app_name='Antigravity.exe')
    updated = replace(editor, before_cursor='前文变化')
    read = Mock(side_effect=[updated, replace(updated, element=(1, 3))])
    paste = Mock(return_value=True)
    monkeypatch.setattr(injector, 'read_context', read)
    monkeypatch.setattr(injector, 'paste', paste)
    client = injector.Injector()
    assert client.commit(editor, '定稿', '定稿')
    assert not client.commit(editor, '定稿', '定稿')
    paste.assert_called_once_with('定稿', 123)


def test_exclusion_formats():
    registered = exclusion_formats()
    assert len(set(registered)) == 3 and all(registered)


def test_clipboard_roundtrip():
    from win32con import CF_UNICODETEXT
    from voice_pc.injector import current_clipboard_text, set_temporary, snapshot_clipboard, write_clipboard

    original = snapshot_clipboard()
    marker = '语音输入 · KEEP_ORIGINAL_12345'
    try:
        set_temporary(marker)
        saved = snapshot_clipboard()
        assert dict(saved)[CF_UNICODETEXT] == marker
        set_temporary('定稿')
        write_clipboard(saved)
        assert current_clipboard_text() == marker
    finally:
        if current_clipboard_text() in (marker, '定稿'):
            write_clipboard(original)


def test_accidental_tap():
    events = []
    keys = Hotkeys(Settings(_env_file=None, hotkey_mode='hold'), events.append)
    keys.press(keys.trigger)
    keys.release(keys.trigger)
    assert events == ['start', 'cancel']


def test_hold_debounces_release(monkeypatch, caplog):
    events = []
    stopped = Event()
    release_logged_at_stop = []

    def emit(action):
        events.append(action)
        if action == 'stop':
            release_logged_at_stop.append('Trigger released' in caplog.text)
            stopped.set()

    monkeypatch.setattr(hotkey, 'monotonic', Mock(side_effect=[1.0, 1.3, 1.8]))
    keys = Hotkeys(Settings(_env_file=None, hotkey='right_alt', hotkey_mode='hold', release_debounce_ms=40), emit)
    keys.press(hotkey.keyboard.Key.alt_l)
    keys.press(keys.trigger)
    keys.press(keys.trigger)
    keys.release(hotkey.keyboard.Key.alt_l)
    keys.release(keys.trigger, flags=0x81)
    keys.press(keys.trigger, flags=1)
    assert not stopped.wait(0.1)
    assert events == ['start']
    keys.release(keys.trigger, flags=0x81)
    timer = keys._stop_timer
    keys.release(keys.trigger)
    assert stopped.wait(1)
    timer.join(1)
    assert release_logged_at_stop == [False]
    assert events == ['start', 'stop']
    assert 'Ignored brief trigger bounce' in caplog.text
    assert 'Trigger released after 0.80s (flags=0x81)' in caplog.text


@pytest.mark.parametrize('cleanup', ['cancel', 'reset', 'stop'])
def test_pending_stop_cleanup(monkeypatch, cleanup):
    events = []
    monkeypatch.setattr(hotkey, 'monotonic', Mock(side_effect=[1.0, 1.3, 2.0]))
    keys = Hotkeys(Settings(_env_file=None, hotkey_mode='hold', release_debounce_ms=40), events.append)
    keys.press(keys.trigger)
    keys.release(keys.trigger)
    timer = keys._stop_timer
    getattr(keys, cleanup)()
    if cleanup != 'stop':
        keys.press(keys.trigger)
    timer.join(1)
    assert events == {'cancel': ['start', 'cancel', 'start'], 'reset': ['start', 'start'], 'stop': ['start']}[cleanup]


def test_toggle_and_reset(monkeypatch):
    events = []
    monkeypatch.setattr(hotkey, 'monotonic', Mock(side_effect=[1.0, 1.5, 2.0, 3.0]))
    keys = Hotkeys(Settings(_env_file=None, hotkey_mode='toggle'), events.append)
    keys.press(keys.trigger)
    keys.press(keys.trigger)
    keys.release(keys.trigger)
    assert events == ['start']
    keys.press(keys.trigger)
    keys.release(keys.trigger)
    assert events == ['start', 'stop']
    keys.press(keys.trigger)
    keys.release(keys.trigger)
    keys.reset()
    keys.press(keys.trigger)
    assert events == ['start', 'stop', 'start', 'start']


def test_immediate_release_and_undo(monkeypatch):
    events = []
    monkeypatch.setattr(hotkey, 'monotonic', Mock(side_effect=[1.0, 1.5, 2.0]))
    keys = Hotkeys(Settings(_env_file=None, hotkey='right_alt', hotkey_mode='hold', release_debounce_ms=0), events.append)
    keys.press(keys.trigger)
    keys.release(keys.trigger)
    assert events == ['start', 'stop']
    chord = [hotkey.keyboard.Key.ctrl_l, keys.trigger, hotkey.keyboard.KeyCode.from_char('z')]
    for key in chord:
        keys.press(key)
    for key in reversed(chord):
        keys.release(key)
    assert events == ['start', 'stop', 'start', 'cancel', 'undo']


def test_widgets():
    from PySide6.QtWidgets import QApplication
    from voice_pc.hud import Hud, TrayController
    from voice_pc.main import Controller
    app = QApplication.instance() or QApplication([])
    hud = Hud()
    tray = TrayController(lambda: None, lambda _: None, lambda _: None, app.quit)
    tray.set_history([{'text': '语音输入'}])
    assert tray.history.actions()[0].text() == '语音输入'
    hud.preview('预览')
    assert hud.text.text() == '预览' and Controller
    tray.hide()
    hud.close()


@pytest.mark.parametrize('app,title', [('keepassxc.EXE', '工作'), ('mstsc.exe', '远程'),
                                       ('Browser.exe', 'InPrivate'), ('Browser.exe', '无痕浏览'),
                                       ('Browser.exe', '重设密码'), ('Browser.exe', 'Incognito')])
def test_screen_privacy_before_capture(monkeypatch, app, title):
    from voice_pc import screen_ocr
    config = Settings(_env_file=None, screen_ocr_enabled=True)
    capture = Mock()
    monkeypatch.setattr(screen_ocr, 'capture_window', capture)
    assert screen_ocr.is_privacy_blocked(app, title, config.screen_ocr_blocked_apps)
    assert screen_ocr.ScreenOcrEngine(config).scan(123, app, title, (80, 90)) == ('', [])
    capture.assert_not_called()


def test_screen_terms():
    from voice_pc.screen_ocr import extract_screen_terms
    text = 'The 快速 RapidOCR. and rapidocr WITH NetBird Qwen3-ASR Fcitx5 AI of true aa\n密码 SecretValue'
    assert extract_screen_terms(text) == ['RapidOCR', 'NetBird', 'Qwen3-ASR', 'Fcitx5', 'AI']
    assert extract_screen_terms(text, 2) == ['RapidOCR', 'NetBird']


def test_screen_content_preserves_reading_order_and_prioritizes_nearby_terms():
    from voice_pc.screen_ocr import extract_screen_terms, select_screen_content

    def line(x, y, text):
        return [(x, y), (x + 100, y), (x + 100, y + 10), (x, y + 10)], text, 0.98

    items = [line(0, 20, 'Orca'), line(300, 190, 'Gemini，你自己想办法吧。'),
             line(0, 110, 'Blender'), line(300, 198, 'API_KEY=SecretValue')]
    text, terms = select_screen_content(items, (0, 0, 600, 400), (330, 205), 1)
    assert text == 'Orca\nBlender\nGemini，你自己想办法吧。'
    assert terms == ['Gemini', 'Blender', 'Orca']
    tokens = [f'Term{i}' for i in range(65)]
    assert extract_screen_terms(' '.join(tokens)) == tokens[:60]


def test_screen_line_selection():
    from voice_pc.screen_ocr import select_relevant_lines
    def line(x, y, text, score=0.97):
        return [(x, y), (x+100, y), (x+100, y+10), (x, y+10)], text, score
    items = [line(0, 200, '侧边栏'), line(300, 200, '光标附近'), line(300, 100, '上一行'),
             line(300, 190, '不清楚', 0.5), line(300, 180, 'API_KEY=example')]
    assert select_relevant_lines(items, (100, 100, 1100, 700), (750, 510), 0.5, 8) == '上一行\n光标附近'
    assert select_relevant_lines(items, (100, 100, 1100, 700), (750, 510), 0.5, 2) == '光标'


def test_screen_crop_rect():
    from voice_pc.screen_ocr import compute_crop_rect
    window = (-3840, 100, 0, 2260)
    left, top, right, bottom = compute_crop_rect(window, (-1920, 1600))
    assert right - left == 1300 and bottom - top == 1200
    assert (left + right) // 2 == -1920 and 1600 - top == 960
    assert compute_crop_rect(window, (100, 50)) == (-1300, 724, 0, 1924)
    assert compute_crop_rect(window, (-5, 2259)) == (-1300, 1060, 0, 2260)
    small = (10, 20, 810, 620)
    assert compute_crop_rect(small, (20, 25)) == compute_crop_rect(small, None) == small


def test_screen_scan(monkeypatch):
    from voice_pc import screen_ocr
    config = Settings(_env_file=None, screen_ocr_enabled=True, screen_ocr_device='cpu')
    engine = screen_ocr.ScreenOcrEngine(config)
    capture = Mock(return_value=(np.ones((100, 100, 3), dtype=np.uint8), (0, 0, 200, 200)))
    monkeypatch.setattr(screen_ocr, 'capture_window', capture)
    monkeypatch.setattr(screen_ocr.win32gui, 'GetWindowText', lambda _: '编辑器')
    engine._engine = Mock(spec=[], return_value=([([(0, 0), (50, 10)], '你好 RapidOCR', '0.98')], []))
    assert engine.scan(123, 'editor.exe', '编辑器', (50, 50)) == ('你好 RapidOCR', ['RapidOCR'])
    assert engine.last_scan_reason == 'ok'
    capture.assert_called_once_with(123, 1300, (50, 50))
    engine._engine.side_effect = RuntimeError('ocr unavailable')
    assert engine.scan(123, 'editor.exe', '编辑器', (50, 50)) == ('', [])
    assert engine.last_scan_reason == '异常(RuntimeError)'
    engine._engine.reset_mock()
    capture.return_value[0].fill(0)
    assert engine.scan(123, 'editor.exe', '编辑器', (50, 50)) == ('', [])
    assert engine.last_scan_reason == '黑屏'
    engine._engine.assert_not_called()
    capture.return_value = None
    assert engine.scan(123, 'editor.exe', '编辑器', (50, 50)) == ('', [])
    assert engine.last_scan_reason == '截屏失败'
    capture.reset_mock()
    monkeypatch.setattr(screen_ocr.win32gui, 'GetWindowText', lambda _: '密码')
    assert engine.scan(123, 'editor.exe', '编辑器', (50, 50)) == ('', [])
    assert engine.last_scan_reason == '隐私跳过'
    config.screen_ocr_enabled = False
    assert engine.scan(123, 'editor.exe', '编辑器', (50, 50)) == ('', [])
    assert engine.last_scan_reason == '关闭'
    capture.assert_not_called()


def test_asr_auto_ignores_ocr_cuda_dll(monkeypatch, tmp_path):
    from voice_pc import asr_engine
    package = tmp_path / 'sherpa_onnx'
    package.mkdir()
    runtime = tmp_path / 'onnxruntime' / 'capi'
    runtime.mkdir(parents=True)
    (runtime / 'onnxruntime_providers_cuda.dll').touch()
    monkeypatch.setattr(asr_engine, 'model_path', lambda folder, name, *others: str(folder / name))
    monkeypatch.setattr(asr_engine.sherpa_onnx, '__file__', str(package / '__init__.py'))
    recognizer = Mock()
    monkeypatch.setattr(asr_engine.sherpa_onnx, 'OfflineRecognizer', recognizer)
    assert OfflineAsrEngine('auto').provider == 'cpu'
    assert recognizer.from_sense_voice.call_args.kwargs['provider'] == 'cpu'


def test_select_near_caret_boxes():
    from voice_pc.screen_ocr import select_near_caret_boxes, run_near_caret_ocr
    above = [[40, 35], [60, 35], [60, 45], [40, 45]]
    below = [[40, 55], [60, 55], [60, 65], [40, 65]]
    side = [[0, 45], [20, 45], [20, 55], [0, 55]]
    geometry = (100, 100, 300, 300), (200, 200), 0.5
    boxes = [side, below, above]
    assert select_near_caret_boxes(boxes, *geometry, 2) == [above, below]
    assert len(select_near_caret_boxes(boxes * 20, *geometry)) == 32
    assert len(select_near_caret_boxes(boxes * 20, *geometry, 100)) == 40
    ocr = Mock(return_value=(boxes, []))
    ocr.text_rec.return_value = ([('识屏', 0.98)], 0.1)
    image = np.zeros((100, 100, 3), dtype=np.uint8)
    assert run_near_caret_ocr(ocr, image, *geometry, 1) == [(above, '识屏', 0.98)]
    ocr.assert_called_once_with(image, use_det=True, use_cls=False, use_rec=False)
    assert len(ocr.get_crop_img_list.call_args.args[1]) == 1
    ocr.text_rec.assert_called_once_with(ocr.get_crop_img_list.return_value)


def test_query_cuda_vram_percent_excludes_ocr_bytes(monkeypatch):
    from voice_pc import screen_ocr
    mib = 1024 ** 2
    memory = Mock(return_value=(6144 * mib, 8192 * mib))
    monkeypatch.setattr(screen_ocr, 'query_cuda_vram_bytes', memory)
    assert screen_ocr.query_cuda_vram_percent() == 75.0
    assert screen_ocr.query_cuda_vram_percent(731 * mib) == pytest.approx(66.08, abs=0.01)
    assert screen_ocr.query_cuda_vram_percent(-1) == 75.0
    assert screen_ocr.query_cuda_vram_percent(7000 * mib) == 0.0
    memory.return_value = None
    assert screen_ocr.query_cuda_vram_percent(731 * mib) is None


def test_process_vram_reader_retries_and_caches_per_pid(monkeypatch):
    from voice_pc import screen_ocr
    pdh = Mock()
    monkeypatch.setattr(screen_ocr, 'win32pdh', pdh)
    pdh.ExpandCounterPath.side_effect = [[], ['first', 'first', 'second'], ['third']]
    pdh.OpenQuery.side_effect = [1, 2]
    pdh.GetFormattedCounterValue.side_effect = [(0, 300), (0, 100), (0, 500), (0, -1), OSError()]
    reader = screen_ocr.ProcessVramReader()
    assert reader.read_bytes(None) == 0
    assert reader.read_bytes(123) == 0
    assert reader.read_bytes(123) == 400
    assert reader.read_bytes(123) == 500
    assert pdh.ExpandCounterPath.call_count == 2
    assert reader.read_bytes(124) == 0
    assert [call.args[0] for call in pdh.CloseQuery.call_args_list] == [1, 2]
    assert reader._query is None


def test_screen_cuda_excludes_own_vram_in_policy(monkeypatch):
    from voice_pc import screen_ocr
    mib = 1024 ** 2
    engine = screen_ocr.ScreenOcrEngine(Settings(_env_file=None, screen_ocr_enabled=True, screen_ocr_vram_poll_sec=0))
    worker = Mock(pid=123)
    worker.poll.return_value = None
    engine._worker = worker
    engine._worker_pid = 456
    engine._process_vram = Mock()
    engine._process_vram.read_bytes.return_value = 731 * mib
    memory = Mock(return_value=(6144 * mib, 8192 * mib))
    monkeypatch.setattr(screen_ocr, 'query_cuda_vram_bytes', memory)
    try:
        assert engine._should_use_cuda()
        engine._process_vram.read_bytes.assert_called_once_with(456)
        worker.terminate.assert_not_called()
        memory.return_value = (6554 * mib, 8192 * mib)
        assert not engine._should_use_cuda()
        worker.terminate.assert_called_once()
        engine._process_vram.close.assert_called_once()
        assert engine._worker is None and engine._worker_pid is None and engine._vram_policy.in_cpu_fallback
    finally:
        engine.close()


@pytest.fixture
def guarded_ocr(monkeypatch):
    from voice_pc import screen_ocr
    engine = screen_ocr.ScreenOcrEngine(Settings(_env_file=None, screen_ocr_enabled=True, screen_ocr_device='auto', screen_ocr_vram_poll_sec=0))
    engine._scan_cpu = Mock(return_value=('CPU', ['CPU']))
    image = np.ones((10, 10, 3), dtype=np.uint8)
    monkeypatch.setattr(screen_ocr, 'capture_window', lambda *_: (image, (0, 0, 10, 10)))
    monkeypatch.setattr(screen_ocr.win32gui, 'GetWindowText', lambda _: '编辑器')
    monkeypatch.setattr(screen_ocr, 'query_cuda_vram_percent', Mock(return_value=45.0))
    monkeypatch.setattr(screen_ocr.subprocess, 'Popen', Mock())
    worker = screen_ocr.subprocess.Popen.return_value
    worker.poll.return_value = None
    worker.stdin = io.BytesIO()
    worker.stdout = io.BytesIO()
    try:
        yield engine, worker, screen_ocr
    finally:
        engine.close()


@pytest.mark.parametrize('interruption', [70.0, 70.1, None])
def test_gpu_vram_policy_hysteresis(interruption):
    from voice_pc.screen_ocr import GpuVramPolicy
    policy = GpuVramPolicy()
    assert policy.evaluate(40, 0) == (True, None)
    assert policy.evaluate(70, 1) == (True, None)
    assert policy.evaluate(70.01, 2) == (False, 'to_cpu')
    assert policy.evaluate(80, 3) == (False, None)
    assert policy.evaluate(69.99, 4) == (False, None)
    assert policy.evaluate(50, 123) == (False, None)
    assert policy.evaluate(interruption, 124) == (False, None)
    assert policy.below_since is None
    assert policy.evaluate(60, 125) == (False, None)
    assert policy.evaluate(60, 244) == (False, None)
    assert policy.evaluate(69.99, 245) == (True, 'to_gpu')
    assert policy.evaluate(70, 246) == (True, None)


@pytest.mark.parametrize('usage', [None, 70.1, 85.0])
def test_screen_cuda_vram_guard_skips_when_over_threshold(guarded_ocr, usage):
    engine, _, module = guarded_ocr
    module.query_cuda_vram_percent.return_value = usage
    engine.warmup()
    assert engine._engine is None
    assert engine.scan(123, 'editor.exe', '编辑器', (5, 5)) == ('CPU', ['CPU'])
    module.subprocess.Popen.assert_not_called()


def test_screen_cuda_proactive_yield_and_recovery(guarded_ocr, monkeypatch):
    engine, worker, module = guarded_ocr
    clock = Mock(return_value=0.0)
    monkeypatch.setattr(module, 'monotonic', clock)
    engine.settings.screen_ocr_vram_poll_sec = 0.02
    released = Event()
    worker.terminate.side_effect = released.set
    engine._worker = worker
    engine.warmup()
    monitor = engine._monitor_thread
    assert monitor.is_alive()
    module.query_cuda_vram_percent.return_value = 72.0
    assert released.wait(2)
    worker.terminate.assert_called_once()
    assert engine._worker is None
    assert engine.scan(123, 'editor.exe', '编辑器', (5, 5)) == ('CPU', ['CPU'])
    with engine._lock:
        clock.return_value = 10.0
        module.query_cuda_vram_percent.return_value = 50.0
    assert not engine._should_use_cuda()
    clock.return_value = 129.0
    assert engine.scan(123, 'editor.exe', '编辑器', (5, 5)) == ('CPU', ['CPU'])
    module.subprocess.Popen.assert_not_called()
    new_worker = Mock(stdin=io.BytesIO(), stdout=io.BytesIO())
    new_worker.poll.return_value = None
    module.subprocess.Popen.return_value = new_worker
    module.write_frame(new_worker.stdout, {'ok': True, 'provider': 'CUDAExecutionProvider', 'text': 'GPU', 'terms': []})
    new_worker.stdout.seek(0)
    clock.return_value = 130.0
    assert engine.scan(123, 'editor.exe', '编辑器', (5, 5)) == ('GPU', [])
    assert engine._monitor_thread is monitor
    engine.close()
    assert not monitor.is_alive()
    new_worker.terminate.assert_called_once()


@pytest.mark.parametrize('enabled, device', [(False, 'auto'), (True, 'cpu')])
def test_screen_ocr_no_monitor_when_disabled_or_cpu(guarded_ocr, enabled, device):
    engine, _, module = guarded_ocr
    engine.settings.screen_ocr_enabled = enabled
    engine.settings.screen_ocr_device = device
    engine.settings.screen_ocr_vram_poll_sec = 5
    engine._load = Mock()
    engine.warmup()
    assert engine._monitor_thread is None
    assert engine._load.call_count == int(enabled)
    module.query_cuda_vram_percent.assert_not_called()


@pytest.mark.parametrize('response', [None, {'ok': False}, {'ok': True, 'provider': 'CPUExecutionProvider'}])
def test_screen_cuda_fallback_on_worker_error(guarded_ocr, response):
    engine, worker, module = guarded_ocr
    if response:
        module.write_frame(worker.stdout, response)
        worker.stdout.seek(0)
    assert engine.scan(123, 'editor.exe', '编辑器', (5, 5)) == ('CPU', ['CPU'])
    worker.terminate.assert_called_once()
    assert engine._worker is None and engine._idle_timer is None


def test_screen_cuda_resident_skips_idle_timer(guarded_ocr):
    engine, worker, module = guarded_ocr
    defaults = Settings(_env_file=None)
    assert defaults.release_debounce_ms == 60
    assert defaults.screen_ocr_cuda_mem_limit_mb == 1024
    assert defaults.screen_ocr_idle_unload_sec == 0
    for text in ('', '识别'):
        module.write_frame(worker.stdout, {'ok': True, 'pid': 456, 'provider': 'CUDAExecutionProvider',
                                           'text': text, 'terms': []})
    worker.stdout.seek(0)
    engine.warmup()
    module.subprocess.Popen.assert_called_once()
    assert engine._worker is worker and engine._idle_timer is None
    assert engine.scan(123, 'editor.exe', '编辑器', (5, 5)) == ('识别', [])
    module.subprocess.Popen.assert_called_once()
    assert engine._worker is worker and engine._idle_timer is None
    engine._scan_cpu.assert_not_called()


@pytest.mark.parametrize('manual_close', [False, True])
def test_screen_cuda_idle_unload(guarded_ocr, manual_close):
    engine, worker, module = guarded_ocr
    module.write_frame(worker.stdout, {'ok': True, 'pid': 456, 'provider': 'CUDAExecutionProvider', 'text': '识别', 'terms': []})
    worker.stdout.seek(0)
    engine.settings.screen_ocr_idle_unload_sec = 0.1
    assert engine.scan(123, 'editor.exe', '编辑器', (5, 5)) == ('识别', [])
    engine._scan_cpu.assert_not_called()
    assert engine._worker_pid == 456
    timer = engine._idle_timer
    if manual_close:
        engine.close()
    timer.join(2)
    assert engine._worker is None and engine._idle_timer is None
    engine.close()
    worker.terminate.assert_called_once()


def dav_listing(*paths):
    entries = ''.join(f'<d:response><d:href>{path}</d:href></d:response>' for path in paths)
    return f'<d:multistatus xmlns:d="DAV:">{entries}</d:multistatus>'


def test_parse_propfind_children():
    from voice_pc.rime_sync import parse_propfind_children
    xml = dav_listing('/rime/', '/rime/pc_windows/', '/rime/LOCK', '/rime/a.userdb/', '/rime/%2e%2e/',
                      '/rime/%2Fother/', '/rime/android/extra/', '/rime/.hidden/', '/rime/CON/', '/other/xx/')
    assert parse_propfind_children(xml, '/rime/') == [('pc_windows', True)]
    files = dav_listing('http://host/rime/mobile/%E9%9B%BE%20%E5%87%87.userdb.txt',
                        '/rime/mobile/a.userdb/LOCK', '/rime/mobile/sync.yaml', '/rime/mobile/LOCK',
                        '/rime/mobile/%2e%2e%5cunsafe.userdb.txt', '/rime/mobile/dir%2Fbad.userdb.txt',
                        '/rime/mobile/.hidden.userdb.txt', '/rime/mobile/dev:stream.userdb.txt',
                        '/rime/other/test.userdb.txt', '/rime/mobile/snapshot.userdb.txt.bak')
    assert parse_propfind_children(files, '/rime/mobile/') == [('雾 凇.userdb.txt', False)]


@pytest.mark.parametrize('nested', [False, True])
def test_find_weasel_in_configured_directory(tmp_path, nested):
    from voice_pc.rime_sync import find_weasel_deployer
    root = tmp_path / '小狼毫'
    deployer = root / 'weasel-0.18.0' / 'WeaselDeployer.exe'
    deployer.parent.mkdir(parents=True)
    deployer.touch()
    older = root / 'weasel-0.9.0' / deployer.name
    older.parent.mkdir()
    older.touch()
    assert find_weasel_deployer(str(root if nested else deployer.parent)) == deployer


def test_find_weasel_in_registry(tmp_path, monkeypatch):
    winreg = pytest.importorskip('winreg')
    from contextlib import nullcontext
    from voice_pc.rime_sync import find_weasel_deployer
    deployer = tmp_path / 'WeaselDeployer.exe'
    deployer.touch()
    open_key = Mock(side_effect=[PermissionError(), FileNotFoundError(), nullcontext('handle')])
    query = Mock(return_value=(str(tmp_path), winreg.REG_SZ))
    monkeypatch.setattr(winreg, 'OpenKey', open_key)
    monkeypatch.setattr(winreg, 'QueryValueEx', query)
    assert find_weasel_deployer() == deployer
    open_key.assert_called_with(winreg.HKEY_CURRENT_USER, r'Software\Rime\Weasel')
    query.assert_called_once_with('handle', 'WeaselRoot')


def test_sync_rime_snapshots(tmp_path, monkeypatch):
    from voice_pc import rime_sync
    settings = Settings(_env_file=None, rime_sync_dir=str(tmp_path), rime_device_id='pc_windows')
    local = tmp_path / 'pc_windows'
    (local / 'active.userdb').mkdir(parents=True)
    (local / 'active.userdb/LOCK').touch()
    (local / 'installation.yaml').touch()
    (local / 'rime_ice.userdb.txt').write_bytes(b'local')
    deployer = tmp_path / 'WeaselDeployer.exe'
    monkeypatch.setattr(rime_sync, 'find_weasel_deployer', lambda weasel_dir='': deployer)
    run = Mock()
    monkeypatch.setattr(rime_sync.subprocess, 'run', run)
    calls = []
    def respond(request):
        path = request.url.path
        calls.append((request.method, path))
        if request.method == 'MKCOL':
            assert path in ('/rime/', '/rime/pc_windows/')
            return httpx.Response(405 if path == '/rime/' else 201)
        if request.method == 'PUT':
            assert path == '/rime/pc_windows/rime_ice.userdb.txt' and request.content == b'local'
            return httpx.Response(201)
        if request.method == 'PROPFIND':
            assert request.headers['Depth'] == '1'
            listing = {'/rime/': ['/rime/pc_windows/', '/rime/android_phone/', '/rime/.ignore/'],
                       '/rime/android_phone/': ['/rime/android_phone/mobile%20ice.userdb.txt',
                                               '/rime/android_phone/current.userdb/', '/rime/android_phone/LOCK']}
            return httpx.Response(207, text=dav_listing(*listing[path]))
        if request.method == 'GET':
            assert path == '/rime/android_phone/mobile ice.userdb.txt'
            return httpx.Response(200, content=b'peer')
        assert request.method == 'POST' and path == '/v1/hotwords/refresh-rime'
        return httpx.Response(200, json={'rime_terms': ['雾凇拼音']})
    with httpx.Client(base_url='https://test.invalid', transport=httpx.MockTransport(respond)) as client:
        hub = Mock(client=client)
        summary = rime_sync.sync_rime_snapshots(settings, client=client, hub_client=hub)
        assert summary == {'uploaded': ['pc_windows/rime_ice.userdb.txt'],
                           'downloaded': ['android_phone/mobile ice.userdb.txt'], 'weasel_synced': True,
                           'hotwords_refreshed': True, 'hotword_count': 1}
        assert (tmp_path / 'android_phone/mobile ice.userdb.txt').read_bytes() == b'peer'
        assert not list(tmp_path.rglob('*.tmp'))
        assert run.call_count == 2 and run.call_args.args[0] == [str(deployer), '/sync']
        assert [method for method, _ in calls] == ['MKCOL', 'MKCOL', 'PUT', 'PROPFIND', 'PROPFIND', 'GET', 'POST']
        assert rime_sync.sync_rime_snapshots(settings, client=client, hub_client=hub)['downloaded'] == []
        assert run.call_count == 3


def test_rime_failed_replace_keeps_previous_snapshot(tmp_path, monkeypatch):
    from voice_pc import rime_sync
    target = tmp_path / 'rime_ice.userdb.txt'
    target.write_bytes(b'previous')
    monkeypatch.setattr(rime_sync.os, 'replace', Mock(side_effect=PermissionError()))
    with pytest.raises(PermissionError):
        rime_sync.save_snapshot(target, b'new')
    assert target.read_bytes() == b'previous' and not list(tmp_path.glob('*.tmp'))
