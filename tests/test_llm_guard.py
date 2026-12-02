"""The checks every AI clean-up passes before it replaces the transcript (no model needed: the outputs here
are ones the local model really produced, or cases built to the same pattern)."""
from _util import case, run
from freeflow.config import DEFAULTS
from freeflow.llm import (_tidy_output, app_kind, build_system, changed_meaning, describe_app, nothing_to_clean,
                          style_for, worth_polishing)

MUST_REJECT = [
    # it answered the question instead of cleaning it
    ("Why are you asking me to give access to these websites?",
     "I'm not asking you to give access to any websites. Please provide the text you need assistance with."),
    ("What's the best way to follow up with a cold lead?",
     "The best way to follow up with a cold lead is a short personal email."),
    # preambles and sign-offs it invented
    ("Make it like a small file so I can send it over Discord if possible.",
     "Sure, here it is formatted for easy sending over Discord:\n\nMake it like a small file so I can send it over Discord if possible."),
    ("And the icon between board and list view should be like that.",
     "And the icon between board and list view should be like that.\n\nClaude."),
    ("I don't want you to reshape the lead stages at all. I only want you to add a horizontal bar once the settings tab opens up.",
     "I don't want you to reshape the lead stages at all. I only want you to add a horizontal bar once the settings tab opens up.\n\nPlease let me know."),
    ("Anyone have a good...", "Anyone have a good suggestion?"),
    # facts changed
    ("I also want the color ID to be Home Renovations instead of Summit Renovations and the company name to be Summit Renovations too.",
     "I also want the color ID to be Home Renovations instead of Summit Renovations and the company name to be Home Renovations too."),
    ("The order is spacebar press, down arrow press, enter press, right arrow press, enter press, spacebar press, repeat this order.",
     "The order is spacebar press, down arrow press, enter press, right arrow press, enter press, spacebar press, enter press."),
    ("We closed 3 deals last month for a total of $40,000 and the next one is $12,500.",
     "We closed 3 deals last month for a total of $4,000 and the next one is $1,250."),
    ("Tell Mark we don't need the extra seats this quarter, and we can revisit pricing in January.",
     "Tell Mark we need the extra seats this quarter, and we can revisit pricing in January."),
    ("Let's meet on Thursday with Dana.", "Let's meet on Tuesday with Dana."),
    # a correction it turned around (real outputs of the local model)
    ("Move the header to the left, or rather to the right.", "Move the header to the right, or rather to the left."),
    ("Send the proposal to Dana. Sorry, send it to Jake.", "Send the proposal to Jake. Sorry, send it to Dana."),
    ("So the first step is to open the settings page and then click on the, scratch that, the first step is to restart the app.",
     "The first step is to restart the app. Scratch that, the first step is to open the settings page and then click on the."),
]

MUST_ACCEPT = [
    ("so um i think we should uh move the meeting to thursday thursday afternoon works better for me thanks",
     "I think we should move the meeting to Thursday. Thursday afternoon works better for me. Thanks."),
    ("hey what time is the game tonight", "Hey, what time is the game tonight?"),
    ("oh today is wednesday oh i mean it's tuesday actually can we meet at three no wait at four",
     "Today is Tuesday. Can we meet at four?"),
    ("we need milk eggs and bread new line and call the plumber", "We need milk, eggs and bread.\nAnd call the plumber."),
    ("I was thinking we could move the call to Thursday because Wednesday is packed, thanks",
     "I was thinking we could move the call to Thursday because Wednesday is packed. Thanks."),
    ("the meeting is at 5.30 and it costs $40,000", "The meeting is at 5:30, and it costs $40,000."),
    ("first we finish the deck second we send the invoice to Mark",
     "1. Finish the deck.\n2. Send the invoice to Mark."),
    ("I can't, I'm sorry, I'm going to the Rams game tonight.", "I can't, I'm sorry, I'm going to the Rams game tonight."),
    ("we do not need it", "We don't need it."),
    # corrections the rules left for the model, resolved the right way
    ("Let's meet on Tuesday. Actually, no, Wednesday works better.", "Let's meet on Wednesday."),
    ("Add a new column called status, no wait, call it stage, and make it a dropdown.",
     "Add a new column called stage, and make it a dropdown."),
]


@case
def rejects_answers_inventions_and_changed_facts():
    for text, out in MUST_REJECT:
        assert _tidy_output(text, out) == text, ("accepted", text, out, changed_meaning(text, out))


@case
def accepts_real_clean_ups():
    for text, out in MUST_ACCEPT:
        assert _tidy_output(text, out) == out, ("rejected", text, out, changed_meaning(text, out))


@case
def apologies_no_longer_loosen_the_guard():
    text = ("Sorry, the contract is with legal, pricing is approved, signatures are due by Friday, "
            "and onboarding starts on the 3rd.")
    assert _tidy_output(text, "Sorry, the contract is with legal and pricing is approved.") == text


