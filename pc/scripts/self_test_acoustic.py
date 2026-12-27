"""Run physical playback tests, or use --ui-only TEXT for the isolated paste check."""
import argparse
import json
import os
from pathlib import Path
from queue import Queue
import subprocess
import sys
from threading import Thread
from time import perf_counter

import numpy as np
import sounddevice as sd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from voice_pc.asr_engine import OfflineAsrEngine
from voice_pc.asr_server import decode_audio
from voice_pc.audio_capture import AudioCapture
from voice_pc.config import OFFLINE, Settings
from voice_pc.hub_client import HubClient, encode_audio
from voice_pc.live_asr import LiveAsrSession

SENTENCE = '嗯就是明天下午三点不对四点我们开个会讨论一下配置'
CHAT = {'app_name': 'WeChat.exe', 'window_title': '测试群'}
CODE = {'app_name': 'Code.exe', 'window_title': 'voice.py'}


def report(**data):
    print(json.dumps(data, ensure_ascii=False), flush=True)


def synthesize(scratch, sentence):
    script = r'''
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Speech
$voice = [System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    $chinese = $voice.GetInstalledVoices() | Where-Object {$_.Enabled -and $_.VoiceInfo.Culture.Name -eq 'zh-CN'} | Select-Object -First 1
    if ($null -eq $chinese) {exit 2}
    $voice.SelectVoice($chinese.VoiceInfo.Name)
    $voice.SetOutputToWaveFile($env:TEST_WAV)
    $voice.Speak($env:TEST_SENTENCE)
} finally { $voice.Dispose() }
'''
    scratch.mkdir(parents=True, exist_ok=True)
    path = scratch / f'voxime-speech-{os.getpid()}.wav'
    try:
        result = subprocess.run(['pwsh', '-NoProfile', '-Command', script], timeout=20,
                                env={**os.environ, 'TEST_WAV': str(path), 'TEST_SENTENCE': sentence})
        if result.returncode:
            return None
        return decode_audio(path.read_bytes())
    finally:
        path.unlink(missing_ok=True)


def rms(samples):
    return float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))


class Microphone:
    def __init__(self, settings):
        self.frames = Queue()
        self.capture = AudioCapture(settings, self.frames.put, lambda _: None)
        index = self.capture.device if self.capture.device is not None else sd.default.device[0]
        if index < 0:
            raise RuntimeError('No default microphone')
        self.capture.open(index)
        report(microphone=index, defaults=list(sd.default.device))

    def play(self, device, samples):
        with sd.OutputStream(device=device, samplerate=16000, channels=1, dtype='float32') as output:
            output.write(np.ascontiguousarray(samples * 0.75, dtype=np.float32))

    def record(self, speaker, samples):
        self.capture.begin()
        errors = []
        def play_clip():
            try:
                self.play(speaker, samples)
            except Exception as error:
                errors.append(error)
            finally:
                self.frames.put(None)
        player = Thread(target=play_clip, daemon=True)
        player.start()
        try:
            while (chunk := self.frames.get(timeout=3)) is not None:
                yield chunk
            for _ in range(6):
                yield self.frames.get(timeout=2)
        finally:
            self.capture.stop()
            player.join(2)
            while not self.frames.empty():
                self.frames.get_nowait()
        if errors:
            raise errors[0]


def recognize(name, frames, context, offline, hub, settings):
    session = LiveAsrSession(offline.transcribe)
    levels, partials = [], []
    compute = 0.0
    start = perf_counter()
    for chunk in frames:
        levels.append(rms(chunk))
        tick = perf_counter()
        text = session.feed(chunk)
        compute += perf_counter() - tick
        if text:
            partials.append((round(1000 * (perf_counter()-start)), text))
    draft = partials[-1][1] if partials else ''
    tick = perf_counter()
    raw = session.finalize() or draft
    report(case=name, mean_rms=float(np.mean(levels)), peak_rms=max(levels), partial_count=len(partials),
           partials_ms=partials, preview_compute_ms=round(1000*compute), raw=raw,
           provider=offline.provider, tail_ms=round(1000*(perf_counter()-tick)))
    start = perf_counter()
    audio = encode_audio(session.recorded_audio()) if settings.cloud_asr_finalize else None
    if audio:
        response = hub.finalize(raw, '', context, audio=audio)
    else:
        response = hub.finalize(draft, raw, context)
    final = response['text']
    report(case=name, asr_source=response.get('asr_source'), asr_text=response.get('asr_text'),
           audio_bytes=len(audio[1]) if audio else 0, audio_type=audio[2] if audio else None,
           refined=final, llm_status=response['llm_status'], tier=response.get('polish_tier'),
           hub_ms=round(1000*(perf_counter()-start)))
    if name == 'C':
        report(cleaned=any(t in final for t in ('四点', '4点', '4:00', '16:00')) and
               not any(t in final for t in ('嗯', '就是', '不对', '三点', '3点')))
    if response['llm_status'] not in ('ok', 'direct', 'guarded'):
        raise RuntimeError('Hub did not complete refinement')


