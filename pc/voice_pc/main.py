import logging
import os
import sys
from concurrent.futures import Future, ThreadPoolExecutor
from logging.handlers import RotatingFileHandler
from queue import Empty, Queue
from threading import Event, Lock, Thread
from time import monotonic

import pywintypes
from PySide6.QtCore import QFileSystemWatcher, QObject, QSettings, QTimer, Signal, Slot
from PySide6.QtWidgets import QApplication

from .asr_engine import OfflineAsrEngine
from .asr_server import start_worker
from .audio_capture import AudioCapture
from .clipboard_sync import (ClipboardSync, blocked_app_set, current_sequence_number,
                             read_local_syncable_text, write_local_text)
from .config import ROOT, Settings
from .context_reader import foreground, read_session_context
from .direct_client import DirectClient
from .hotkey import Hotkeys
from .hub_client import HubClient, encode_audio, ensure_hotwords_file, parse_hotwords
from .hud import REFINING_FRAMES, Hud, TrayController
from .injector import Injector
from .live_asr import LiveAsrSession
from .screen_ocr import ScreenOcrEngine
from .weasel_bridge import WeaselBridgeClient

LISTENING_FRAMES = ('·', '•')


def log_snippet(text):
    line = ' '.join(text.split())
    return line[:80] + ('…' if len(line) > 80 else '')


def has_selection(context):
    return bool(context.selected_text.strip(' \t\r\n\u200b\u2060\ufeff\ufffc'))


