"""Spoken punctuation, "press enter", chat endings, snippets, usage statistics, the extra shortcuts and
mouse buttons as hotkeys - without a key press, a window or the real data folder.  One case installs a
real mouse hook for a moment; its handler swallows nothing."""
import os
import tempfile
from datetime import date

from _util import case, run
from freeflow import hotkeys, inject
from freeflow.config import DEFAULTS, Config
from freeflow.postprocess import (apply_snippets, apply_spoken_punctuation, chat_style, clean_transcript,
                                  split_press_enter)
from freeflow.stats import Stats


@case
def punctuation_said_out_loud_becomes_the_mark():
    for said, want in [
        ("Yes, exclamation mark.", "Yes!"),
        ("Hello comma how are you question mark", "Hello, how are you?"),
        ("Dear Sam colon thanks for the call full stop see you soon", "Dear Sam: thanks for the call. See you soon"),
        ("Is this right question mark. I think so.", "Is this right? I think so."),
        ("send it today period", "send it today."),
        ("wait semicolon then go", "wait; then go"),
    ]:
        assert apply_spoken_punctuation(said) == want, (said, apply_spoken_punctuation(said))
    assert clean_transcript("High crystal, exclamation mark.", DEFAULTS) == "High crystal!"
    assert clean_transcript("Yes, exclamation mark.", dict(DEFAULTS, spoken_punctuation=False)) == "Yes, exclamation mark."


@case
def talking_about_a_mark_keeps_the_word():
    for said in ("remove the comma after the name", "Add a question mark at the end.",
                 "The trial period ends on Friday.", "We're not doing it, period.", "This is the billing period.",
                 "for a long period.", "we need a comma here", "Period.", "comma",
                 "Put a colon after the greeting.", "There is an exclamation point in the title."):
        assert apply_spoken_punctuation(said) == said, (said, apply_spoken_punctuation(said))


@case
def press_enter_only_as_a_command():
    assert split_press_enter("See you tomorrow. Press enter.") == ("See you tomorrow.", True)
    assert split_press_enter("Sounds good press enter") == ("Sounds good.", True)
    assert split_press_enter("Thanks! Press Enter") == ("Thanks!", True)
    assert split_press_enter("press enter") == ("", True)
    for said in ("Type your name and press enter.", "Then press Enter.", "I told him to press enter",
                 "Click the button, press enter.", "Press enter to continue.", "Hello there."):
        assert split_press_enter(said) == (said, False), (said, split_press_enter(said))


@case
def chat_endings_change_capitals_and_the_full_stop_only():
    assert chat_style("Hey Kevin, I'll be there at 5. See you at HubSpot.", True, False) == \
        "Hey Kevin, I'll be there at 5. See you at HubSpot"
    assert chat_style("Hey Kevin, I'll be at the USA office. See you.", True, True) == \
        "hey kevin, I'll be at the USA office. see you"
    assert chat_style("Really?", True, True) == "really?"
    assert chat_style("Wait...", True, False) == "Wait..."
    assert chat_style("Line one.\nLine two.", True, False) == "Line one.\nLine two."      # a list keeps its marks
    assert chat_style("All good.", False, False) == "All good."


@case
def snippets_expand_alone_and_inside_a_sentence():
    snippets = [{"trigger": "my calendar link", "text": "https://cal.example.com/me"},
                {"trigger": "calendar", "text": "WRONG"},
                {"trigger": "intro email", "text": "Hi,\n\nThanks for your time today.\n\nBest,\nSam"}]
    snippets_no_short = [s for s in snippets if s["trigger"] != "calendar"]
    assert apply_snippets("My calendar link.", snippets) == "https://cal.example.com/me"          # longest phrase wins
    assert apply_snippets("Here is my calendar link, pick a time.", snippets_no_short) == \
        "Here is https://cal.example.com/me, pick a time."
    assert apply_snippets("Intro email", snippets) == "Hi,\n\nThanks for your time today.\n\nBest,\nSam"
    assert apply_snippets("Send the intro, email me later.", snippets_no_short) == "Send the intro, email me later."
    assert apply_snippets("Nothing here.", snippets_no_short) == "Nothing here."
    assert apply_snippets("My calendar link.", []) == "My calendar link."
    assert apply_snippets("My calendar link.", [{"trigger": "", "text": "x"}, "junk"]) == "My calendar link."


