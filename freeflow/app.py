"""FreeFlow application: wires hotkeys, recording, muting, transcription, injection and the UI.

Threads
  main        tkinter (overlay + settings window)      <- self.ui(fn, ...) queue
  kbd-hook    low-level keyboard hook                  -> self._ctrl_q
  tray        pystray                                  -> self._ctrl_q / self.ui
  controller  recording state machine + audio muting   -> self._job_q
  worker      transcription -> clean-up -> injection
"""
from __future__ import annotations

import logging
import os
import queue
import re
from datetime import datetime, timedelta
import subprocess
import sys
import threading
import time
import tkinter as tk
from dataclasses import dataclass
from typing import Optional

import numpy as np

from . import APP_NAME, APP_VERSION
from . import audioctl, autostart, focus, sounds, updater
from .config import DATA_DIR, LAST_RECORDING_PATH, Config
from .history import History
from .hotkeys import HotkeyManager, pretty_combo
from . import gamevocab, selfcorrect
from .inject import inject_game_chat, inject_text, press_enter, send_backspaces, send_undo, wait_modifiers_released
from .learning import Learner, sentence_similarity, splice_correction, split_correction, words as text_words
from .editwatch import EditWatcher
from . import context as wincontext
from .postprocess import capitalize_first
from .llm import (LocalLLM, PolishError, PolishSlow, PolishUnreachable, app_kind, describe_app, polish,
                  resolve_mode, style_for, worth_polishing)
from .postprocess import (apply_snippets, chat_style, clean_transcript, finalize_for_injection, is_scratch_command,
                          normalize_spaces, split_press_enter)
from .stats import Stats
from .recorder import SAMPLE_RATE, Recorder, save_wav
# the UI modules are imported here, not when first used: the packaged FreeFlow's loader falls back to its
# built-in code only when importing this module fails, so an update must fail HERE if one of them would
from .overlay import Overlay
from .settings_ui import SettingsWindow
from .tray import Tray, ensure_icon_file
from .transcribe import EngineError, create_engine, engine_signature
from .util import acquire_single_instance, foreground_window_info, message_box, setup_logging, window_info

log = logging.getLogger(__name__)
# a hotkey press older than this when it reaches the controller is not acted on (we were stuck)
STALE_PRESS_S = 2.0
# the last text box is used for a window without one only if it was dictated into this recently
LAST_TARGET_MAX_AGE_S = 15 * 60
# a spoken "correction ..." refers to the previous dictation only within this time
CORRECTION_MAX_AGE_S = 10 * 60


@dataclass
class Job:
    audio: np.ndarray
    duration: float
    rms: float
    app_exe: str
    app_title: str
    handsfree: bool
    target: Optional[dict] = None


