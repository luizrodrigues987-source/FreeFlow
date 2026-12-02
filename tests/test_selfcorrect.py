"""Spoken self-corrections resolved by rule (freeflow/selfcorrect.py).  The inputs are written the way
Whisper writes them: punctuated and capitalised."""
from _util import case, run
from freeflow.selfcorrect import resolve

FIXED = [
    # the repair repeats words of what it replaces
    ("Type 1, 2, 3, I mean 1, 3, 4.", "Type 1, 3, 4."),
    ("Move the header to the left, or rather to the right.", "Move the header to the right."),
    ("We need to call the roofer on Monday, I meant the painter on Monday, and get a quote.",
     "We need to call the painter on Monday, and get a quote."),
    ("Make the button blue. Wait, no, make it green.", "Make it green."),
    ("Send the proposal to Dana. Sorry, send it to Jake.", "Send it to Jake."),
    ("We could do Monday, actually, we could do Tuesday.", "We could do Tuesday."),
    ("We closed two deals, no wait, three deals in August.", "We closed three deals in August."),
    # a number, a name or a day replaces the last one
    ("I'll be there at 3, I mean 4 o'clock.", "I'll be there at 4 o'clock."),
    ("The budget is 5,000, no, 6,000 dollars.", "The budget is 6,000 dollars."),
    ("The meeting is at 2 PM on Thursday. I mean Friday. Can you update the invite?",
     "The meeting is at 2 PM on Friday. Can you update the invite?"),
    ("We closed 3 deals in August, I mean 4, and we expect more.", "We closed 4 deals in August, and we expect more."),
    ("The total is 5,000. No, 6,000.", "The total is 6,000."),
    ("Let's start at three, make that four.", "Let's start at four."),
    # the repair comes before "I mean"
    ("Can we change the way it shows the referred under the referral? Referrer, I mean.",
     "Can we change the way it shows the referred under the referrer?"),
    ("I've uploaded, I've made my account, I mean.", "I've made my account."),
    ("And during this, it pushes all of the other settings, all of the other buttons, I mean, to the left.",
     "And during this, it pushes all of the other buttons to the left."),
    ("And then the deposit, or the withdraw feature, I mean, would only work after they have deposited.",
     "And then the withdraw feature would only work after they have deposited."),
    ("As soon as somebody signs up for the class, or for the semester, I mean, they will receive a welcome message.",
     "As soon as somebody signs up for the semester, they will receive a welcome message."),
    # one or two words after "I mean"
    ("Make the button blue, I mean green, and move it to the left.", "Make the button green, and move it to the left."),
    # scratch that
    ("This book is called Owala. Scratch that. It's called Keyboard.", "This book is called Keyboard."),
    ("So the first step is to open the settings page and then click on the, scratch that, the first step is to "
     "restart the app.", "So the first step is to restart the app."),
    ("Tell him we can do Friday. Scratch that. I will call him myself.", "I will call him myself."),
    ("Same thing if I were to say like, oh, this book is called Owala. Scratch that. It's called keyboard. I don't "
     "want it to type out the whole sentence.",
     "Same thing if I were to say like, oh, this book is called keyboard. I don't want it to type out the whole "
     "sentence."),
    # not A, B - and two corrections in one dictation
    ("Let's make some professional mock-ups of the Tahoe. It's a 2013, or sorry, 2024 Tahoe, and then it's a 2014 "
     "Mercedes GLE 350. Sorry, not GLE, GL 350.",
     "Let's make some professional mock-ups of the Tahoe. It's a 2024 Tahoe, and then it's a 2014 Mercedes GL 350."),
    ("Send it to Dana by Friday. Sorry, not Dana, Jake.", "Send it to Jake by Friday."),
]

UNTOUCHED = [
    "I mean, it's fine, we can do it later.",
    "I actually like the new design.",
    "No, I don't think that works for us.",
    "I can't, I'm sorry, I'm busy tonight.",
    "Do you know what I mean when I say the layout feels off?",
    "Wait for the build to finish and then deploy it.",
    "Do we need it? No, we don't need it.",
    "I sent the file to Mark. Sorry, I sent the wrong one.",
    "I sent it to Mark, sorry, I should have asked first.",
    "He's nice. I mean, he's never been rude to me.",
    "It's fine, I mean it's not perfect but it works.",
    "Call the client, make that a priority.",
    "I think, actually, we should wait.",
    "I'll scratch that off the list.",
    "We tried, no, really, we did.",
    "It's weird, I mean really weird.",
    "That's not what I meant. I meant the other page.",
    "Sorry, the contract is with legal, pricing is approved, and onboarding starts on the 3rd.",
    "Is the meeting on Thursday? No, Friday.",
    "I like it. Actually, I love it.",
    "We have 3 options. Actually, the second one is the best.",
    "The demo went well, sorry, I forgot to send the notes.",
    "Yeah, no, that makes sense.",
    "Flow is the main default. Whenever I ask for stuff like this, I mean flow.",
    "Yeah, I mean, if he reschedules, I'll try, but I don't want to get hopes up.",
    "Certain memberships, and by credits I mean, either class credits or money credits.",
    "We tried Slack, Teams, I mean, everything.",
    "It's good, honestly, I mean, we could ship it today.",
    "I don't want it to type out the whole sentence. I want it to recognize that I'm trying to say keyboard.",
    # doubtful: stays as said rather than guessed
    "Let's meet on Tuesday. Actually, no, Wednesday works better.",
    "Add a new column called status, no wait, call it stage, and make it a dropdown.",
]


@case
def clear_corrections_are_applied():
    bad = [(t, want, resolve(t)[0]) for t, want in FIXED if resolve(t)[0] != want]
    assert not bad, "\n" + "\n".join(f"  said: {t}\n  want: {w}\n  got : {g}" for t, w, g in bad)


@case
def ordinary_speech_is_left_alone():
    bad = [(t, resolve(t)[0]) for t in UNTOUCHED if resolve(t)[0] != t]
    assert not bad, "\n" + "\n".join(f"  said: {t}\n  got : {g}" for t, g in bad)


@case
def lists_and_line_breaks_survive():
    text = "Here is the plan:\n1. Call Dana at 3, I mean 4.\n2. Send the deck."
    assert resolve(text)[0] == "Here is the plan:\n1. Call Dana at 4.\n2. Send the deck.", resolve(text)[0]
    assert resolve("")[0] == "" and resolve("Hello there.")[1] == []


@case
def what_changed_is_reported():
    out, changes = resolve("I'll be there at 3, I mean 4 o'clock.")
    assert len(changes) == 1 and changes[0][1] == out


if __name__ == "__main__":
    run()