@case
def statistics_count_words_days_and_streaks():
    tmp = tempfile.mkdtemp(prefix="ff-stats-")
    s = Stats(path=os.path.join(tmp, "stats.json"))
    day = 86400
    base = 1795000000                                    # some day, noon-ish local time does not matter here
    for back, words in ((4, 30), (2, 20), (1, 40), (0, 10)):
        s.add(" ".join(["word"] * words), 12.0, "Slack.exe", ts=base - back * day)
    s.add("", 3.0, "Slack.exe", ts=base)                 # nothing said: not counted
    today = date.fromtimestamp(base)
    out = s.summary(today=today)
    assert out["words"] == 100 and out["dictations"] == 4 and out["days_used"] == 4, out
    assert out["streak"] == 3 and out["longest_streak"] == 3, out            # today, yesterday, the day before
    assert round(out["wpm"]) == 125 and out["today_words"] == 10 and out["week_words"] == 100, out
    assert out["apps"][0][0] == "slack.exe" and len(out["last14"]) == 14
    # a new object reads the same numbers back from the file
    assert Stats(path=os.path.join(tmp, "stats.json")).summary(today=today)["words"] == 100

    class OldHistory:                                    # the first run counts what the history still holds
        def entries(self, limit):
            return [{"ts": base, "text": "three words here", "duration": 2.0, "app": "claude.exe"}]
    seeded = Stats(path=os.path.join(tmp, "none.json"), history=OldHistory()).summary(today=today)
    assert seeded["words"] == 3 and seeded["dictations"] == 1, seeded


@case
def the_old_five_minute_limit_becomes_twenty():
    tmp = tempfile.mkdtemp(prefix="ff-cfg-")
    path = os.path.join(tmp, "config.json")
    with open(path, "w") as f:
        f.write('{"max_record_seconds": 300, "hotkey": "f8"}')
    assert Config(path).get("max_record_seconds") == 1200
    with open(path, "w") as f:
        f.write('{"max_record_seconds": 120}')            # a limit somebody chose stays
    assert Config(path).get("max_record_seconds") == 120


# ---- shortcuts and mouse buttons: the state machine, fed by hand ---------------------------------------
VK_LALT, VK_LSHIFT, VK_LCTRL, VK_Z, VK_X, MOUSE4, MOUSE5 = 0xA4, 0xA0, 0xA2, 0x5A, 0x58, 0x05, 0x06


class FakeUser32:
    def __init__(self, down):
        self.down = down

    def GetAsyncKeyState(self, vk):
        return -32768 if vk in self.down else 0


def manager(hotkey="ctrl+win", gesture="both"):
    fired = []
    m = hotkeys.HotkeyManager(on_activate=lambda kind, t: fired.append(("activate", kind)),
                              on_deactivate=lambda t: fired.append(("deactivate",)),
                              on_cancel=lambda: fired.append(("cancel",)),
                              on_other_key=lambda vk: fired.append(("other", vk)), is_recording=lambda: False)
    assert m.configure(hotkey, "esc", gesture, 450, 300) is None
    m.on_extra = lambda name: fired.append(("extra", name))
    return m, fired


def play(m, events):
    """events: (vk, down) - with GetAsyncKeyState following the keyboard keys.  Returns what was swallowed."""
    down, swallowed = set(), []
    real_user32, real_dummy = hotkeys.user32, inject.send_dummy_key
    hotkeys.user32, inject.send_dummy_key = FakeUser32(down), lambda: None
    try:
        t = 1.0
        for vk, is_down in events:
            (down.add if is_down else down.discard)(vk)
            if m._on_key(vk, is_down, False, t):
                swallowed.append((vk, is_down))
            t += 0.05
    finally:
        hotkeys.user32, inject.send_dummy_key = real_user32, real_dummy
    return swallowed