class App:
    def __init__(self):
        setup_logging(debug="--debug" in sys.argv)   # first: loading config and learned rules logs too
        self.cfg = Config()
        self.history = History(max_entries=int(self.cfg.get("history_max") or 1000))
        self.stats = Stats(history=self.history)
        self.recorder = Recorder()
        self.output_muter = audioctl.OutputMuter()
        self.mic_muter = audioctl.MicSessionMuter()
        self.local_llm = LocalLLM(self.cfg)
        self._last_polish_warning = 0.0
        self._last_llm_check = time.monotonic()
        self.state = "idle"            # idle | recording
        self.handsfree = False
        self.enabled = True
        self.pending = 0               # transcription jobs in flight
        self._pending_lock = threading.Lock()
        self._rec_started = 0.0
        self._target: dict = {"hwnd": 0, "exe": "", "title": "", "redirected": False, "editable": None}
        self._last_target: Optional[dict] = None   # last window we inserted text into (a real text box)
        self._last_foreign_fg = 0                   # last foreground window that was not ours
        self._ctrl_q: "queue.Queue[tuple]" = queue.Queue()
        self._job_q: "queue.Queue[Job]" = queue.Queue()
        self._ui_q: "queue.Queue[tuple]" = queue.Queue()
        self._stop = threading.Event()
        self.engine = None
        self._engine_sig = None
        self._provisional = False      # recording started on a press that may still turn out to be a tap
        self._press_t = 0.0            # time.monotonic() of the key press that started the recording
        self._unmute_timer: Optional[threading.Timer] = None
        self.update_status = ""
        self._just_updated = 0
        self.hotkeys = HotkeyManager(
            on_activate=lambda kind, t: self._ctrl_q.put(("activate", kind, t)),
            on_deactivate=lambda t: self._ctrl_q.put(("deactivate", t)),
            on_cancel=lambda: self._ctrl_q.put(("cancel",)),
            on_other_key=lambda vk: self._ctrl_q.put(("other", vk)),
            is_recording=lambda: self.state == "recording" and not self._provisional,
        )
        self.root: Optional[tk.Tk] = None
        self.overlay = None
        self._followed = 0            # window whose monitor shows the indicator
        self.learner = Learner(DATA_DIR)
        self._last_dictation: Optional[dict] = None   # what was inserted last (for corrections)
        self.editwatch = EditWatcher(self._on_typed_edit, lambda: self.hotkeys.presses)
        self.hotkeys.on_key_down = self._key_observed
        self.hotkeys.on_extra = lambda name: threading.Thread(target=self._extra_hotkey, args=(name,),
                                                              name="shortcut", daemon=True).start()
        self._last_key_t = 0.0            # monotonic time of the last real key press (any app)
        self._last_dictation_t = 0.0      # monotonic time of the last recording start / stop
        self._restart_pending = 0         # revision of a downloaded update waiting for a quiet moment
        self._llm_retries = 0             # Ollama not up yet: how often set-up has been retried
        self._last_restart_check = 0.0
        self.tray = None
        self.settings_win = None

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------
    def run(self):
        setup_logging(debug="--debug" in sys.argv)
        if not acquire_single_instance():
            message_box("FreeFlow is already running. Look for its icon in the system tray.")
            return
        import freeflow as _pkg
        code_dir = os.path.dirname(os.path.dirname(os.path.abspath(_pkg.__file__)))
        origin = "update folder" if os.path.basename(code_dir).lower() == "update" else (
            "bundled" if getattr(sys, "frozen", False) else "source")
        log.info("%s %s starting (python %s, code r%s from %s)", APP_NAME, APP_VERSION, sys.version.split()[0],
                 getattr(_pkg, "CODE_REVISION", 0), origin)


        _set_dpi_awareness()
        previous_fg = focus.user32.GetForegroundWindow()
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title(APP_NAME)
        try:
            import sv_ttk
            sv_ttk.set_theme("dark")
        except Exception as e:
            log.debug("sv_ttk unavailable: %s", e)
        ensure_icon_file(autostart.icon_path())
        try:
            self.root.iconbitmap(default=autostart.icon_path())     # default: every window of the app
        except Exception:
            pass

        self.overlay = Overlay(self.root, lambda: self.recorder.level, self.cfg.get("overlay_position", "bottom"),
                               mode=self._overlay_mode(),
                               on_click=lambda: self.request("toggle_handsfree"),
                               on_right_click=lambda: self.ui(self.open_settings))
        self.root.update_idletasks()
        self._release_startup_focus(previous_fg)
        self.root.after(300, lambda: self._release_startup_focus(previous_fg))
        self.tray = Tray(self)
        self.tray.run()

        self._apply_hotkey()
        if not self.hotkeys.start():
            message_box("FreeFlow could not install its keyboard hook, so the hotkey will not work.\n"
                        "Try restarting the app.", flags=0x30)

        threading.Thread(target=self._controller_loop, name="controller", daemon=True).start()
        threading.Thread(target=self._worker_loop, name="worker", daemon=True).start()
        focus.warm_up()
        if self.cfg.get("game_vocab", True):
            gamevocab.load_cached_champions(DATA_DIR)
            gamevocab.refresh_champions(DATA_DIR)
        self._load_engine()
        self._setup_local_llm()
        self.root.after(30, self._pump_ui)
        self.root.protocol("WM_DELETE_WINDOW", self.quit)

        first_run = not self.cfg.get("first_run_done")
        if first_run:
            self.cfg["first_run_done"] = True
            self.cfg.save()
            self.root.after(600, self.open_settings)
        sounds.set_volume(self.cfg.get("sound_volume", 0.22))
        self.root.after(1500, lambda: self.tray.notify(self.usage_hint(), "FreeFlow is running"))
        self.root.after(4000, self._warn_about_wispr_flow)
        if getattr(self, "_just_updated", 0):
            self.root.after(2500, lambda: self.tray.notify(
                f"FreeFlow was updated to revision {self._just_updated}.", "FreeFlow update"))
        if self.cfg.get("auto_update", True) and updater.is_frozen():
            self.root.after(20000, lambda: self.check_for_updates(auto=True))
            self._update_timer = self.root.after(self._next_update_delay_ms(), self._daily_update_check)
        try:
            self.root.mainloop()
        finally:
            self.shutdown()

    def _overlay_mode(self) -> str:
        if not self.cfg.get("overlay", True):
            return "popup"        # never shown at all (show() is only called when overlay is on)
        return self.cfg.get("overlay_mode", "island")

    def _own_window(self, hwnd: int) -> bool:
        """Is this one of our invisible windows (hidden root, indicator)?  The settings window does not count."""
        if not hwnd:
            return False
        pid = focus.wt.DWORD(0)
        focus.user32.GetWindowThreadProcessId(hwnd, focus.ctypes.byref(pid))
        if pid.value != os.getpid():
            return False
        try:
            if self.settings_win is not None and self.settings_win.winfo_exists():
                root_hwnd = focus.user32.GetAncestor(self.settings_win.winfo_id(), 2)
                if hwnd == root_hwnd:
                    return False
        except Exception:
            pass
        return True

    def _release_startup_focus(self, previous_fg: int):
        """Starting up must not leave one of our hidden windows as the foreground window."""
        try:
            fg = focus.user32.GetForegroundWindow()
            if fg and self._own_window(fg) and previous_fg and previous_fg != fg and focus.window_exists(previous_fg):
                focus.user32.SetForegroundWindow(previous_fg)
                log.info("Gave the foreground back to the previous window after start-up")
        except Exception as e:
            log.debug("release startup focus failed: %s", e)

    def hotkey_label(self) -> str:
        return pretty_combo(self.cfg.get("hotkey", "ctrl+win"), self.cfg.get("hotkey_gesture", "hold"))

    def usage_hint(self) -> str:
        keys = pretty_combo(self.cfg.get("hotkey", "ctrl+win"))
        gesture = self.cfg.get("hotkey_gesture", "both")
        if gesture == "both":
            return f"Hold {keys} and talk, or double-tap it for hands-free. A single press stops; Esc cancels."
        if gesture == "double_tap":
            return (f"Double-tap {keys} and keep it held while you talk, or double-tap and let go "
                    "for hands-free. A single press stops; Esc cancels.")
        if self.cfg.get("hotkey_mode") == "toggle":
            return f"Press {keys} to start talking and again to finish."
        return f"Hold {keys} and talk; release to type. Tap it to go hands-free."

    def _warn_about_wispr_flow(self):
        """The original Wispr Flow also listens for Ctrl+Win; running both gives double dictation."""
        if (self.cfg.get("hotkey", "ctrl+win").replace(" ", "") != "ctrl+win"
                or self.cfg.get("hotkey_gesture", "both") == "double_tap"):
            return
        try:
            import psutil
            running = any((p.info.get("name") or "").lower().startswith("wispr flow")
                          for p in psutil.process_iter(["name"]))
        except Exception:
            running = False
        if running:
            log.warning("Wispr Flow is running and uses the same hotkey")
            self.tray.notify("Wispr Flow is running too and also uses Ctrl+Win. Quit it, or change the hotkey "
                             "in FreeFlow's Settings, to avoid dictating twice.", "FreeFlow")

    def shutdown(self):
        if self._stop.is_set():
            return
        self._stop.set()
        log.info("Shutting down")
        try:
            self.hotkeys.stop()
        except Exception:
            pass
        if self.state == "recording":
            try:
                self.recorder.abort()
            except Exception:
                pass
            self.state = "idle"
        self._restore_mutes()
        try:
            self.tray.stop()
        except Exception:
            pass

    def quit(self):
        def _do():
            try:
                self.shutdown()
            finally:
                try:
                    self.root.quit()
                    self.root.destroy()
                except Exception:
                    pass
        self.ui(_do)

    # ------------------------------------------------------------------
    # cross-thread helpers
    # ------------------------------------------------------------------
    def ui(self, fn, *args):
        """Run fn(*args) on the Tk main thread."""
        self._ui_q.put((fn, args))

    def _pump_ui(self):
        for _ in range(50):
            try:
                fn, args = self._ui_q.get_nowait()
            except queue.Empty:
                break
            try:
                fn(*args)
            except Exception:
                log.exception("UI callback failed")
        self.root.after(30, self._pump_ui)

    def request(self, *event):
        """Post an event to the controller thread."""
        self._ctrl_q.put(tuple(event))

    def status_text(self) -> str:
        if not self.enabled:
            return "Dictation disabled"
        if self.state == "recording":
            return "Listening (hands-free)" if self.handsfree else "Listening"
        if self.pending:
            return "Transcribing…"
        if self.engine is None:
            return "No engine"
        if self.engine.error:
            return "Engine error - open Settings"
        if not self.engine.ready.is_set():
            return "Loading speech model…"
        ai = ""
        mode = resolve_mode(self.cfg, self.local_llm)
        if mode == "local":
            ai = f" · AI: {self.local_llm.model}"
        elif mode in ("claude", "openai"):
            ai = f" · AI: {mode}"
        return f"Ready · {self.hotkey_label()} · {self.engine.describe()}{ai}"

    def _setup_local_llm(self):
        """Check Ollama in the background (start it / download the model if needed)."""
        if self.cfg.get("polish", "auto") not in ("auto", "local"):
            return

        def done():
            self.ui(self.tray.refresh_title)
            if self.settings_win is not None:
                self.ui(self.settings_win.refresh_engine_status)
            if self.local_llm.ready:
                self._llm_retries = 0
                log.info("Sentence structuring active (%s)", self.local_llm.model)
            else:
                log.info("Sentence structuring unavailable: %s", self.local_llm.status)
                # Ollama often comes up a little after FreeFlow at sign-in: keep trying for a while
                if self._llm_retries < 15 and "not installed" in (self.local_llm.status or ""):
                    self._llm_retries += 1
                    self.ui(lambda: self.root.after(60000, self._setup_local_llm))
        self.local_llm.setup_async(notify=lambda msg: self.ui(self.tray.notify, msg, "FreeFlow"), on_done=done)

    def toggle_enabled(self):
        self.enabled = not self.enabled
        if not self.enabled and self.state == "recording":
            self.request("cancel")
        self.ui(self.tray.set_state, "idle" if self.enabled else "disabled")
        self.ui(self.tray.refresh_title)

    def open_data_folder(self):
        os.makedirs(DATA_DIR, exist_ok=True)
        subprocess.Popen(["explorer", DATA_DIR])

    # ------------------------------------------------------------------
    # updates
    # ------------------------------------------------------------------
    def _update_interval_ms(self) -> int:
        hours = float(self.cfg.get("update_interval_hours", 24) or 24)
        return int(max(1.0, min(hours, 24 * 14)) * 3600 * 1000)

    def _next_update_delay_ms(self) -> int:
        """Until the daily check: the configured time of day (update_time, e.g. 05:00), else the interval."""
        ms = ms_until_time_of_day(self.cfg.get("update_time"))
        if ms is None:
            ms = self._update_interval_ms()
            log.info("Next update check in %.1f h", ms / 3600000)
        else:
            log.info("Next update check at %s (in %.1f h)", self.cfg.get("update_time"), ms / 3600000)
        return ms

    def _daily_update_check(self):
        """Tk timer: check once a day while running (a found update waits for a quiet moment)."""
        try:
            if self.cfg.get("auto_update", True) and updater.is_frozen():
                self.check_for_updates(auto=True, daily=True)
        finally:
            self._update_timer = self.root.after(self._next_update_delay_ms(), self._daily_update_check)

    def _reschedule_update_check(self):
        """After the settings changed: the daily timer follows the new time."""
        timer = getattr(self, "_update_timer", None)
        if timer is not None:
            try:
                self.root.after_cancel(timer)
            except Exception:
                pass
            self._update_timer = None
        if self.cfg.get("auto_update", True) and updater.is_frozen():
            self._update_timer = self.root.after(self._next_update_delay_ms(), self._daily_update_check)

    def _key_observed(self, vk: int, t: float):
        self._last_key_t = t
        self.editwatch.key_pressed(vk, t)

    def _quiet(self) -> bool:
        """Nothing is going on that a restart would disturb: no dictation for 10 minutes, no typing for
        5 minutes, no settings window, no game in front."""
        now = time.monotonic()
        if self.state != "idle" or self.pending or self.settings_win is not None:
            return False
        if now - self._last_dictation_t < 600 or now - self._last_key_t < 300:
            return False
        try:
            if (foreground_window_info()[0] or "").lower() in self._game_apps():
                return False
        except Exception:
            pass
        return True

    def _restart_for_update(self):
        rev = self._restart_pending
        self._restart_pending = 0
        log.info("Restarting for update r%s", rev)
        self.ui(self.tray.notify, "Installing the update and restarting FreeFlow…", "FreeFlow update")
        time.sleep(1.5)
        updater.relaunch(["--restart", "--updated", str(rev)])

    def _maybe_restart_for_update(self):
        """Controller idle tick: a downloaded update is installed once the PC has been quiet a while."""
        if not self._restart_pending:
            return
        now = time.monotonic()
        if now - self._last_restart_check < 30:
            return
        self._last_restart_check = now
        if self._quiet():
            threading.Thread(target=self._restart_for_update, name="update-restart", daemon=True).start()

    def check_for_updates(self, auto: bool = False, daily: bool = False):
        """Download the latest code update from GitHub; stage it and restart if it is newer.
        Runs in a background thread; results go to the tray (and the settings window if open).
        daily: the restart waits for a quiet moment instead of happening right away."""
        if getattr(self, "_update_thread", None) and self._update_thread.is_alive():
            return

        def work():
            res = updater.check_and_apply(self.cfg.get("update_url"), self.cfg.get("update_page"))
            log.info("Update check (%s): %s - %s", "daily" if daily else ("auto" if auto else "manual"),
                     res.status, res.message)
            self.update_status = res.message
            if self.settings_win is not None:
                self.ui(self.settings_win.refresh_update_status)
            if res.status == "updated" and daily:
                self._restart_pending = res.revision
                if self._quiet():
                    self._restart_for_update()
                else:
                    log.info("Update r%s downloaded; restart deferred until the PC is quiet", res.revision)
                    self.ui(self.tray.notify, f"Update r{res.revision} downloaded. FreeFlow restarts the next time "
                                              "it is not being used.", "FreeFlow update")
            elif res.status == "updated":
                if self.state != "idle" or self.pending:
                    self.ui(self.tray.notify, f"{res.message} once you finish dictating.", "FreeFlow update")
                    for _ in range(600):
                        time.sleep(1)
                        if self.state == "idle" and not self.pending:
                            break
                    time.sleep(1.0)                    # let a paste's clipboard restore finish
                self.ui(self.tray.notify, "Installing the update and restarting FreeFlow…", "FreeFlow update")
                time.sleep(1.5)
                updater.relaunch(["--restart", "--updated", str(res.revision)])
            elif res.status == "full_package":
                self.ui(self.tray.notify, res.message, "FreeFlow update")
            elif not auto:
                self.ui(self.tray.notify, res.message, "FreeFlow update")
        self.update_status = "Checking for updates…"
        self._update_thread = threading.Thread(target=work, name="updater", daemon=True)
        self._update_thread.start()

    # ------------------------------------------------------------------
    # engine
    # ------------------------------------------------------------------
    def _load_engine(self):
        sig = engine_signature(self.cfg)
        if self.engine is not None and sig == self._engine_sig:
            return
        self._engine_sig = sig
        engine = create_engine(self.cfg)
        self.engine = engine
        threading.Thread(target=self._engine_loader, args=(engine,), name="engine-load", daemon=True).start()

    def _engine_loader(self, engine):
        self.ui(self.tray.set_state, "loading")
        self.ui(self.tray.refresh_title)
        engine.load()
        if engine is not self.engine:
            return
        if engine.error:
            log.error("Engine failed: %s", engine.error)
            self.ui(self.tray.set_state, "disabled")
            self.ui(self.tray.notify, f"Speech model failed to load: {engine.error[:180]}", "FreeFlow error")
        else:
            log.info("Engine ready: %s", engine.describe())
            self.ui(self.tray.set_state, "idle" if self.enabled else "disabled")
        self.ui(self.tray.refresh_title)
        if self.settings_win is not None:
            self.ui(self.settings_win.refresh_engine_status)

    # ------------------------------------------------------------------
    # controller thread: recording state machine
    # ------------------------------------------------------------------
    def _controller_loop(self):
        audioctl.co_init()
        try:
            restored = audioctl.restore_after_crash()
            if restored:
                self.ui(self.tray.notify, "Restored audio that was left muted by a previous run.", "FreeFlow")
        except Exception:
            log.exception("crash restore failed")
        while not self._stop.is_set():
            try:
                ev = self._ctrl_q.get(timeout=0.25)
            except queue.Empty:
                try:
                    self._check_max_duration()
                    self._track_foreground()
                except Exception:
                    log.exception("controller idle tick failed")
                continue
            try:
                self._handle(ev)
            except Exception:
                log.exception("controller event %s failed", ev)

    def _handle(self, ev: tuple):
        kind = ev[0]
        mode = self.cfg.get("hotkey_mode", "push_to_talk")
        gesture = self.cfg.get("hotkey_gesture", "both")
        if kind == "activate":
            press_kind = ev[1] if len(ev) > 1 else "press"
            t_press = ev[2] if len(ev) > 2 else time.monotonic()
            if not self.enabled:
                return
            if self.state == "recording":
                if self._provisional:
                    return
                if mode == "toggle" or self.handsfree or gesture in ("double_tap", "both"):
                    self._stop_recording()
                return
            age = time.monotonic() - t_press
            if age > STALE_PRESS_S:
                # the press happened while we were stuck (e.g. a window that never answered); recording
                # now would only capture whatever the user has moved on to
                log.warning("Ignoring a hotkey press from %.1f s ago (FreeFlow was busy)", age)
                return
            if press_kind == "double_tap":
                self._start_recording(handsfree=True, t_press=t_press)
            elif gesture == "both":
                self._start_recording(provisional=True, t_press=t_press)
            else:
                self._start_recording(t_press=t_press)
        elif kind == "deactivate":
            t_release = ev[1] if len(ev) > 1 else time.monotonic()
            if self.state != "recording" or self.handsfree or mode == "toggle":
                return
            # measured from the key events themselves, so slow start-up work cannot turn a tap into a hold
            held_ms = (t_release - self._press_t) * 1000
            if self._provisional and held_ms <= float(self.cfg.get("tap_max_hold_ms", 300)):
                self._discard_recording(held_ms)
                return
            if (gesture == "hold" and self.cfg.get("tap_to_toggle", True)
                    and held_ms < float(self.cfg.get("tap_threshold_ms", 350))):
                self.handsfree = True
                log.info("Hands-free mode (tap)")
                self.ui(self.overlay.show, "handsfree", "")
                self.ui(self.tray.refresh_title)
                return
            self._stop_recording()
        elif kind == "commit":
            if self.state == "recording" and self._provisional:
                self._commit_recording()
        elif kind == "mute_output":
            if self.state == "recording" and not self._provisional:
                self.output_muter.mute(self.cfg.get("mute_output_skip_headphones", True),
                                       self.cfg.get("mute_output_only_if_playing", False))
        elif kind == "unmute_mic":
            self._unmute_timer = None
            if self.state != "recording":      # a new dictation may have started meanwhile
                try:
                    self.mic_muter.restore()
                except Exception:
                    log.exception("mic unmute failed")
        elif kind == "cancel":
            if self.state == "recording":
                self._cancel_recording("cancelled")
        elif kind == "other":
            if (self.state == "recording" and not self.handsfree and mode == "push_to_talk"
                    and self.cfg.get("cancel_on_other_key", True)):
                self._cancel_recording("cancelled (another key was pressed)")
        elif kind == "toggle_handsfree":
            if self.state == "recording":
                self._stop_recording()
            elif self.enabled:
                self._start_recording(handsfree=True)
        elif kind == "stop":
            if self.state == "recording":
                self._stop_recording()

    def _start_recording(self, handsfree: bool = False, provisional: bool = False,
                         t_press: Optional[float] = None):
        if self.engine is None or self.engine.error:
            self._fail("Speech engine is not available - open Settings")
            return
        # 1) Before anything else (chime, indicator, even opening our own mic): take the microphone away
        #    from Discord & co., so nobody in a call hears the chime or the first words.
        self._cancel_pending_unmute()
        self.editwatch.stop()                 # a new dictation: stop watching the previous insertion
        self._last_dictation_t = time.monotonic()
        t0 = time.monotonic()
        mic_mode = self.cfg.get("mute_mic_mode", "list")
        if mic_mode in ("list", "all"):
            self.mic_muter.mute(mic_mode, list(self.cfg.get("mute_mic_apps") or []))
        t_mute = time.monotonic()
        try:
            target = self._choose_target()
        except Exception:
            log.exception("choosing the target failed")
            exe, title, _pid, hwnd = foreground_window_info()
            target = {"hwnd": hwnd, "exe": exe, "title": title, "redirected": False, "editable": None}
        self._target = target
        if self.overlay and target.get("hwnd") != self._followed:
            self._followed = int(target.get("hwnd") or 0)
            self.ui(self.overlay.follow, self._followed)     # indicator on the monitor that gets the text
        if (self.cfg.get("window_context", True) and target.get("hwnd")
                and (target.get("exe") or "").lower() not in self._game_apps()):
            # names on the page (contact, e-mail recipient ...) are read while the user talks
            target["context"] = wincontext.capture_async(target["hwnd"], target.get("title", ""), target.get("exe", ""))
        if (target.get("exe") or "").lower() not in self._game_apps() and resolve_mode(self.cfg, self.local_llm) == "local":
            # should Ollama have dropped the text model (restart, update), it loads while the user talks
            self.local_llm.ensure_loaded_async("a recording started")
        t_target = time.monotonic()
        try:
            self.recorder.start(self.cfg.get("input_device") or None)
        except Exception as e:
            self._restore_mutes()
            self._fail(f"Microphone error: {e}")
            return
        t_rec = time.monotonic()
        if t_rec - t0 > 0.4:
            log.warning("Slow start (%.0f ms): microphone mute %.0f ms, target check %.0f ms, microphone open %.0f ms",
                        (t_rec - t0) * 1000, (t_mute - t0) * 1000, (t_target - t_mute) * 1000,
                        (t_rec - t_target) * 1000)
        self.state = "recording"
        self.handsfree = handsfree
        self._provisional = provisional
        self._press_t = t_press or time.monotonic()
        self._rec_started = time.monotonic()
        if provisional:
            # hold-to-talk in "both" mode: audio is captured from the first instant, but the chime,
            # indicator and muting wait until we know this is a hold and not the first tap of a double tap
            delay = float(self.cfg.get("tap_max_hold_ms", 300)) / 1000 + 0.02
            threading.Timer(delay, lambda: self.request("commit")).start()
            log.debug("Recording started provisionally")
            return
        self._commit_recording()

    def _commit_recording(self):
        target = self._target
        self._provisional = False
        cue = 0.0
        if self.cfg.get("sounds", True):
            sounds.play("start")
            cue = sounds.duration("start") + 0.06
        if self.cfg.get("overlay", True):
            hint = ""
            if target.get("redirected"):
                hint = "→ " + focus.app_label(target["exe"], target["title"])
            self.ui(self.overlay.show, "handsfree" if self.handsfree else "listening", hint)
        self.ui(self.tray.set_state, "recording")
        self.ui(self.tray.refresh_title)
        if self.cfg.get("mute_output", True):
            if cue:
                # mute only once the chime has finished (never cut off) without blocking key handling
                threading.Timer(cue, lambda: self.request("mute_output")).start()
            else:
                self.output_muter.mute(self.cfg.get("mute_output_skip_headphones", True),
                                       self.cfg.get("mute_output_only_if_playing", False))
        log.info("Recording started (target: %s - %s%s)", target["exe"], target["title"][:60],
                 ", hands-free" if self.handsfree else "")

    def _cancel_pending_unmute(self):
        t = getattr(self, "_unmute_timer", None)
        if t is not None:
            t.cancel()
            self._unmute_timer = None

    def _finish_with_chime(self, kind: str):
        """Speakers back on, play the end chime, and only then give the microphone back to other apps
        (so the chime itself is never transmitted through Discord)."""
        try:
            self.output_muter.restore()
        except Exception:
            log.exception("speaker unmute failed")
        delay = 0.0
        if self.cfg.get("sounds", True) and sounds.play(kind):
            delay = sounds.duration(kind) + 0.05
        if delay > 0:
            self._cancel_pending_unmute()
            self._unmute_timer = threading.Timer(delay, lambda: self.request("unmute_mic"))
            self._unmute_timer.start()
        else:
            try:
                self.mic_muter.restore()
            except Exception:
                log.exception("mic unmute failed")

    def _discard_recording(self, held_ms: float = 0.0):
        """A quick tap in 'both' mode: nothing to transcribe and no chime; a second tap may follow."""
        try:
            self.recorder.abort()
        finally:
            self.state = "idle"
            self.handsfree = False
            self._provisional = False
        self._restore_mutes()
        log.info("Quick tap (%.0f ms) - nothing recorded", held_ms)
        self.ui(self.tray.set_state, "idle" if self.enabled else "disabled")
        self.ui(self.tray.refresh_title)

    def _stop_recording(self):
        audio = self.recorder.stop()
        was_handsfree = self.handsfree
        self.state = "idle"
        self.handsfree = False
        self._provisional = False
        self._finish_with_chime("stop")
        duration = len(audio) / 16000.0
        rms = float(np.sqrt(np.mean(audio * audio))) if len(audio) else 0.0
        log.info("Recording stopped: %.2fs, rms %.4f", duration, rms)
        if duration < float(self.cfg.get("min_audio_seconds", 0.35)):
            self.ui(self.overlay.hide)
            self.ui(self.tray.set_state, "idle")
            self.ui(self.tray.refresh_title)
            return
        if self.cfg.get("save_last_recording"):
            try:
                save_wav(LAST_RECORDING_PATH, audio)
            except Exception as e:
                log.warning("could not save recording: %s", e)
        with self._pending_lock:
            self.pending += 1
        ready = self.engine is not None and self.engine.ready.is_set()
        if self.cfg.get("overlay", True):
            self.ui(self.overlay.show, "transcribing" if ready else "loading",
                    "Transcribing…" if ready else "Loading speech model…")
        self.ui(self.tray.set_state, "processing")
        self.ui(self.tray.refresh_title)
        self._job_q.put(Job(audio, duration, rms, self._target["exe"], self._target["title"], was_handsfree,
                            dict(self._target)))

    def _keep_text_model_loaded(self):
        """Controller idle tick, every 5 minutes: put the text model back into memory when Ollama dropped
        it (it restarts when it updates itself), so that no dictation has to wait for the load."""
        now = time.monotonic()
        if now - self._last_llm_check < 300:
            return
        self._last_llm_check = now
        if self.state != "idle" or self.pending:
            return
        if self.cfg.get("polish", "auto") in ("auto", "local") and not self.local_llm.ready:
            self._setup_local_llm()                        # Ollama was not there before; maybe it is now
            return
        if not self.cfg.get("llm_keep_loaded", True) or resolve_mode(self.cfg, self.local_llm) != "local":
            return
        if (foreground_window_info()[0] or "").lower() in self._game_apps():
            return                                         # a game is in front: leave the video memory to it
        self.local_llm.ensure_loaded_async("idle check")

    def _track_foreground(self):
        """Remember the last foreground window that is not one of ours (polled while idle)."""
        try:
            self._maybe_restart_for_update()
            self._keep_text_model_loaded()
            fg = focus.user32.GetForegroundWindow()
            if fg and not self._own_window(fg):
                self._last_foreign_fg = int(fg)
                # the indicator lives on the monitor of the window in front (multi-monitor setups)
                if self.state == "idle" and self.pending == 0 and int(fg) != self._followed and self.overlay:
                    self._followed = int(fg)
                    self.ui(self.overlay.follow, int(fg))
        except Exception:
            pass

    def _game_apps(self) -> set:
        apps = list(self.cfg.get("chat_open_apps") or []) + list(self.cfg.get("chat_send_apps") or [])
        return {a.strip().lower() for a in apps if a.strip()}

    def _choose_target(self) -> dict:
        """Which window gets the text: the one in front, unless it clearly has no text box and we
        know a better one (the window we last dictated into)."""
        exe, title, pid, hwnd = foreground_window_info()
        if hwnd and self._own_window(hwnd):
            # our own hidden window is in front (e.g. right after start-up): use the user's real window
            fallback = self._last_foreign_fg if focus.window_exists(self._last_foreign_fg) else 0
            if self._recent_last_target():
                log.info("Foreground is FreeFlow itself; sending the text to the last text box (%s)", self._last_target["exe"])
                return dict(self._last_target, redirected=True, editable=True)
            if fallback:
                exe, title, pid = window_info(fallback)
                log.info("Foreground is FreeFlow itself; using the previous window %s", exe)
                return {"hwnd": fallback, "exe": exe, "title": title, "redirected": True, "editable": None}
        target = {"hwnd": hwnd, "exe": exe, "title": title, "redirected": False, "editable": None}
        if not self.cfg.get("smart_target", True):
            return target
        if (exe or "").lower() in self._game_apps():
            # games get the text through their chat box; never ask them accessibility questions
            log.debug("Smart target: %s is a game; keeping it", exe)
            return target
        extra = {a.strip().lower() for a in (self.cfg.get("smart_target_text_apps") or []) if a.strip()}
        try:
            editable, info = focus.inspect_editable(exe, extra)
        except Exception as e:
            log.debug("focus check failed: %s", e)
            editable, info = None, {}
        target["editable"] = editable
        last = self._recent_last_target()
        if editable is False and last and last["hwnd"] != hwnd:
            log.info("Smart target: %s has no text box focused (%s %r); sending the text to %s",
                     exe or "?", info.get("control_type", "?"), info.get("class", ""), last["exe"])
            target = dict(last, redirected=True, editable=True)
        elif editable is False:
            target["no_text_box"] = True
            log.info("Smart target: %s has no text box focused and none was used recently; keeping it", exe or "?")
        elif editable is None:
            log.debug("Smart target: %s gives no accessibility info; keeping it", exe or "?")
        return target

    def _recent_last_target(self) -> Optional[dict]:
        last = self._last_target
        if not last or not focus.window_exists(last["hwnd"]):
            return None
        if time.time() - float(last.get("time") or 0) > LAST_TARGET_MAX_AGE_S:
            return None                                  # an hours-old chat is not where this dictation belongs
        return last

    def _cancel_recording(self, reason: str = "cancelled"):
        quiet = self._provisional
        try:
            self.recorder.abort()
        finally:
            self.state = "idle"
            self.handsfree = False
            self._provisional = False
        if quiet:   # never announced, so nothing to announce the cancel of
            self._restore_mutes()
            log.info("Provisional recording discarded (%s)", reason)
            self.ui(self.tray.set_state, "idle" if self.enabled else "disabled")
            return
        self._finish_with_chime("cancel")
        log.info("Recording %s", reason)
        if self.cfg.get("overlay", True):
            self.ui(self.overlay.show, "info", "Cancelled", 700)
        self.ui(self.tray.set_state, "idle" if self.enabled else "disabled")
        self.ui(self.tray.refresh_title)

    def _restore_mutes(self):
        try:
            self.mic_muter.restore()
        except Exception:
            log.exception("mic unmute failed")
        try:
            self.output_muter.restore()
        except Exception:
            log.exception("speaker unmute failed")

    def _check_max_duration(self):
        if self.state == "recording":
            limit = float(self.cfg.get("max_record_seconds", 300) or 300)
            if time.monotonic() - self._rec_started > limit:
                log.info("Max recording length reached")
                self._stop_recording()

    # ------------------------------------------------------------------
    # worker thread: transcription -> clean-up -> injection
    # ------------------------------------------------------------------
    def _worker_loop(self):
        while not self._stop.is_set():
            try:
                job = self._job_q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self._process(job)
            except Exception as e:
                log.exception("processing failed")
                self._fail(f"Error: {e}")
            finally:
                with self._pending_lock:
                    self.pending = max(0, self.pending - 1)
                if self.pending == 0 and self.state != "recording":
                    self.ui(self.tray.set_state, "idle" if self.enabled else "disabled")
                self.ui(self.tray.refresh_title)

    def _process(self, job: Job):
        t0 = time.time()
        engine = self.engine
        if engine is None:
            self._fail("No speech engine configured")
            return
        if not engine.ready.is_set():
            if self.cfg.get("overlay", True):
                self.ui(self.overlay.show, "loading", "Loading speech model…")
            engine.ready.wait()
        vocab = [w.strip() for w in (self.cfg.get("vocabulary") or []) if w.strip()]
        learning = bool(self.cfg.get("learning", True))
        if learning:
            vocab = self.learner.vocabulary() + vocab      # words learned from corrections, then the user's list
        game_vocab = job.app_exe.lower() in self._game_apps() and bool(self.cfg.get("game_vocab", True))
        if game_vocab:
            # League jargon, items and champion names for Whisper; the user's own words come last (they count most)
            vocab = gamevocab.whisper_terms(list(self.cfg.get("game_vocabulary") or []) + vocab)
        prompt = build_whisper_prompt(vocab, bool(self.cfg.get("whisper_punctuation_prompt", True)))
        details: dict = {}
        try:
            raw = engine.transcribe(job.audio, self.cfg.get("language", "en"), prompt, details)
        except EngineError as e:
            self._fail(str(e))
            return
        log.info("Raw transcript (%.2fs): %r", time.time() - t0, raw[:200])
        text = clean_transcript(raw, self.cfg, job.rms, job.duration, details.get("no_speech"))
        send_enter = False
        if text and self.cfg.get("press_enter_command", False) and job.app_exe.lower() not in self._game_apps():
            text, send_enter = split_press_enter(text)       # "... see you tomorrow. Press enter."
            if send_enter and not text:
                if self._keys_released():
                    press_enter()
                    log.info("\"Press enter\": Enter pressed")
                return
        if text and is_scratch_command(text):
            self._scratch_last(job)                        # "scratch that": take the last dictation back
            return
        undo_last = None
        correction = split_correction(text) if (text and learning) else None
        if correction is not None:
            fixed, undo_last, is_correction = self._handle_correction(correction, job)
            if is_correction:
                text = fixed
                if not text:
                    return
            else:
                correction = None                          # an ordinary sentence that starts with "correction"
        if correction is None and text and learning:
            text = self.learner.apply(text)
        if text and not game_vocab:
            text = self._window_backup(job, engine, text, vocab, details)
        if text and game_vocab:
            text = gamevocab.correct_game_text(text)
        if text and correction is None and self.cfg.get("self_corrections", True):
            # "at 3, I mean 4" -> "at 4": by rule, before the text model (which gets these wrong)
            text, fixes = selfcorrect.resolve(text)
            for before, after in fixes:
                log.info("Spoken correction applied: %r -> %r", before[-160:], after[-160:])
        if not text:
            if self.cfg.get("overlay", True):
                self.ui(self.overlay.show, "info", "No speech detected", 1200)
            return
        app_context = describe_app(job.app_exe, job.app_title)
        mode = resolve_mode(self.cfg, self.local_llm)
        if mode != "off" and job.app_exe.lower() in self._game_apps() and not self.cfg.get("polish_in_games", False):
            # chat messages are short and casual; the small model has rewritten them ("you" became "I")
            mode = "off"
        heard = text                                       # before the AI clean-up: what rules are learned against
        style = style_for(self.cfg, job.app_exe, job.app_title)
        if mode != "off" and not worth_polishing(text, self.cfg, style):
            # Whisper's text is already clean: the model is not asked (faster, and it cannot spoil anything)
            log.debug("AI clean-up not needed (%s style)", style)
        elif mode != "off":
            if self.cfg.get("overlay", True):
                self.ui(self.overlay.show, "transcribing", "Polishing…")
            t1 = time.time()
            try:
                polished = normalize_spaces(polish(text, self.cfg, app_context, mode=mode, local_llm=self.local_llm,
                                                   style=style))
                if polished:
                    text = polished
                log.info("Structured with %s in %.2fs: %r", mode, time.time() - t1, text[:120])
            except (PolishSlow, PolishUnreachable) as e:
                # the text model was not in memory / Ollama had stopped: it is being brought back in the
                # background, and speed beats polish for this one dictation
                log.info("AI clean-up skipped after %.1f s: %s", time.time() - t1, e)
            except PolishError as e:
                log.warning("AI clean-up failed (%s): %s", mode, e)
                if time.time() - self._last_polish_warning > 300:
                    self._last_polish_warning = time.time()
                    self.ui(self.tray.notify, f"AI clean-up skipped: {e}", "FreeFlow")
        if learning and correction is None and self.cfg.get("learn_from_redictation", True):
            self._maybe_learn_redictation(heard)
        in_game = job.app_exe.lower() in self._game_apps()
        if not in_game:
            # after the AI clean-up, so the model never rewrites a saved text (a link, an address, a template)
            text = apply_snippets(text, self.cfg.get("snippets"))
            if app_kind(job.app_exe, job.app_title) == "chat":
                text = chat_style(text, bool(self.cfg.get("chat_no_final_period", False)),
                                  bool(self.cfg.get("chat_lowercase", False)))
        final = finalize_for_injection(text, self.cfg)
        if send_enter:
            final = final.rstrip(" ")
        method = self.cfg.get("inject_method", "paste")
        type_apps = {a.strip().lower() for a in (self.cfg.get("type_method_apps") or []) if a.strip()}
        if job.app_exe.lower() in type_apps:
            method = "type"
        target = job.target or {}

        def to_clipboard(why: str):
            from .inject import clipboard_set_text
            clipboard_set_text(final)
            if self.cfg.get("history_enabled", True):
                self.history.add(text, raw, job.duration, engine.describe(), job.app_exe, time.time() - t0)
            log.info("Text left on the clipboard: %s", why)
            self._fail(f"{why}; the text is on the clipboard (Ctrl+V)")

        label = focus.app_label(target.get("exe", ""), target.get("title", ""))
        if self.cfg.get("smart_target", True) and target.get("hwnd"):
            if not focus.window_exists(target["hwnd"]):
                # the window was closed while we transcribed: whatever is in front now is not what was meant
                return to_clipboard(f"{label or 'The window'} was closed")
            if focus.user32.GetForegroundWindow() != target["hwnd"]:
                if focus.activate_window(target["hwnd"]):
                    log.info("Brought %s back to the front for the text", label)
                    time.sleep(0.15)
                else:
                    return to_clipboard(f"Couldn't switch to {label}")
        if not self._keys_released():
            # Ctrl/Win/Alt/Shift still down: our Ctrl+V would become Win+Ctrl+V, letters shortcuts
            return to_clipboard("Keys were still held down")
        # game chat: open the chat box first (Enter), put the text in the way the game accepts it, and
        # optionally send afterwards.  A chat message is one line: a line break would send it early.
        exe_l = (target.get("exe") or job.app_exe or "").lower()
        chat_open = {a.strip().lower() for a in (self.cfg.get("chat_open_apps") or []) if a.strip()}
        chat_send = {a.strip().lower() for a in (self.cfg.get("chat_send_apps") or []) if a.strip()}
        if undo_last is not None:
            if self.hotkeys.presses == undo_last["presses"]:
                self._undo_insertion(undo_last)
            else:
                log.info("Not taking back the previous insertion: keys were pressed since")
        no_box = bool(target.get("no_text_box"))
        if exe_l in chat_open or exe_l in chat_send:
            final = " ".join(part.strip() for part in final.splitlines() if part.strip())
            if self.cfg.get("append_space", True):
                final += " "
            if exe_l in chat_open:
                press_enter()
                time.sleep(max(0.05, float(self.cfg.get("chat_open_delay_ms", 200)) / 1000))
            how = self.cfg.get("chat_insert", "type")
            method = f"chat-{how}"
            ok = inject_game_chat(final, how, self.cfg.get("restore_clipboard", True),
                                  int(self.cfg.get("clipboard_restore_delay_ms", 500)))
        else:
            # no text box in front and none used recently: paste anyway (the app may just not say), but
            # leave the text on the clipboard instead of restoring the old content
            ok = inject_text(final, method, self.cfg.get("restore_clipboard", True) and not no_box,
                             int(self.cfg.get("clipboard_restore_delay_ms", 500)),
                             int(self.cfg.get("type_chunk_delay_ms", 0)))
            if ok and no_box:
                self.ui(self.tray.notify, "No text field seemed to be focused, so the text is also on the clipboard "
                                          "(Ctrl+V).", "FreeFlow")
        if ok and (exe_l in chat_send or send_enter):
            time.sleep(0.25 if send_enter else 0.1)            # a paste needs a moment before the Enter
            press_enter()
        if ok and target.get("hwnd") and (target.get("editable") is True or target.get("redirected")):
            self._last_target = {"hwnd": target["hwnd"], "exe": target.get("exe", ""), "title": target.get("title", ""),
                                 "time": time.time()}
        if ok:
            game = exe_l in chat_open or exe_l in chat_send
            try:
                self.stats.add(text, job.duration, job.app_exe)
            except Exception as e:
                log.debug("stats not written: %s", e)
            self._last_dictation = {"text": text, "heard": heard, "final": final, "time": time.time(),
                                    "hwnd": int(target.get("hwnd") or 0), "method": method,
                                    "presses": self.hotkeys.presses, "game": game}
            if learning and not game and self.cfg.get("learn_from_edits", True):
                # learn if the user fixes these words by typing
                self.editwatch.start(final, label=focus.app_label(target.get("exe", ""), target.get("title", "")))
        elapsed = time.time() - t0
        if self.cfg.get("history_enabled", True):
            try:
                self.history.add(text, raw, job.duration, engine.describe(), job.app_exe, elapsed)
            except Exception as e:
                log.warning("history write failed: %s", e)
        if self.cfg.get("overlay", True):
            self.ui(self.overlay.show, "done" if ok else "error", text if ok else "Could not insert text", 1000)
        log.info("Dictation: %.1fs audio -> %d chars in %.2fs via %s (%s)", job.duration, len(text), elapsed,
                 method, "ok" if ok else "FAILED")
        win = self.settings_win                            # read once: the Tk thread may close it meanwhile
        if win is not None:
            self.ui(win.refresh_history)

    def _keys_released(self) -> bool:
        """Wait until no modifier is held.  While the user holds the hotkey for the next dictation
        (push-to-talk), wait for that to end instead of giving up after three seconds."""
        if wait_modifiers_released(3.0):
            return True
        limit = time.monotonic() + float(self.cfg.get("max_record_seconds") or 300)
        while time.monotonic() < limit and self.state == "recording" and not self.handsfree:
            if wait_modifiers_released(1.0):
                return True
        return wait_modifiers_released(0.5)

    def _window_backup(self, job: Job, engine, text: str, vocab: list, details: dict) -> str:
        """The window in front as a backup for words in doubt (see context.WindowContext): the transcript
        was made without it; a doubtful word changes only when a second listen to that stretch of audio,
        with the window's word as a hint, writes the window's word."""
        fut = (job.target or {}).get("context")
        if fut is None:
            return text
        words = details.get("words") or []
        probs = wincontext.word_probabilities(words)
        if not wincontext.worth_a_look(text, probs):
            return text                                    # every word ordinary and confidently heard
        ctx = fut.result(0.6)                              # the page read began with the recording
        if ctx is None or not (ctx.names or ctx.terms):
            return text
        cands, clip = wincontext.second_listen_plan(ctx.candidates(text, probs, protected=vocab), words, job.duration)
        if not cands:
            return text
        t0 = time.time()
        audio = job.audio if clip is None else job.audio[int(clip[0] * SAMPLE_RATE):int(clip[1] * SAMPLE_RATE)]
        hints = [c["replacement"] for c in cands]          # last in the prompt: that is where Whisper looks most
        prompt = build_whisper_prompt(vocab + hints, bool(self.cfg.get("whisper_punctuation_prompt", True)))
        try:
            again = engine.transcribe(audio, self.cfg.get("language", "en"), prompt)
        except EngineError as e:
            log.info("Window context: second listen failed (%s)", e)
            return text
        accepted = ctx.confirmed(cands, again)
        kept = [c for c in cands if c["word"] not in {a["word"] for a in accepted}]
        log.info("Window context (%s, second listen %.2f s): %s", ctx.source, time.time() - t0, "; ".join(
            [f"{c['word']} -> {c['replacement']}" for c in accepted] +
            [f"kept {c['word']!r} (not {c['replacement']!r}: the audio does not say so)" for c in kept]))
        return ctx.apply(text, accepted) if accepted else text

    # ------------------------------------------------------------------
    # learning from corrections
    # ------------------------------------------------------------------
    def _handle_correction(self, corrected: str, job: Job) -> tuple:
        """Spoken "correction ...": returns (text to insert, last dictation to take back first or None,
        whether it was a correction at all).  It refers to the previous dictation only when that is recent
        and the words fit it: the whole sentence again ("correction: start localhost"), or a few words that
        sound like a part of it ("correction: enforced" after "... very loosely informed.") - then only
        that part is replaced.  Anything else is an ordinary sentence that happens to start that way."""
        last = self._last_dictation
        if not corrected:
            if self.cfg.get("overlay", True):
                self.ui(self.overlay.show, "info", 'Say "correction" and then the right words', 2200)
            return "", None, True
        if not last or time.time() - last["time"] > CORRECTION_MAX_AGE_S:
            return "", None, False
        spliced = splice_correction(last["text"], corrected)
        if spliced is not None:
            learn_from, learn_to = last["text"], spliced
            corrected = spliced
        elif sentence_similarity(last.get("heard") or last["text"], corrected) >= 0.5:
            learn_from, learn_to = last.get("heard") or last["text"], corrected
            if self.cfg.get("capitalize_first", True):
                corrected = capitalize_first(corrected)
        else:
            log.info("\"Correction ...\" does not fit the previous dictation; inserting it as said")
            return "", None, False
        learned = self.learner.learn(learn_from, learn_to, "voice")
        if learned:
            msg = "; ".join(f"{a} → {b}" for a, b in learned)
            log.info("Correction learned: %s", msg)
            self.ui(self.tray.notify, f"Learned: {msg}", "FreeFlow")
        else:
            log.info("Correction with no word-level difference: %r -> %r", last["text"], corrected)
        undo = None
        if self.cfg.get("correction_replaces", True) and self._can_undo(last, job):
            undo = last
        return corrected, undo, True

    def _scratch_last(self, job: Job):
        """Spoken "scratch that" on its own: remove the last dictation (undo), learn nothing."""
        last = self._last_dictation
        if last and self._can_undo(last, job) and self._keys_released():
            self.editwatch.stop()
            self._undo_insertion(last)
            self._last_dictation = None
            log.info("Scratch that: took back %r", last["text"][:60])
            if self.cfg.get("overlay", True):
                self.ui(self.overlay.show, "done", "Removed the last dictation", 1200)
            return
        if not last:
            why = "there is no dictation to take back"
        elif last.get("game"):
            why = "game chat cannot be taken back"
        elif time.time() - last["time"] >= 180:
            why = "the last dictation is more than three minutes old"
        elif self.hotkeys.presses != last["presses"]:
            why = "you typed since the last dictation"
        else:
            why = "the last dictation went to another window"
        log.info("Scratch that: nothing taken back (%s)", why)
        if self.cfg.get("overlay", True):
            self.ui(self.overlay.show, "info", "Nothing taken back: " + why, 2500)

    def copy_last_dictation(self):
        """Tray menu: put the last dictation on the clipboard again (it went to the wrong place, or the
        paste did not arrive)."""
        text = (self._last_dictation or {}).get("text") or ""
        if not text:
            try:
                entries = self.history.entries(limit=1)
                text = entries[0].get("text", "") if entries else ""
            except Exception:
                text = ""
        if not text:
            self.ui(self.tray.notify, "There is no dictation to copy yet.", "FreeFlow")
            return
        from .inject import clipboard_set_text
        if clipboard_set_text(text):
            preview = text if len(text) <= 80 else text[:77] + "..."
            self.ui(self.tray.notify, f"Copied - paste it with Ctrl+V: {preview}", "FreeFlow")

    def _extra_hotkey(self, name: str):
        """A one-shot shortcut was pressed (own thread)."""
        try:
            if name == "paste_last":
                self.paste_last_dictation()
            elif name == "copy_last":
                self.copy_last_dictation()
        except Exception:
            log.exception("shortcut %s failed", name)

    def _last_text(self) -> str:
        text = (self._last_dictation or {}).get("text") or ""
        if not text:
            try:
                entries = self.history.entries(limit=1)
                text = entries[0].get("text", "") if entries else ""
            except Exception:
                text = ""
        return text

    def paste_last_dictation(self):
        """Shortcut (Alt+Shift+Z by default): insert the last dictation again, where the cursor is now -
        it went to the wrong window, the paste did not arrive, or it is needed a second time."""
        text = self._last_text()
        if not text:
            self.ui(self.tray.notify, "There is no dictation to paste yet.", "FreeFlow")
            return
        if self.state == "recording":
            return
        if not wait_modifiers_released(3.0):
            return                                             # the keys are still held: nothing is typed
        final = finalize_for_injection(text, self.cfg)
        ok = inject_text(final, "paste", self.cfg.get("restore_clipboard", True),
                         int(self.cfg.get("clipboard_restore_delay_ms", 500)))
        log.info("Last dictation pasted again (%s)", "ok" if ok else "FAILED")

    def undo_ai_cleanup(self):
        """Tray menu: put the last dictation back the way it was heard, before the AI clean-up."""
        last = self._last_dictation
        heard = ((last or {}).get("heard") or "").strip()
        if not last or not heard:
            self.ui(self.tray.notify, "There is no dictation to change yet.", "FreeFlow")
            return
        if heard == (last.get("text") or "").strip():
            self.ui(self.tray.notify, "The AI clean-up did not change the last dictation.", "FreeFlow")
            return
        from .inject import clipboard_set_text
        hwnd = int(last.get("hwnd") or 0)
        replace = (hwnd and focus.window_exists(hwnd) and not last.get("game")
                   and time.time() - last["time"] < 600 and self.hotkeys.presses == last["presses"])
        if replace and focus.activate_window(hwnd):
            time.sleep(0.2)
            self.editwatch.stop()
            self._undo_insertion(last)
            final = finalize_for_injection(heard, self.cfg)
            if inject_text(final, last["method"] if last["method"] in ("paste", "type") else "paste",
                           self.cfg.get("restore_clipboard", True),
                           int(self.cfg.get("clipboard_restore_delay_ms", 500))):
                last.update(text=heard, final=final, time=time.time(), presses=self.hotkeys.presses)
                log.info("AI clean-up undone: the text as heard was put back")
                self.ui(self.tray.notify, "Put back the text as it was heard.", "FreeFlow")
                return
        clipboard_set_text(heard)
        log.info("AI clean-up undone: the text as heard is on the clipboard")
        self.ui(self.tray.notify, "The text as it was heard is on the clipboard (Ctrl+V) - you typed since, "
                                  "or the window is gone.", "FreeFlow")

    def _can_undo(self, last: dict, job: Job) -> bool:
        """The last insertion can be taken back when it is recent, went to the same window, was not a
        game chat message, and the user has not typed anything since."""
        hwnd = int((job.target or {}).get("hwnd") or 0)
        return bool(time.time() - last["time"] < 180 and last["hwnd"] and last["hwnd"] == hwnd
                    and not last.get("game") and self.hotkeys.presses == last["presses"])

    def _undo_insertion(self, last: dict):
        wait_modifiers_released()
        if last["method"] == "paste":
            send_undo()
        else:
            send_backspaces(len(last["final"]))
        time.sleep(0.15)
        log.info("Took back the previous insertion (%s)", last["method"])

    def _on_typed_edit(self, wrong: str, right: str):
        """The user changed words of the inserted text by typing (edit watcher thread).  A fix that looks
        like a mishearing is noted, and becomes a rule the second time: one-off rewording teaches nothing."""
        learned, noted = self.learner.learn_typed(wrong, right)
        if learned:
            log.info("Typed fix learned: %r -> %r", wrong, right)
            self.ui(self.tray.notify, f"Learned from your edits: {wrong} → {right} (Settings > Learning to undo)", "FreeFlow")
        elif noted:
            log.info("Typed fix noted, learned if it happens again: %r -> %r", wrong, right)

    def _maybe_learn_redictation(self, text: str):
        """The same sentence dictated again within a short time: note the changed words; a fix seen
        twice becomes a rule.  Both sides are compared as heard (before the AI clean-up)."""
        last = self._last_dictation
        if not last or time.time() - last["time"] > 45 or len(text_words(text)) < 2:
            return
        before = last.get("heard") or last["text"]
        sim = sentence_similarity(before, text)
        if sim < 0.6 or sim > 0.999:
            return
        learned, noted = self.learner.learn_auto(before, text)
        if learned:
            msg = "; ".join(f"{a} → {b}" for a, b in learned)
            log.info("Learned from re-dictation: %s", msg)
            self.ui(self.tray.notify, f"Learned: {msg} (Settings > Learning to undo)", "FreeFlow")
        elif noted:
            log.info("Possible correction noted, learned when heard again: %s",
                     "; ".join(f"{a} -> {b}" for a, b in noted))

    def _fail(self, msg: str):
        log.error(msg)
        if self.cfg.get("sounds", True):
            sounds.play("error")
        if self.cfg.get("overlay", True):
            self.ui(self.overlay.show, "error", msg, 2500)
        self.ui(self.tray.notify, msg, "FreeFlow error")
        self.ui(self.tray.set_state, "idle" if self.enabled else "disabled")

    # ------------------------------------------------------------------
    # settings
    # ------------------------------------------------------------------
    def _apply_hotkey(self):
        err = self.hotkeys.configure(self.cfg.get("hotkey", "ctrl+win"), self.cfg.get("cancel_key", "esc"),
                                     self.cfg.get("hotkey_gesture", "hold"), self.cfg.get("double_tap_ms", 400),
                                     self.cfg.get("tap_max_hold_ms", 300))
        if err:
            log.error("Bad hotkey %r: %s - falling back to ctrl+win", self.cfg.get("hotkey"), err)
            self.hotkeys.configure("ctrl+win", "esc")
            if self.tray:
                self.tray.notify(f"Hotkey {self.cfg.get('hotkey')!r} is invalid ({err}); using Ctrl+Win.", "FreeFlow")
        for problem in self.hotkeys.set_extras({"paste_last": self.cfg.get("paste_last_hotkey", ""),
                                                "copy_last": self.cfg.get("copy_last_hotkey", "")}):
            log.warning("Shortcut not set - %s", problem)

    def apply_config(self):
        """Called by the settings window (main thread) after saving."""
        self._apply_hotkey()
        sounds.set_volume(self.cfg.get("sound_volume", 0.22))
        self.history.max_entries = int(self.cfg.get("history_max") or 1000)
        self.overlay.position = self.cfg.get("overlay_position", "bottom")
        self.overlay.set_mode(self._overlay_mode())
        if self.overlay.state in ("idle", "hidden"):
            self.overlay.show_idle() if self._overlay_mode() == "island" else self.overlay.hide()
        try:
            if bool(self.cfg.get("autostart")) != autostart.is_enabled():
                autostart.set_enabled(bool(self.cfg.get("autostart")))
        except Exception as e:
            log.warning("autostart update failed: %s", e)
        self._load_engine()
        self._setup_local_llm()
        self._reschedule_update_check()
        self.tray.refresh_title()

    def open_settings(self, tab: Optional[str] = None):
        if self.settings_win is not None and self.settings_win.winfo_exists():
            self.settings_win.deiconify()
            self.settings_win.lift()
            self.settings_win.focus_force()
            if tab:
                self.settings_win.select_tab(tab)
            return
        self.settings_win = SettingsWindow(self, tab)