@case
def quotes_of_the_text_stay():
    text = '"Hell yeah," he said, "let\'s go."'
    assert _tidy_output(text, text) == text
    assert _tidy_output("hello there friend", '"Hello there, friend."') == "Hello there, friend."


@case
def the_model_never_sees_window_titles():
    assert describe_app("Slack.exe", "Kirsty Moreau (DM) - Acme - Slack") == "a chat message"
    assert describe_app("claude.exe", "Claude").startswith("a message to an AI assistant")
    assert describe_app("chrome.exe", "Inbox (3) - someone@example.com - Gmail") == "an e-mail or a note"
    assert describe_app("chrome.exe", "Some page") == ""
    system = build_system("clean", describe_app("Slack.exe", "Kirsty Moreau (DM) - Slack"), local=True)
    assert "Kirsty" not in system and "chat message" in system


@case
def style_per_kind_of_app():
    assert app_kind("Slack.exe", "general - Slack") == "chat" and style_for(DEFAULTS, "Slack.exe") == "casual"
    assert style_for(DEFAULTS, "chrome.exe", "Deal - HubSpot - Google Chrome") == "formal"
    assert style_for(DEFAULTS, "claude.exe", "Claude") == "light"
    assert style_for(DEFAULTS, "chrome.exe", "Weather") == "clean"                     # other: the general style
    cfg = dict(DEFAULTS, polish_style="casual", polish_style_per_app={"chat": "", "ai": "formal"})
    assert style_for(cfg, "Slack.exe") == "casual" and style_for(cfg, "claude.exe") == "formal"
    assert "Change as little as possible" in build_system("light", "", local=True)


@case
def the_light_style_keeps_every_word():
    # real outputs of the local model in the "light" (punctuation only) style
    for text, out in [
        ("Creamy images of everything else make like a nice image of the bridge.",
         "Crispy images of everything else make like a nice image of the bridge."),
        ("Yeah, I think it's down right now.", "Yeah, it's down right now."),
        ("Hey, Kevin, sorry that demo didn't exhale. She doesn't have a company.",
         "Hey, Kevin, sorry that demo didn't work. She doesn't have a company."),
        ("This is going to allow people to create plugins with different fonts, different colors, different vibes, "
         "and all that stuff.",
         "This is going to allow people to create plugins with different fonts, different colors, and all that stuff."),
    ]:
        assert _tidy_output(text, out, "light") == text, ("accepted", out, changed_meaning(text, out, strict=True))
    for text, out in [
        ("okay um we're kind of changing the way it works and i want you to tell me what we need to do",
         "Okay, we're kind of changing the way it works, and I want you to tell me what we need to do."),
        ("the the meeting is on on friday at three", "The meeting is on Friday at three."),
        ("make the animation 25 percent slower", "Make the animation 25% slower."),
        ("I'll be there at 3, I mean 4 o'clock.", "I'll be there at 4 o'clock."),
    ]:
        assert _tidy_output(text, out, "light") == out, ("rejected", out, changed_meaning(text, out, strict=True))
    # the other styles may still fix one word in a sentence
    text = "Hoping up a new clinic in the spring with the same team as before."
    out = "Hoping to open a new clinic in the spring with the same team as before."
    assert _tidy_output(text, out, "clean") == out, changed_meaning(text, out)


@case
def clean_text_is_not_sent_to_the_model():
    for t in ("Do this for me, please.", "Can we update the MD to this new business model?",
              "I like the background, but I'm not a huge fan of the actual look.",
              "Start it up so I can see it."):
        assert nothing_to_clean(t, "light") and nothing_to_clean(t, "clean"), t
        assert not worth_polishing(t, DEFAULTS, "light"), t
    needs = [
        "okay i want you to tell me what we need to do to kind of pivot into this direction",      # no punctuation
        "We closed the deal. and then we went home.",                                              # lower-case start
        "Let's start our, let's start the what we can start now.",                                 # false start
        "The needs of the business business are different.",                                       # stutter
        "Let's meet on Tuesday. Actually, no, Wednesday works better.",                            # open correction
        "A few things before Friday, finish the deck, send the invoice and book the flights.",     # a list
        "I think we should go with the first option because it is cheaper and it is faster and it also gives us "
        "more room to grow later on when the team gets bigger than it is today.",                  # a run-on
    ]
    for t in needs:
        assert not nothing_to_clean(t, "light"), t
    # word fillers: the light style keeps them, the others have them removed
    t = "It was, like, really good, you know."
    assert nothing_to_clean(t, "light") and not nothing_to_clean(t, "clean")
    assert not nothing_to_clean("Do this for me, please.", "formal")                               # formal rewrites
    assert worth_polishing("Do this for me, please.", dict(DEFAULTS, polish_only_when_needed=False), "light")
    listed = "\n".join(["Here is the plan:", "1. Call Dana at 4.", "2. Send the deck."])
    assert not worth_polishing(listed, DEFAULTS, "clean")


if __name__ == "__main__":
    run()