@case
def paste_last_and_copy_last_shortcuts():
    m, fired = manager()
    assert m.set_extras({"paste_last": "alt+shift+z", "copy_last": "alt+shift+x"}) == []
    swallowed = play(m, [(VK_LALT, True), (VK_LSHIFT, True), (VK_Z, True), (VK_Z, True), (VK_Z, False),
                         (VK_X, True), (VK_X, False), (VK_LSHIFT, False), (VK_LALT, False)])
    assert fired == [("extra", "paste_last"), ("extra", "copy_last")], fired
    # the letters never reach the app (press, auto-repeat and release); the modifiers do
    assert swallowed == [(VK_Z, True), (VK_Z, True), (VK_Z, False), (VK_X, True), (VK_X, False)], swallowed
    # more modifiers held (Ctrl+Alt+Shift+Z is somebody else's shortcut), or just the letter: nothing
    m, fired = manager()
    m.set_extras({"paste_last": "alt+shift+z"})
    assert play(m, [(VK_LCTRL, True), (VK_LALT, True), (VK_LSHIFT, True), (VK_Z, True), (VK_Z, False)]) == []
    assert play(m, [(VK_LCTRL, False), (VK_LALT, False), (VK_LSHIFT, False), (VK_Z, True), (VK_Z, False)]) == []
    assert fired == [], fired
    # typing is counted as before, and a bad shortcut is reported, not installed
    assert m.set_extras({"paste_last": "alt+shift", "copy_last": "nonsense+q", "x": ""}) and m.extras == {}
    assert m.set_extras({"paste_last": "ctrl+win"}) and m.extras == {}                 # the dictation hotkey itself


@case
def a_mouse_button_as_the_dictation_key():
    assert hotkeys.parse_combo("mouse4") == [frozenset({MOUSE4})]
    assert hotkeys.parse_combo("ctrl + middle")[1] == frozenset({0x04})
    assert hotkeys.combo_from_vks({MOUSE5, VK_LCTRL}) == "ctrl+mouse5"
    assert hotkeys.pretty_combo("mouse4") == "Mouse button 4"
    m, fired = manager("mouse4", "hold")
    # the other side button is not ours: not swallowed, not even looked at
    assert m._on_mouse(MOUSE5, True, False, 1.0) is False and m._on_mouse(MOUSE5, False, False, 1.1) is False
    real_user32 = hotkeys.user32
    hotkeys.user32 = FakeUser32(set())                   # a swallowed button never shows as "down" to Windows
    try:
        assert m._on_mouse(MOUSE4, True, False, 2.0) is True              # held: recording, button swallowed
        assert m._on_key(VK_LSHIFT, True, False, 2.5) is False            # another key: the button stays held
        assert MOUSE4 in m.pressed
        assert m._on_mouse(MOUSE4, False, False, 3.0) is True
    finally:
        hotkeys.user32 = real_user32
    assert fired[0] == ("activate", "press") and fired[-1] == ("deactivate",), fired
    assert m.presses == 0                                # mouse buttons are not "typing"


@case
def the_mouse_hook_installs_and_leaves_again():
    # a real WH_MOUSE_LL hook for a moment, with a handler that swallows nothing
    import time
    seen = []
    hook = hotkeys.MouseHook(lambda vk, down, injected, t: seen.append(vk) and False)
    assert hook.start() and hook.running
    time.sleep(0.3)
    hook.stop()
    hook._thread.join(3)
    assert not hook._thread.is_alive() and not hook.running
    assert hook.start() and hook.running                 # and once more: start after a stop
    hook.stop()
    hook._thread.join(3)
    assert not hook._thread.is_alive()


if __name__ == "__main__":
    run()