PUNCTUATION_PROMPT = "Okay, so here's the plan. We'll finish this today, right? Yes, I think so."


def ms_until_time_of_day(text, now: Optional[datetime] = None) -> Optional[int]:
    """Milliseconds until the next occurrence of a "HH:MM" time of day (local), or None if the text is
    not a time.  A time that is right now counts as tomorrow."""
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", str(text or ""))
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    if not (0 <= hh < 24 and 0 <= mm < 60):
        return None
    now = now or datetime.now()
    target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return int((target - now).total_seconds() * 1000) + 1000


def build_whisper_prompt(vocab: list, punctuate: bool = True) -> Optional[str]:
    """Whisper treats the prompt as preceding text: punctuated text nudges it to punctuate,
    and the vocabulary list teaches it names and jargon."""
    parts = []
    if punctuate:
        parts.append(PUNCTUATION_PROMPT)
    if vocab:
        parts.append(", ".join(vocab) + ".")
    return " ".join(parts) or None


def _set_dpi_awareness():
    """Crisp rendering and real pixel coordinates on scaled displays; our own taskbar identity (the
    taskbar would otherwise group our windows under python.exe and show its icon)."""
    import ctypes
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("FreeFlow.Dictation")
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # system DPI aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def find_running_instances(replace_pid: int = 0) -> list:
    """Other FreeFlow processes (excluding this process and its launcher chain).  replace_pid: the copy
    that started this one to be replaced (an update restart) - it is our parent, but must go."""
    import psutil
    me = psutil.Process(os.getpid())
    skip = ({me.pid} | {p.pid for p in me.parents()}) - {replace_pid}
    found = []
    if replace_pid:
        try:
            p = psutil.Process(replace_pid)
            if (p.name() or "").lower() in ("python.exe", "pythonw.exe", "freeflow.exe"):
                found.append(p)
                skip.add(replace_pid)
        except Exception:
            pass
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            name = (p.info.get("name") or "").lower()
            cmd = " ".join(p.info.get("cmdline") or [])
        except Exception:
            continue
        if p.pid in skip or name not in ("python.exe", "pythonw.exe", "freeflow.exe"):
            continue
        if name == "freeflow.exe" or "freeflow.pyw" in cmd.lower() or "freeflow.app" in cmd.lower():
            # a test copy (own FREEFLOW_CONFIG, own single-instance mutex) and the real one leave each other alone
            try:
                namespace = p.environ().get("FREEFLOW_CONFIG", "")
            except Exception:
                namespace = ""
            if namespace == os.environ.get("FREEFLOW_CONFIG", ""):
                found.append(p)
    return found


