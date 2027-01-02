import logging
from threading import Lock, Timer, current_thread
from time import monotonic

from pynput import keyboard, mouse


class Hotkeys:
    def __init__(self, settings, emit):
        self.emit = emit
        self.trigger = {'right_alt': keyboard.Key.alt_r, 'right_ctrl': keyboard.Key.ctrl_r,
                        'f8': keyboard.Key.f8, 'caps_lock': keyboard.Key.caps_lock,
                        'mouse_x2': mouse.Button.x2}[settings.hotkey]
        self.mode = settings.hotkey_mode
        self.min_hold_sec = settings.app.input.min_hold_sec
        self.release_debounce_sec = settings.release_debounce_ms / 1000
        self._lock = Lock()
        self._stop_timer = None
        self._trigger_down = False
        self.started = None
        self.undo = frozenset(settings.undo_hotkey.lower().split('+'))
        self.held = set()
        self.undoing = False
        self.keyboard = keyboard.Listener(
            on_press=lambda key, injected=False: self.press(key),
            on_release=lambda key, injected=False: self.release(key),
            win32_event_filter=self.filter_trigger,
        )
        self.mouse = mouse.Listener(on_click=self.click) if self.trigger == mouse.Button.x2 else None

    def filter_trigger(self, message, data):
        if self.trigger != mouse.Button.x2 and data.vkCode == self.trigger.value.vk:
            handler = self.press if message in (0x100, 0x104) else self.release
            handler(self.trigger, flags=getattr(data, 'flags', 0))
            self.keyboard.suppress_event()

    def name(self, key):
        if key in (keyboard.Key.ctrl_l, keyboard.Key.ctrl_r):
            return 'ctrl'
        if key in (keyboard.Key.alt_l, keyboard.Key.alt_r, keyboard.Key.alt_gr):
            return 'alt'
        if getattr(key, 'vk', None) and 65 <= key.vk <= 90:
            return chr(key.vk).lower()
        return getattr(key, 'name', None) or getattr(key, 'char', '')

    def _held_names(self):
        if self._trigger_down:
            return self.held | {self.name(self.trigger)}
        return self.held

    def _cancel_timer(self):
        if self._stop_timer is not None:
            self._stop_timer.cancel()
            self._stop_timer = None

    def _reset_locked(self):
        self._cancel_timer()
        self.started = None

    def reset(self):
        with self._lock:
            self._reset_locked()

    def cancel(self):
        with self._lock:
            active = self.started is not None
            self._reset_locked()
        if active:
            self.emit('cancel')

    def press(self, key, flags=0):
        action = None
        with self._lock:
            if key == self.trigger:
                if self._trigger_down:
                    return
                self._trigger_down = True
            else:
                name = self.name(key)
                if name in self.held:
                    return
                self.held.add(name)

            if self.undo <= self._held_names():
                self.undoing = True
                if self.started is not None:
                    self._reset_locked()
                    action = 'cancel'
            elif key == keyboard.Key.esc:
                self._reset_locked()
                action = 'cancel'
            elif key == self.trigger and not self.undoing:
                if self._stop_timer is not None:
                    self._cancel_timer()
                    logging.warning('Ignored brief trigger bounce (flags=0x%x)', flags)
                elif self.started is None:
                    self.started = monotonic()
                    action = 'start'
                elif self.mode == 'toggle' and monotonic() - self.started >= self.min_hold_sec:
                    self.started = None
                    action = 'stop'
        if action:
            self.emit(action)

    def _finish_release(self, duration, flags):
        with self._lock:
            # 已取消的定时器仍可能在等待锁，不能让它结束新一轮录音。
            if self._stop_timer is not current_thread() or self.started is None or self._trigger_down:
                return
            self._stop_timer = None
            self.started = None
        self.emit('stop')
        logging.warning('Trigger released after %.2fs (flags=0x%x)', duration, flags)

    def _release_trigger(self, flags):
        if self.started is None or self.mode == 'toggle':
            return None
        duration = monotonic() - self.started
        self._cancel_timer()
        if duration < self.min_hold_sec:
            self.started = None
            return 'cancel'
        if self.release_debounce_sec > 0:
            timer = Timer(self.release_debounce_sec, self._finish_release, args=(duration, flags))
            timer.daemon = True
            self._stop_timer = timer
            timer.start()
            return None
        self.started = None
        logging.warning('Trigger released after %.2fs (flags=0x%x)', duration, flags)
        return 'stop'

    def release(self, key, flags=0):
        action = None
        with self._lock:
            if key == self.trigger:
                if not self._trigger_down:
                    return
                self._trigger_down = False
                action = self._release_trigger(flags)
            else:
                self.held.discard(self.name(key))
            if self.undoing and not self._held_names().intersection(self.undo):
                self.undoing = False
                action = 'undo'
        if action:
            self.emit(action)

    def click(self, x, y, button, pressed, *args):
        if button == self.trigger:
            (self.press if pressed else self.release)(button)

    def start(self):
        self.keyboard.start()
        if self.mouse:
            self.mouse.start()

    def stop(self):
        self.reset()
        self.keyboard.stop()
        if self.mouse:
            self.mouse.stop()