def acoustic(scratch, only=None, direct=False):
    settings = Settings(pre_roll_ms=400)
    bilingual_path = OFFLINE.parent / 'sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20/test_wavs/0.wav'
    sources = {
        'A': (lambda: decode_audio((OFFLINE / 'test_wavs/zh.wav').read_bytes()), CHAT),
        'B': (lambda: decode_audio(bilingual_path.read_bytes()) if bilingual_path.exists() else None, CODE),
        'C': (lambda: synthesize(scratch, SENTENCE), CHAT),
        'D': (lambda: synthesize(scratch, '好的收到马上处理'), CHAT),
    }
    cases = [(name, load(), context) for name, (load, context) in sources.items() if not only or only == name]
    offline = OfflineAsrEngine(settings.asr_provider)
    hub = HubClient(settings)
    mic = None
    try:
        if direct:
            report(source='direct')
        else:
            speaker = sd.default.device[1]
            if speaker < 0:
                raise RuntimeError('No default speaker')
            mic = Microphone(settings)
            report(selected_speaker=speaker, source='physical')
        for name, samples, context in cases:
            if samples is None:
                report(case=name, skipped='missing sample or Chinese TTS')
                continue
            if direct:
                frames = (samples[i:i+1280] for i in range(0, len(samples), 1280))
            else:
                frames = mic.record(speaker, samples)
            recognize(name, frames, context, offline, hub, settings)
    finally:
        if mic is not None:
            mic.capture.close()
            report(defaults_after=list(sd.default.device))
        hub.close()


def ui_test(refined):
    import win32gui
    from PySide6.QtCore import QTimer, QObject, Signal
    import faulthandler

    class Finished(QObject):
        done = Signal()
    from PySide6.QtWidgets import QApplication, QTextEdit
    from voice_pc.context_reader import read_context
    from voice_pc.injector import Injector, current_clipboard_text, set_temporary, snapshot_clipboard, write_clipboard

    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    finished = Finished()
    finished.done.connect(app.quit)
    previous = win32gui.GetForegroundWindow()
    window = QTextEdit()
    window.setWindowTitle('语音输入 · 临时粘贴测试')
    window.resize(440, 140)
    window.show()
    window.raise_()
    window.activateWindow()
    window.setFocus()
    handle = int(window.winId())
    sentinel = 'KEEP_ORIGINAL_CLIPBOARD_12345'
    result = Queue()

    def work():
        try:
            context = read_context(timeout=1.5)
            report(verified=context.verified, foreground=context.hwnd == handle)
            if not context.verified or context.hwnd != handle or context.password:
                raise RuntimeError('Test window is not the verified foreground target')
            previous_text = current_clipboard_text()
            previous_data = snapshot_clipboard()
            report(stage='clipboard snapshot')
            set_temporary(sentinel)
            try:
                assert current_clipboard_text() == sentinel
                committed = Injector().commit(context, refined, refined)
                restored = current_clipboard_text() == sentinel
            finally:
                report(stage='restoring original')
                if current_clipboard_text() in (sentinel, refined):
                    write_clipboard(previous_data)
            result.put((committed, restored, current_clipboard_text() == previous_text))
        except Exception as error:
            result.put(error)
        finally:
            finished.done.emit()

    worker = Thread(target=work, daemon=True)
    QTimer.singleShot(450, worker.start)
    faulthandler.dump_traceback_later(8)
    QTimer.singleShot(12000, app.quit)
    app.exec()
    faulthandler.cancel_dump_traceback_later()
    inserted = window.toPlainText() == refined
    window.close()
    if previous and win32gui.IsWindow(previous):
        try:
            win32gui.SetForegroundWindow(previous)
        except win32gui.error:
            pass
    outcome = result.get(timeout=2)
    if isinstance(outcome, Exception):
        raise outcome
    committed, restored, original_matches = outcome
    report(committed=committed, text_matches=inserted, sentinel_restored=restored,
           original_text_matches=original_matches)
    assert committed and inserted and restored and original_matches


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--scratch', type=Path)
    parser.add_argument('--ui-only')
    parser.add_argument('--direct', action='store_true', help='Feed samples without speaker or microphone')
    parser.add_argument('--only', choices=['A', 'B', 'C', 'D'])
    args = parser.parse_args()
    if args.ui_only:
        ui_test(args.ui_only)
    elif args.scratch:
        acoustic(args.scratch.resolve(), args.only, args.direct)
    else:
        parser.error('Provide --scratch DIRECTORY or --ui-only TEXT')