def _main_windows_of(pids: set) -> list:
    """Hidden Tk main windows (title 'FreeFlow', class TkTopLevel, not visible) of the given processes."""
    import ctypes
    import ctypes.wintypes as wt
    u = ctypes.windll.user32
    proc_t = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    out = []

    def cb(hwnd, _):
        pid = wt.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids:
            cls = ctypes.create_unicode_buffer(64)
            u.GetClassNameW(hwnd, cls, 64)
            n = u.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(hwnd, buf, n + 1)
            if cls.value == "TkTopLevel" and buf.value == APP_NAME and not u.IsWindowVisible(hwnd):
                out.append((hwnd, pid.value))
        return True
    u.EnumWindows(proc_t(cb), 0)
    return out


def quit_running_instance(timeout: float = 12.0, replace_pid: int = 0) -> bool:
    """Ask a running FreeFlow to shut down cleanly (restores any mutes); force-kill after `timeout`."""
    import ctypes
    import psutil
    WM_CLOSE = 0x0010
    targets = find_running_instances(replace_pid)
    if not targets:
        return False
    pids = {p.pid for p in targets}
    parents = {}
    for p in targets:
        try:
            parents[p.pid] = p.parent()
        except Exception:
            pass
    for hwnd, pid in _main_windows_of(pids):
        ctypes.windll.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
    deadline = time.time() + timeout
    while time.time() < deadline and any(p.is_running() for p in targets):
        time.sleep(0.2)
    for p in targets:
        if p.is_running():
            try:
                p.terminate()
            except Exception:
                pass
    # a console launcher ("Troubleshoot (console).bat") would otherwise sit at "Press any key"
    for p in targets:
        par = parents.get(p.pid)
        try:
            if par and par.is_running() and par.name().lower() == "cmd.exe" and ".bat" in " ".join(par.cmdline()).lower():
                par.terminate()
        except Exception:
            pass
    return True