class Controller(QObject):
    action = Signal(str)
    event = Signal(int, str, object)
    refreshed = Signal(str, list, bool)
    level = Signal(float)
    remote_clipboard = Signal(str)
    clipboard_state = Signal(str, str)

    def __init__(self, app, *, debug=False):
        super().__init__()
        self.debug = debug
        self.settings = Settings()
        self.hotwords_path = ROOT / 'hotwords.txt'
        self._last_synced_terms = None
        self._hotwords_lock = Lock()
        self._watch_hotwords()
        self.prefs = QSettings('VoxIME', 'VoicePC')
        self.hide_native_hud = self._load_hide_hud()
        self.clipboard_sync_enabled = self.prefs.value('clipboard_sync_enabled',
                                                       self.settings.clipboard_sync_enabled, type=bool)
        self.pool = ThreadPoolExecutor(max_workers=4)
        self.hub = HubClient(self.settings)
        self.direct = DirectClient(self.settings)
        self.offline = OfflineAsrEngine(self.settings.asr_provider)
        self.ocr = ScreenOcrEngine(self.settings)
        self.bridge = WeaselBridgeClient(enabled=self.settings.weasel_native_bridge)
        self.bridge.start()
        self.injector = Injector(self.bridge)
        self.inline_timer = QTimer(self)
        self.inline_timer.timeout.connect(self._tick_inline)
        self._reset_native()
        self.hud = Hud()
        self.number = 0
        self.state = 'idle'
        self.queue = Queue()
        self.cancelled = Event()
        self.audio = AudioCapture(self.settings, self.chunk, self.level.emit)
        self.tray = TrayController(lambda: self.refresh(True), self.copy, self.select_mic, app.quit,
                                   hide_hud=self.hide_native_hud, on_toggle_hud=self.set_hide_native_hud,
                                   edit_hotwords=self.edit_hotwords, clipboard_sync=self.clipboard_sync_enabled,
                                   on_toggle_clipboard_sync=self.set_clipboard_sync_enabled)
        self.clipboard_state.connect(self._save_clipboard_state)
        self.clipboard_sync = ClipboardSync(
            self.settings, self.remote_clipboard.emit, debug=self.debug,
            last_etag=self.prefs.value('clipboard_sync_etag', '', type=str) or None,
            last_hash=self.prefs.value('clipboard_sync_hash', '', type=str) or None,
            on_state_change=self.clipboard_state.emit,
        )
        self.clipboard_blocked_apps = blocked_app_set(self.settings)
        self.remote_clipboard.connect(self._apply_remote_clipboard)
        self._last_clipboard_seq = current_sequence_number()
        self.clipboard_timer = QTimer(self, singleShot=True, interval=150)
        self.clipboard_timer.timeout.connect(self._check_local_clipboard)
        QApplication.clipboard().dataChanged.connect(self.clipboard_timer.start)
        self.clipboard_sync.start(enabled=self.clipboard_sync_enabled)
        self.action.connect(self.handle)
        self.event.connect(self.update)
        self.level.connect(self.set_level)
        self.refreshed.connect(self.show_status)
        self.keys = Hotkeys(self.settings, self.action.emit)
        self.server = start_worker(self.offline, self.settings)
        self.keys.start()
        self.select_mic(self.audio.device)
        self.refresh()
        app.aboutToQuit.connect(self.close)
        if self.settings.screen_ocr_enabled:
            self.pool.submit(self.ocr.warmup)

    @Slot(str, str)
    def _save_clipboard_state(self, etag, digest):
        self.prefs.setValue('clipboard_sync_etag', etag)
        self.prefs.setValue('clipboard_sync_hash', digest)

    @Slot(bool)
    def set_clipboard_sync_enabled(self, enabled):
        self.clipboard_sync_enabled = enabled
        self.prefs.setValue('clipboard_sync_enabled', enabled)
        self.clipboard_timer.stop()
        self._last_clipboard_seq = current_sequence_number()
        self.clipboard_sync.set_enabled(enabled)

    @Slot()
    def _check_local_clipboard(self):
        if not self.clipboard_sync_enabled or not self.clipboard_sync.configured:
            return
        if current_sequence_number() == self._last_clipboard_seq:
            return
        seq, text = read_local_syncable_text(self.clipboard_blocked_apps, self.settings.clipboard_sync_max_chars)
        self._last_clipboard_seq = seq
        if text is not None:
            self.clipboard_sync.enqueue_upload(text)

    @Slot(str)
    def _apply_remote_clipboard(self, text):
        if not self.clipboard_sync_enabled or current_sequence_number() != self._last_clipboard_seq:
            return
        try:
            self._last_clipboard_seq = write_local_text(text)
        except (pywintypes.error, ValueError, TypeError) as error:
            if self.debug:
                logging.info('[剪贴板] 写入失败 (%s)', type(error).__name__)

    def _load_hide_hud(self):
        return self.prefs.value('hide_native_hud', self.settings.hide_native_hud, type=bool)

    @Slot(bool)
    def set_hide_native_hud(self, hidden):
        self.hide_native_hud = hidden
        self.prefs.setValue('hide_native_hud', hidden)
        if not self.native_target:
            return
        if hidden:
            self.hud.hide()
            if self.state == 'recording':
                self._start_inline_indicator()
        else:
            if self.native_inline and self.state == 'recording':
                self.inline_timer.stop()
                if self.native_draft:
                    if not self._push_inline_preedit(self.native_draft):
                        return
                elif not self._clear_preedit():
                    return
            self._show_session_hud()

    def _show_session_hud(self):
        if not self.hud.isVisible():
            self.hud.show_at(self.hud_position)
        else:
            self.hud.position_near(self.hud_position)
        self.hud.refining = self.state == 'refining'
        self.hud.set_inline_mode(self.native_inline)
        self.hud.badge.setText(self.hud_badge)
        if not self.native_inline and self.native_draft:
            self.hud.preview(self.native_draft)

    @Slot(float)
    def set_level(self, rms):
        if self.state == 'recording':
            self.hud.level.setValue(min(100, int(rms * 550)))
            self.tray.set_level(rms)

    def select_mic(self, device):
        if self.state != 'idle':
            return
        try:
            self.audio.open(device)
        except Exception as error:
            self.tray.set_health('mic', 'error')
            self.tray.showMessage('麦克风不可用，请从托盘重新选择', str(error))
        else:
            self.tray.set_health('mic', None)

    def copy(self, refined):
        text = self.injector.last_refined_text if refined else self.injector.last_raw_text
        if text:
            QApplication.clipboard().setText(text)

    def _watch_hotwords(self):
        self.hotwords_timer = QTimer(self, singleShot=True, interval=350)
        self.hotwords_timer.timeout.connect(self._sync_hotwords_from_disk)
        self.hotwords_watcher = QFileSystemWatcher(self)
        self.hotwords_watcher.fileChanged.connect(self._schedule_hotwords_sync)
        self.hotwords_watcher.directoryChanged.connect(self._schedule_hotwords_sync)
        # 部分编辑器用临时文件替换原文件，替换后需要重新监听。
        self.hotwords_watcher.addPath(str(self.hotwords_path.parent))
        self._watch_hotwords_file()

    def _watch_hotwords_file(self):
        path = str(self.hotwords_path)
        if self.hotwords_path.is_file() and path not in self.hotwords_watcher.files():
            self.hotwords_watcher.addPath(path)

    def _voice_route(self):
        route = getattr(self.settings, 'voice_route', 'auto')
        return route if route in ('hub', 'local', 'direct') else 'auto'

    def _hub_configured(self):
        return bool(getattr(self.hub, 'configured', True))

    def _direct_client(self):
        return getattr(self, 'direct', None)

    def _uses_hub(self):
        route = self._voice_route()
        return route == 'hub' or (route == 'auto' and self._hub_configured())

    def _finalize_voice(self, draft, raw, context, audio):
        route = self._voice_route()
        direct = self._direct_client()
        if self._uses_hub():
            result = (self.hub.finalize(raw or draft, '', context, audio=audio) if audio
                      else self.hub.finalize(draft, raw, context))
            if (route == 'hub' or result.get('llm_status') != 'offline'
                    or not direct or not direct.configured):
                return result
        if route != 'local' and direct and direct.configured:
            return direct.finalize(draft, raw, context, audio=audio, hotwords=self._read_hotwords() or [])
        return {'text': raw, 'asr_text': raw, 'asr_source': 'local_offline',
                'llm_status': 'skipped', 'polish_tier': 'raw', 'route_used': 'local'}

    @Slot()
    def edit_hotwords(self):
        try:
            if not self.hotwords_path.exists():
                vocabulary = self.hub.get_vocabulary() if self._uses_hub() else {'manual_terms': []}
                if not vocabulary or not isinstance(vocabulary.get('manual_terms'), list):
                    self.tray.showMessage('编辑常用词', '无法连接中枢，请连接后再试')
                    return
                initial = [term for term in vocabulary['manual_terms'] if isinstance(term, str)]
                ensure_hotwords_file(self.hotwords_path, initial)
                self._last_synced_terms = parse_hotwords('\n'.join(initial))
            self._watch_hotwords_file()
            os.startfile(str(self.hotwords_path))
        except (OSError, UnicodeError):
            self.tray.showMessage('编辑常用词', '无法打开常用词文件，请检查权限和默认文本编辑器')

    def _schedule_hotwords_sync(self):
        self._watch_hotwords_file()
        self.hotwords_timer.start()

    def _read_hotwords(self):
        try:
            return parse_hotwords(self.hotwords_path.read_text(encoding='utf-8-sig'))
        except FileNotFoundError:
            return None
        except (OSError, UnicodeError) as error:
            if self.debug:
                logging.info('[中枢] 常用词读取失败 (%s)', type(error).__name__)
            return None

    def _sync_hotwords_from_disk(self):
        self._watch_hotwords_file()
        terms = self._read_hotwords()
        if terms is not None and terms != self._last_synced_terms:
            self.refresh(False)

    def refresh(self, reload=False):
        def fetch():
            with self._hotwords_lock:
                terms = self._read_hotwords()
                if not self._uses_hub():
                    self._last_synced_terms = terms
                    direct = self._direct_client()
                    services = []
                    if self._voice_route() != 'local' and direct:
                        if self.settings.cloud_asr_finalize and direct.asr_configured:
                            services.append('云端精转')
                        if direct.llm_configured:
                            services.append('AI 校对')
                    mode = '直连' + ' + '.join(services) if services else '本地离线'
                    if terms:
                        mode += f' · 词库 {len(terms)}'
                    self.refreshed.emit(f'{self.settings.hotkey} · {self.offline.provider.upper()} · {mode}', [], False)
                    return
                if terms is not None and (reload or terms != self._last_synced_terms):
                    if self.hub.update_manual_terms(terms) is not None:
                        self._last_synced_terms = terms
                    elif self.debug:
                        logging.info('[中枢] 常用词上传失败，下次刷新重试')
            status = self.hub.health()
            words = self.hub.hotwords(reload)
            services = []
            if self.settings.cloud_asr_finalize and status.get('asr_configured'):
                services.append('云端精转')
            if status.get('llm_configured'):
                services.append('AI 校对')
            mode = ' + '.join(services) or '本地复识'
            if words is None or status.get('status') == 'offline':
                mode = '中枢不可用'
                direct = self._direct_client()
                if self._voice_route() == 'auto' and direct and direct.configured:
                    mode += ' · 直连备用'
            hub_degraded = words is None or status.get('status') == 'offline' or not services
            if self.debug:
                logging.info('[中枢] %s | 词库=%s', mode, len(words) if words is not None else '不可用')
            if words is not None:
                mode += f' · 词库 {len(words)}'
            self.refreshed.emit(f'{self.settings.hotkey} · {self.offline.provider.upper()} · {mode}',
                                self.hub.history(), hub_degraded)
        self.pool.submit(fetch)

    @Slot(str, list, bool)
    def show_status(self, status, history, degraded=False):
        self.tray.set_health('hub', 'degraded' if degraded else None)
        self.tray.set_status(status)
        self.tray.set_history(history)

    def chunk(self, samples):
        self.queue.put(samples)

    @Slot(str)
    def handle(self, command):
        if command == 'start' and self.state == 'idle':
            if not self.audio.stream or not self.audio.stream.active:
                self.tray.set_health('mic', 'error')
                self.tray.showMessage('语音输入', '请先从托盘选择可用麦克风')
                return
            self._reset_native()
            self.number += 1
            self.state = 'recording'
            self.tray.set_health('mic', None)
            self.tray.set_activity(self.state)
            self.queue = Queue()
            self.cancelled = Event()
            target = foreground()
            floor_db = self.audio.noise_floor_db()
            floor_db = float(floor_db) if isinstance(floor_db, (int, float)) else None
            self.tray.set_noise_floor(10 ** (floor_db / 20) if floor_db is not None else 0.0)
            self.audio.begin()
            self.hud_position = target.position
            self.hud_badge = '听写'
            if self.hide_native_hud:
                self.hud.hide()
                self.hud.badge.setText(self.hud_badge)
                self.hud.position_near(self.hud_position)
            else:
                self.hud.show_at(self.hud_position)
            self.pool.submit(self.recognize, self.number, self.queue, self.cancelled, target, floor_db)
        elif command == 'stop' and self.state == 'recording':
            self.state = 'refining'
            self.audio.stop()
            self.queue.put(None)
            self.hud.refining = True
            self.tray.set_activity(self.state)
            self._start_inline_indicator()
        elif command == 'cancel' and self.state != 'idle':
            self.finish()
        elif command == 'undo' and self.state == 'idle':
            try:
                if not self.injector.replace_last_with_raw():
                    self.copy(False)
                    if self.injector.last_raw_text:
                        self.tray.showMessage('无法安全替换', '已复制上次原稿')
            except Exception:
                self.tray.flash('error')
                self.tray.showMessage('恢复失败', '可从托盘复制原稿')

    def recognize(self, number, queue, cancelled, target, floor_db=None):
        hwnd = target.hwnd

        def notify(kind, payload):
            if not cancelled.is_set():
                if kind == 'error' and self.debug:
                    logging.info('[听写] %s', payload)
                self.event.emit(number, kind, payload)

        def scan_screen():
            start = monotonic()
            text, terms = self.ocr.scan(context.hwnd, context.app_name, context.window_title, context.position)
            reason = self.ocr.last_scan_reason
            if not isinstance(reason, str) or not reason:
                reason = '无字'
            detail = f'{len(text)}字' if text else reason
            return text, terms, f'{(monotonic() - start) * 1000:.0f}ms({detail})'

        try:
            context = read_session_context(hwnd, bridge=self.bridge, cancelled=cancelled)
            if cancelled.is_set():
                return
            if (context.password or not context.verified or hwnd != context.hwnd or
                    (target.focus and target.focus != context.focus)):
                notify('error', '密码框或无法确认焦点，已取消听写')
                return
            notify('context', context)
            ocr_future = self.pool.submit(scan_screen) if self.settings.screen_ocr_enabled else None
            session = LiveAsrSession(self.offline.transcribe, periodic_sec=0.6, initial_floor_db=floor_db)
            stopping = Event()
            finished = Event()
            cloud_ready = Event()
            preview_stage = 0
            preview_due = Event()
            preview_lock = Lock()
            draft = ''
            preview_thread = None

            def emit_preview(text, *, stage=1):
                nonlocal draft, preview_stage
                with preview_lock:
                    if not text or finished.is_set() or cancelled.is_set() or stage < preview_stage:
                        return
                    if stage == 1 and cloud_ready.is_set():
                        return
                    # 即使两份文字相同，也要阻止迟到的本地结果覆盖云端稿。
                    preview_stage = stage
                    if text != draft:
                        draft = text
                        notify('preview', text)

            def stop_local():
                return cancelled.is_set() or cloud_ready.is_set()

            def run_live_preview():
                while not stop_local() and not stopping.is_set():
                    if not preview_due.wait(0.2):
                        continue
                    preview_due.clear()
                    while not stop_local() and not stopping.is_set() and session.should_preview():
                        try:
                            text = session.recognize_latest_preview(should_abort=stop_local)
                        except Exception:
                            logging.exception('Local live preview failed')
                            return
                        if text:
                            emit_preview(text)

            try:
                while not cancelled.is_set():
                    batch = [queue.get()]
                    while batch[-1] is not None:
                        try:
                            batch.append(queue.get_nowait())
                        except Empty:
                            break
                    stop_seen = batch[-1] is None
                    chunks = batch[:-1] if stop_seen else batch
                    should_preview = False
                    for part in chunks:
                        if session.total_samples + len(part) > 120 * 16000:
                            notify('error', '单次听写限时两分钟，请分段录入')
                            return
                        should_preview |= session.append(part)
                    if stop_seen:
                        break
                    if should_preview:
                        if preview_thread is None:
                            preview_thread = Thread(target=run_live_preview, name='LocalLivePreview', daemon=True)
                            preview_thread.start()
                        preview_due.set()
            finally:
                released_at = monotonic()
                stopping.set()
                preview_due.set()
            if cancelled.is_set():
                return
            if not session.total_samples:
                notify('error', '未检测到录音')
                return
            if not session.speech_started():
                notify('error', '未检测到说话')
                return

            def finalize_local():
                if stop_local():
                    return draft
                # 仅本地收尾等待上一帧发出，避免旧预览盖住完整尾句。
                if preview_thread is not None:
                    preview_thread.join()
                if stop_local():
                    return draft
                text = session.finalize(should_abort=stop_local) or draft
                emit_preview(text)
                return text

            def start_local_finalize():
                future = Future()

                def complete_tail():
                    try:
                        text = finalize_local()
                    except Exception:
                        logging.exception('Local preview failed')
                        text = draft
                    future.set_result(text)

                Thread(target=complete_tail, name='LocalFinalizePreview', daemon=True).start()
                return future


            direct = self._direct_client()
            send_audio = self.settings.cloud_asr_finalize and (self._uses_hub() or (
                self._voice_route() != 'local' and direct and direct.asr_configured))
            if send_audio:
                recorded = session.recorded_audio()
                local_future = start_local_finalize()
                audio = encode_audio(recorded)
                with preview_lock:
                    raw = draft
            else:
                local_future = None
                audio = None
                raw = finalize_local()
            if cancelled.is_set():
                return
            if not raw and not audio:
                notify('error', '没听清，请再说一次')
                return
            payload = context.payload()
            screen_text, screen_terms, ocr_summary = '', [], '关闭'

            def collect_ocr(timeout):
                nonlocal ocr_future, screen_text, screen_terms, ocr_summary
                if ocr_future is None:
                    return
                capture, ocr_future = ocr_future, None
                try:
                    screen_text, screen_terms, ocr_summary = capture.result(timeout=timeout)
                except TimeoutError:
                    capture.cancel()
                    ocr_summary = '超时(>350ms)'
                except Exception as error:
                    ocr_summary = f'失败({type(error).__name__})'
                if screen_text:
                    payload['screen_context'] = screen_text
                if screen_terms:
                    payload['screen_terms'] = screen_terms

            start = monotonic()
            if audio and not self._uses_hub() and self._voice_route() != 'local' and direct and direct.asr_configured:
                if ocr_future is not None and ocr_future.done():
                    collect_ocr(0)
                hotwords = self._read_hotwords() or []
                asr_terms = list(dict.fromkeys([*screen_terms, *hotwords]))
                asr_text, asr_source = direct.transcribe(audio, asr_terms)
                if cancelled.is_set():
                    return
                mode = 'rewrite' if has_selection(context) else 'dictation'
                if asr_text:
                    cloud_ready.set()
                    if mode == 'dictation' and direct.will_refine(asr_text, mode, payload):
                        emit_preview(asr_text, stage=2)
                else:
                    asr_text = local_future.result() or raw
                if cancelled.is_set():
                    return
                if not asr_text:
                    notify('error', '没听清，请再说一次')
                    return
                collect_ocr(max(0.0, 0.35 - (monotonic() - released_at)))
                if cancelled.is_set():
                    return
                text, status, tier = direct.refine(asr_text, mode, payload, hotwords)
                result = {'text': text, 'asr_text': asr_text, 'asr_source': asr_source, 'llm_status': status,
                          'polish_tier': tier, 'route_used': 'direct', 'mode': mode}
            else:
                collect_ocr(0.35)
                if cancelled.is_set():
                    return
                submitted_draft = raw if audio else draft
                result = self._finalize_voice(submitted_draft, '' if audio else raw, payload, audio)
                rewrite_failed = has_selection(context) and result.get('llm_status') == 'fallback'
                if local_future is not None and (
                        (not result.get('text') and not rewrite_failed)
                        or result.get('asr_source') in ('local_offline', 'draft_fallback')
                        or result.get('llm_status') == 'offline'):
                    raw = local_future.result() or submitted_draft
                    if cancelled.is_set():
                        return
                    if raw != submitted_draft:
                        if result.get('route_used') == 'local' or (
                                result.get('llm_status') == 'offline' and result.get('route_used') != 'direct'):
                            result = {**result, 'text': raw, 'asr_text': raw}
                        elif raw:
                            result = self._finalize_voice(submitted_draft, raw, payload, None)
            with preview_lock:
                finished.set()
            if not result.get('text') and not (has_selection(context) and result.get('llm_status') == 'fallback'):
                notify('error', '没听清，请再说一次')
                return
            undo_raw = result.get('asr_text') or (
                local_future.result() if local_future is not None and local_future.done() else raw)
            if self.debug and not cancelled.is_set():
                mode = ('原生' if context.native_bridge else '') + ('改写' if has_selection(context) else '听写')
                floor = f'{floor_db:.0f}dB' if floor_db is not None else '未知'
                logging.info(
                    '[听写] %s(%s) 录音=%.1fs 底噪=%s | OCR=%s 词=%r | %s=%r -> %s/%s=%r | 精校=%.0fms',
                    log_snippet(context.app_name), mode, session.total_samples / 16000, floor, ocr_summary,
                    screen_terms[:8], result.get('asr_source', '未知'), log_snippet(undo_raw),
                    result.get('polish_tier', '-'), result.get('llm_status', '-'), log_snippet(result['text']),
                    (monotonic() - start) * 1000)
            notify('done', (context, undo_raw, result))
        except Exception:
            logging.exception('Recognition failed')
            notify('error', '识别失败，请检查麦克风或模型')

    def _reset_native(self):
        self.inline_timer.stop()
        self.native_target = None
        self.native_inline = False
        self.native_preedit_used = False
        self.native_draft = ''
        self.inline_phase = 0

    def _cancel_native(self):
        self.inline_timer.stop()
        if self.native_target and self.native_preedit_used:
            self.bridge.cancel(self.native_target)
        self._reset_native()

    def _clear_preedit(self):
        self.inline_timer.stop()
        if self.native_preedit_used:
            reply = self.bridge.cancel(self.native_target)
            self.native_preedit_used = False
            if not reply.ok or reply.data.get('pending'):
                self.finish('无法确认预览已清除，请检查输入位置')
                return False
        return True

    def _inline_frames(self):
        if not self.native_inline or not self.native_target:
            return ()
        if self.state == 'refining':
            return REFINING_FRAMES
        if self.state == 'recording' and self.hide_native_hud:
            return LISTENING_FRAMES
        return ()

    def _inline_text(self):
        frames = self._inline_frames()
        return self.native_draft + (frames[self.inline_phase % len(frames)] if frames else '')

    def _start_inline_indicator(self):
        if not self._inline_frames():
            return
        self.inline_phase = 0
        if self._push_inline_preedit(self._inline_text()):
            self.inline_timer.start(120 if self.state == 'refining' else 450)

    def _tick_inline(self):
        if not self.inline_timer.isActive() or not self._inline_frames():
            self.inline_timer.stop()
            return
        self.inline_phase += 1
        self._push_inline_preedit(self._inline_text())

    def _push_inline_preedit(self, text):
        reply = self.bridge.update_preedit(self.native_target, text)
        if reply.ok or reply.ambiguous:
            self.native_preedit_used = True
            return True
        self.inline_timer.stop()
        if reply.error == 'composition_terminated':
            self._reset_native()
            self.finish('输入状态被应用中断，请检查输入位置')
        elif reply.error == 'password' or reply.data.get('password'):
            self.finish('检测到密码框，已取消听写')
        elif reply.error in ('context_changed', 'no_focus'):
            self.finish('输入位置已变化，已取消听写')
        elif self._clear_preedit():
            self.native_target = None
            self.native_inline = False
            self.hud_badge = '听写 · ' + self.hud_app_name
            self._show_session_hud()
        return False

    def _preview(self, text):
        if self.native_target:
            self.native_draft = text
            if self.native_inline:
                self._push_inline_preedit(self._inline_text())
                return
            if self.hide_native_hud:
                return
        self.hud.preview(text)

    def finish(self, message='', *, tone=None):
        self._cancel_native()
        self.keys.reset()
        self.cancelled.set()
        self.audio.stop()
        self.queue.put(None)
        self.state = 'idle'
        if message:
            self.tray.flash('error')
        elif tone:
            self.tray.flash(tone, 3000)
        self.tray.set_activity(self.state)
        self.number += 1
        if message:
            self.hud.message(message)
        else:
            self.hud.hide()

    @Slot(int, str, object)
    def update(self, number, kind, payload):
        if number != self.number:
            return
        if kind == 'context':
            rewrite = has_selection(payload)
            badge = '改写' if rewrite else '听写'
            if payload.native_bridge and payload.bridge_target:
                self.native_target = payload.bridge_target
                self.native_inline = not rewrite
                badge = '原生改写' if rewrite else '原生'
            self.hud_position = payload.position
            self.hud_app_name = payload.app_name[:20]
            self.hud_badge = badge + ' · ' + self.hud_app_name
            if self.hide_native_hud and self.native_target:
                self.hud.hide()
                self.hud.badge.setText(self.hud_badge)
                self.hud.position_near(self.hud_position)
            else:
                self._show_session_hud()
            self._start_inline_indicator()
        elif kind == 'preview':
            self._preview(payload)
        elif kind == 'error':
            self.finish(payload)
        elif kind == 'done':
            context, raw, result = payload
            self.refresh()
            if has_selection(context) and result['llm_status'] != 'ok':
                self.injector.last_raw_text = raw
                self.injector.last_refined_text = ''
                self.injector.after = self.injector.native_undo = None
                self.finish('改写不可用，已保留选区。可从托盘复制原稿')
                return
            try:
                preedit_used = self.native_preedit_used
                self._reset_native()
                if self.injector.commit(context, raw, result['text'], native_preedit_used=preedit_used):
                    settings = getattr(self, 'settings', None)
                    local_fallback = (settings and settings.cloud_asr_finalize and result.get('route_used') != 'local' and
                                      result.get('asr_source') in ('local_offline', 'pc', 'draft_fallback'))
                    degraded = result.get('llm_status') not in (None, 'ok', 'direct', 'skipped') or local_fallback
                    self.finish(tone='degraded' if degraded else None)
                else:
                    self.finish('输入位置已变化，定稿可从托盘复制')
            except Exception:
                logging.exception('Commit failed')
                self.finish('上屏失败，定稿可从托盘复制')

    def close(self):
        if timer := getattr(self, 'clipboard_timer', None):
            timer.stop()
        self.clipboard_sync_enabled = False
        if sync := getattr(self, 'clipboard_sync', None):
            sync.stop()
        self.number += 1
        self.keys.stop()
        self.cancelled.set()
        self._cancel_native()
        self.bridge.close()
        self.audio.close()
        self.queue.put(None)
        self.server.should_exit = True
        self.ocr.close()
        self.tray.hide()
        self.pool.shutdown(wait=False, cancel_futures=True)
        for client in (getattr(self, 'hub', None), self._direct_client()):
            if client is not None:
                client.close()


def configure_logging(debug: bool):
    log_dir = ROOT / 'logs'
    log_dir.mkdir(parents=True, exist_ok=True)
    handlers = [RotatingFileHandler(log_dir / 'voice_pc.log', maxBytes=1_000_000,
                                    backupCount=2, encoding='utf-8')]
    if debug and sys.stderr is not None:
        handlers.append(logging.StreamHandler(sys.stderr))
    logging.basicConfig(level=logging.INFO if debug else logging.WARNING, handlers=handlers,
                        format='%(asctime)s %(levelname)s %(message)s',
                        datefmt='%Y-%m-%d %H:%M:%S', force=True)
    for name in ('httpx', 'httpcore'):
        logging.getLogger(name).setLevel(logging.WARNING)


def main():
    debug = '--debug' in sys.argv[1:] or os.environ.get('VOICE_DEBUG', '').lower() in ('1', 'true', 'yes')
    configure_logging(debug)
    try:
        app = QApplication(sys.argv)
        app.setQuitOnLastWindowClosed(False)
        controller = Controller(app, debug=debug)
        return app.exec()
    except Exception:
        logging.exception('Voice client failed')
        return 1


if __name__ == '__main__':
    sys.exit(main())
