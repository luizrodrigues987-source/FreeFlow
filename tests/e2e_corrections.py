"""Spoken corrections through the whole text path: the rules (freeflow/selfcorrect.py), then the real local
text model with FreeFlow's guard, in every clean-up style.  The inputs are written the way Whisper writes
them.  What matters: every clear correction comes out corrected, ordinary speech keeps its words, and the
model never turns a correction around."""
import logging
import sys

from _util import ROOT  # noqa: F401
from freeflow import llm, selfcorrect
from freeflow.config import DEFAULTS

logging.basicConfig(level=logging.ERROR)
cfg = dict(DEFAULTS)
L = llm.LocalLLM(cfg)
if not llm.ollama_version(L.url):
    print("SKIPPED: Ollama is not running")
    sys.exit(0)
L.ready = True

# (dictated, must contain, must not contain)
FIX = [
    ("Type 1, 2, 3, I mean 1, 3, 4.", ["1, 3, 4"], ["1, 2, 3", "mean"]),
    ("This book is called Owala. Scratch that. It's called Keyboard.", ["Keyboard"], ["Owala", "cratch"]),
    ("Can we change the way it shows the referred under the referral? Referrer, I mean.", ["referrer"], ["referral", "mean"]),
    ("I've uploaded, I've made my account, I mean.", ["made my account"], ["uploaded", "mean"]),
    ("Send the proposal to Dana. Sorry, send it to Jake.", ["Jake"], ["Dana"]),
    ("The budget is 5,000, no, 6,000 dollars.", ["6,000"], ["5,000"]),
    ("Make the button blue. Wait, no, make it green.", ["green"], ["blue", "Wait"]),
    ("Move the header to the left, or rather to the right.", ["right"], ["left"]),
    ("I'll be there at 3, I mean 4 o'clock.", ["4"], ["3", "mean"]),
    ("We need to call the roofer on Monday, I meant the painter on Monday, and get a quote.", ["painter", "quote"], ["roofer"]),
    ("So the first step is to open the settings page and then click on the, scratch that, the first step is to restart the app.",
     ["restart"], ["settings", "cratch"]),
    ("The meeting is at 2 PM on Thursday. I mean Friday. Can you update the invite?", ["Friday", "invite"], ["Thursday", "mean"]),
    ("As soon as somebody signs up for the class, or for the semester, I mean, they will receive a welcome message.",
     ["semester", "welcome"], ["class", "mean"]),
    ("It's a 2013, or sorry, 2024 Tahoe, and then it's a 2014 Mercedes GLE 350. Sorry, not GLE, GL 350.",
     ["2024", "GL 350"], ["2013", "GLE", "orry"]),
]
KEEP = [
    ("I mean, it's fine, we can do it later.", ["fine", "later"], []),
    ("I actually like the new design.", ["like the new design"], []),
    ("No, I don't think that works for us.", ["don't think"], []),
    ("I can't, I'm sorry, I'm busy tonight.", ["sorry", "busy"], []),
    ("Do you know what I mean when I say the layout feels off?", ["what I mean", "?"], []),
    ("I sent the file to Mark. Sorry, I sent the wrong one.", ["Mark", "wrong one"], []),
    # in doubt: both halves must still be there, in the order they were said - or the right one alone
    ("Let's meet on Tuesday. Actually, no, Wednesday works better.", ["Wednesday"], ["Wednesday. Actually, no, let's make it Tuesday"]),
]
STYLES = [("light", llm.describe_app("claude.exe", "Claude")), ("clean", ""),
          ("casual", "a chat message"), ("formal", "an e-mail or a note")]


def ok(out, must, must_not):
    low = out.lower()
    return all(m.lower() in low for m in must) and not any(m.lower() in low for m in must_not)


bad = 0
for style, ctx in STYLES:
    wrong = []
    for text, must, must_not in FIX + KEEP:
        ruled, _ = selfcorrect.resolve(text)
        try:
            out = L.polish(ruled, style, ctx) if not llm.too_short_to_polish(ruled) else ruled
        except llm.PolishError:
            out = ruled
        if not ok(out, must, must_not):
            wrong.append((text, ruled, out))
    print("  %-4s %-7s %d of %d as expected" % ("ok" if not wrong else "FAIL", style, len(FIX + KEEP) - len(wrong), len(FIX + KEEP)))
    for text, ruled, out in wrong:
        print("         said : %r\n         rules: %r\n         final: %r" % (text, ruled, out))
    bad += len(wrong)
print("CORRECTIONS OK" if not bad else f"CORRECTIONS: {bad} not as expected")
sys.exit(1 if bad else 0)