def set_autostart_setting(enabled: bool):
    cfg = Config()
    cfg["autostart"] = bool(enabled)
    cfg.save()
    autostart.set_enabled(bool(enabled))


def apply_cli_settings(args: list) -> bool:
    """--set key=value (repeatable) writes config values; returns True if anything was set."""
    import json
    from .config import DEFAULTS
    changed = False
    cfg = None
    for i, a in enumerate(args):
        if a != "--set" or i + 1 >= len(args) or "=" not in args[i + 1]:
            continue
        key, _, raw = args[i + 1].partition("=")
        key = key.strip()
        if key not in DEFAULTS:
            log.warning("--set: unknown setting %r", key)
            continue
        try:
            value = json.loads(raw)
        except ValueError:
            value = raw
        cfg = cfg or Config()
        cfg[key] = value
        changed = True
    if cfg is not None:
        cfg.save()
    return changed


def selftest(wav_path: str = "") -> int:
    """--selftest [file.wav]: load the speech engine exactly as the app does, transcribe a recording (the
    last dictation kept on disk when no file is given) and log the words with their probabilities.
    Exit code 0 = text came out.  Meant for checking a packaged build."""
    import importlib
    import wave
    import freeflow as _pkg
    setup_logging()
    code_dir = os.path.dirname(os.path.dirname(os.path.abspath(_pkg.__file__)))
    origin = "update folder" if os.path.basename(code_dir).lower() == "update" else (
        "bundled" if getattr(sys, "frozen", False) else "source")
    log.info("Self-test: code r%s from %s", getattr(_pkg, "CODE_REVISION", 0), origin)
    # the modules the app only imports later (island, tray, settings window): a packaged build that lacks
    # something they need must fail here, before an update is published, not on a friend's PC
    for name in ("overlay", "tray", "settings_ui", "sounds"):
        try:
            importlib.import_module("freeflow." + name)
        except Exception as e:
            log.error("Self-test: freeflow.%s does not import: %s", name, e)
            return 4
    try:
        import sv_ttk  # noqa: F401  (optional theme)
    except Exception:
        pass
    cfg = Config()
    path = wav_path or LAST_RECORDING_PATH
    try:
        with wave.open(path, "rb") as w:
            if w.getframerate() != SAMPLE_RATE or w.getnchannels() != 1 or w.getsampwidth() != 2:
                raise ValueError("needs 16 kHz mono 16-bit")
            audio = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
    except Exception as e:
        log.error("Self-test: cannot read %s (%s)", path, e)
        return 2
    engine = create_engine(cfg)
    engine.load()
    if engine.error:
        log.error("Self-test: engine failed: %s", engine.error)
        return 3
    details: dict = {}
    t0 = time.time()
    text = engine.transcribe(audio, cfg.get("language", "en"), build_whisper_prompt([], True), details)
    words = details.get("words") or []
    log.info("Self-test: %.1f s audio -> %r in %.2f s on %s; %d words with probabilities (%s)", len(audio) / SAMPLE_RATE,
             text[:120], time.time() - t0, engine.describe(), len(words),
             " ".join("%s:%.2f" % (w["word"], w["prob"]) for w in words[:12]))
    return 0 if text and words else 1


def main(argv: Optional[list] = None):
    """Command line:  --quit | --restart | --update | --autostart on|off | --set key=value | --selftest [wav]
    (no arguments = run normally)."""
    args = list(sys.argv[1:] if argv is None else argv)
    only_settings = False
    just_updated = 0
    if "--selftest" in args:
        i = args.index("--selftest")
        sys.exit(selftest(args[i + 1] if i + 1 < len(args) and not args[i + 1].startswith("--") else ""))
    if "--update" in args:
        # "Update FreeFlow.bat": fetch the latest code, then (re)start with it
        setup_logging()
        quit_running_instance()
        cfg = Config()
        res = updater.check_and_apply(cfg.get("update_url"), cfg.get("update_page"))
        log.info("Update (--update): %s - %s", res.status, res.message)
        if res.status == "updated":
            updater.relaunch(["--updated", str(res.revision)])   # a fresh process picks up the staged code
            return
        if res.status in ("full_package", "error"):
            message_box(res.message, "FreeFlow update", 0x30 if res.status == "error" else 0x40)
        args = [a for a in args if a != "--update"]
    if "--updated" in args:
        i = args.index("--updated")
        try:
            just_updated = int(args[i + 1])
        except (IndexError, ValueError):
            just_updated = 1
    if apply_cli_settings(args):
        only_settings = True
    if "--autostart" in args:
        i = args.index("--autostart")
        value = args[i + 1].lower() if i + 1 < len(args) else "on"
        set_autostart_setting(value in ("on", "1", "true", "yes"))
        only_settings = True
    if "--quit" in args:
        quit_running_instance()
        return
    if "--restart" in args:
        replace_pid = 0
        if "--replace" in args:
            i = args.index("--replace")
            try:
                replace_pid = int(args[i + 1])
            except (IndexError, ValueError):
                replace_pid = 0
        quit_running_instance(replace_pid=replace_pid)
        only_settings = False
    if only_settings:
        return
    app = App()
    app._just_updated = just_updated
    app.run()


if __name__ == "__main__":
    main()
