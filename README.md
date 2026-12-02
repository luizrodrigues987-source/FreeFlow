# FreeFlow

Private, local voice dictation for Windows, in the style of Wispr Flow.
Hold a hotkey, talk, release: the text is transcribed on your own GPU and typed
into whatever app has the cursor.

## Download

- **Full package (Windows 10/11, 64-bit, no install needed):**
  https://github.com/luizrodrigues987-source/FreeFlow/releases/latest - grab `FreeFlow-<version>-win64.zip`
  (about 1.2 GB), unzip anywhere, run `FreeFlow.exe`.
- **Already have FreeFlow?** It updates itself (tray > "Check for updates", `Update FreeFlow.bat` in its
  folder, or automatically at start-up). Very early packages without the self-updater: download
  https://github.com/luizrodrigues987-source/FreeFlow/releases/latest/download/Upgrade-FreeFlow.bat into the
  FreeFlow folder and double-click it; it fetches the current package (1.2 GB) and swaps it in.

## What it does

- **Hotkey** (default `Ctrl + Win`). Hold it and speak; release to insert the text. **Double-tap** it for
  hands-free dictation; a single press (or `Esc`) ends it. Normal shortcuts such as Ctrl+C / Ctrl+V and
  Ctrl+Win+Arrow are not affected. Settings > General also offers hold-only and double-tap-only modes.
- Soft chimes mark the start and end of a dictation (volume adjustable in Settings).
- **Smart target**: the text goes to the window you started dictating in, even if you click elsewhere
  while talking. If the window in front clearly cannot take text (the desktop, a file list, a web page
  without a focused field, a button), the text goes to the last window you dictated into, which is brought
  to the front; the indicator shows a "-> Claude" style hint - but only if you dictated there within the
  last 15 minutes; otherwise the text is pasted into the window in front anyway and also left on the
  clipboard. Windows that give no accessibility information (games, chat apps with the focus on a pane)
  always keep the text. If the window you dictated into was closed while the text was being transcribed,
  or keys are still held down when it is ready (Ctrl+V would become Win+Ctrl+V), nothing is typed: the text
  is left on the clipboard and a notice says so.
- **Your clipboard is left alone**: the previous clipboard text is put back after a paste, unless you copied
  something new in the meantime, also when two dictations follow each other quickly. Pasted dictations are
  kept out of Windows' clipboard history (Win+V) and the cloud clipboard.
- **Games**: for games listed under Settings > Formatting > "Game chat: open first" (League of Legends by
  default) FreeFlow presses Enter to open the chat (so start with the chat box closed), types the text as
  Unicode characters, which reach text boxes only and can never trigger abilities, and leaves you to press
  Enter to send; list the game under "send after" as well to send automatically. "Insert by" offers a slow
  Ctrl+V chord or real keystrokes for games that ignore Unicode input. Chat messages are one line: line
  breaks become spaces. Game chat skips the AI clean-up (the small model once turned "you are being
  useless" into "I am being useless"); the rule-based clean-up still runs.
- **League vocabulary**: for game chat, Whisper is primed with League jargon, common items, runes and the
  hardest champion names (gank, kite, peel, inhib, Baron Nashor, Atakhan, Zhonya's, Kai'Sa, Cho'Gath ...),
  and the result is corrected the way players write it: acronyms (ADC, AoE, gg wp), known mishearings
  (Barron -> Baron, Harold -> Herald, gang mid -> gank mid, in hip -> inhib) and all 173 champion names
  in their official spelling (kaisa -> Kai'Sa, shin zao -> Xin Zhao, Tryndamir -> Tryndamere). The
  champion list refreshes itself from Riot's Data Dragon once a week. On spoken test sentences the exact
  match rate went from 7/16 to 12/16. Settings > Formatting: switch it off, or add your own game words
  (teammates' names, more champions). See `freeflow/gamevocab.py`. Games are never asked accessibility
  questions (a League match once kept FreeFlow waiting 30 s for an answer), and any other window gets half
  a second to describe its focused control before the text simply stays where you are. For games that
  only react to real keystrokes, add the exe under "Always type in" and FreeFlow types with hardware scan codes. A game running
  as administrator hides its keystrokes from FreeFlow unless FreeFlow runs as administrator too; the
  indicator is not visible over exclusive-fullscreen games.
- Settings are saved when you click Apply or close the window. The window grows with Windows' display
  scaling (125-200%) but never beyond the screen; pages that do not fit scroll.
- **Local transcription** with faster-whisper (`large-v3-turbo` on the RTX 3070, about 0.3 s per sentence).
  Optional cloud engines (OpenAI, Groq) if you ever want them.
- **Mutes your speakers while you dictate** and unmutes them when you stop. Skips the mute automatically
  when the default output looks like headphones or a headset (Arctis, etc.).
- **Mutes your microphone per app** while you dictate: Discord (and any other program you list) receives
  silence during the dictation and gets its microphone back afterwards. Nothing else on the PC is affected.
- **Clean-up**: removes "um / uh", supports "new line" / "new paragraph" / "bullet point", custom
  replacements (e.g. "my email" -> your address), vocabulary hints for names.
- **Automatic lists**: "I need three changes. One, ... Two, ... Three, ..." (or "first ... second ...",
  "number one ...") becomes an intro line plus a numbered list. Un-numbered enumerations that are clearly
  a list ("a few things: ..., then ..., and also ...") are turned into bullet points by the local model.
- **Sentence structuring** (like Wispr Flow's auto-edits): a small language model running locally through
  Ollama (Qwen 2.5 3B by default, Gemma 3 4B also installed) turns run-on speech into punctuated sentences
  and paragraphs and drops repeated words and false starts, in well under a second on the GPU.
  On by default when Ollama is installed ("Auto"); Claude or OpenAI can be used instead with an API key.
  The style depends on where the text goes (Settings > Formatting > "Style per kind of app"): chat
  messages (Slack, Discord, Teams) casual, e-mails and CRM notes (Gmail, Outlook, HubSpot) formal,
  messages to AI assistants (Claude, ChatGPT, code editors) a light touch - punctuation and fillers only,
  every word kept - and everything else the general style.
  The model is only asked when there is something to do: Whisper already writes punctuation and
  capitals, so a short, properly punctuated dictation with no stutter, false start, list or open
  correction (about four out of five) goes in as heard - faster, and nothing can be reworded
  (Settings > Formatting > "Only ask the AI when the text needs it"; the formal style always asks).
  In the light style the check below is absolute: no word may be added, swapped or dropped.
  Every result is checked before use: a rewrite that changes the length a lot, drops content words,
  moves words around,
  adds words of its own (an answer to a question you dictated, a preamble, "please", "let me know", a
  sign-off), changes a number, a name, a negation ("don't need" -> "need") or who is speaking, or turns a
  question into a statement, is discarded and the plain transcript is used. The model is only told what
  kind of text it is (a chat message, an e-mail, a message to an AI assistant), never the window title,
  which holds contact names and e-mail subjects.
  The model stays in memory (about 2.5 GB of video memory; Settings > Formatting > "Keep the local model
  in memory"), because loading it again takes 5-20 s and dictations are often hours apart. Should Ollama
  have dropped it anyway (it restarts when it updates itself), it is loaded in the background as soon as
  a recording starts and by a check every five minutes, and a clean-up that has not started to answer
  within about 2.5 s (`polish_first_token_s`) is skipped: the plain transcript is inserted at once rather
  than late. When Ollama's server is gone altogether (its own updater closes it when it installs a new
  version), FreeFlow starts it again in the background - at the first dictation that finds it missing or
  at the five-minute check - and dictations made meanwhile go in without the clean-up, without waiting.
- **Island indicator**: a small round-ended pill sits at the bottom centre of the screen all the time and
  expands with a short animation while you dictate (bars that swing with your voice thanks to automatic
  gain, then dots while transcribing, then a check mark; purple bars mean hands-free). Click it to start
  or stop hands-free dictation, right-click for Settings. Settings > General can switch it to "only
  while dictating". With several monitors it sits on the monitor of the window in front (the mouse's
  monitor on the desktop) and, during a dictation, on the monitor of the window that gets the text. It
  checks its own window once a second and puts itself back when something hid or moved it ("Show
  desktop" minimising it, a display change, another window taking the top spot). The first repair of
  each kind is logged, repeats only every ten minutes with a count.
- **The window in front as a backup**: when a dictation starts, FreeFlow reads the text of the window
  that will receive it through Windows accessibility (locally; nothing is stored or sent) and picks out
  the names on it (the contact on a HubSpot page, the person an e-mail is addressed to, names in the
  title, the parts of e-mail addresses) and its topic words (distinctive words that recur on the page,
  such as "pavers" or "stucco"; everyday English is ignored with the help of a 5,000-word frequency
  list). What you said decides, not what is on the screen: the transcript is made without those words.
  Only a word in doubt is then compared with them - one Whisper itself gave a low probability, or a
  name that has exactly the sounds of a name on the page in another spelling ("Myron" / "Miren",
  "Applebaum" / "Apelbaum") - and even then nothing is swapped blindly: that stretch of audio is heard
  a second time (about 0.3 s) with the page's word as a hint, and the word changes only if Whisper then
  writes it. "Christy" stays "Christy" on Kirsty's page, "update" never becomes "updater", and an
  ordinary word that was heard confidently is never touched. Settings > Transcription switches it off.
- **Self-corrections**: "I'll be there at 3, I mean 4 o'clock" comes out as "I'll be there at 4 o'clock."
  This is done by rule (`freeflow/selfcorrect.py`), before and without the text model, so it also works
  with the AI clean-up off. A cue ("I mean", "I meant", "no wait", "or rather", "or sorry", "sorry",
  "no", "actually", "make that") only counts when the repair visibly lines up with what came before:
  it repeats words ("to the left, or rather to the right"), a number, name or day replaces the last one
  ("on Thursday. I mean Friday."), one or two words follow "I mean" ("blue, I mean green"), the repair
  comes first ("for the class, or for the semester, I mean, ..."), or you say "not A, B". "I mean, it's
  fine", "Sorry, I sent the wrong one" and anything else in doubt stays exactly as said. Settings >
  Formatting switches it off.
- **Learns how you speak**: corrections become rules. Right after a bad dictation, hold the hotkey and
  say "correction" followed by the right words ("correction: start localhost"): the wrong text is taken
  back (undo, if you have not typed since), the fix is inserted, and "loco host -> localhost" is learned.
  A few words are enough: "correction: enforced" right after "... very loosely informed." replaces just
  the word that sounds like it. "Correction" has to fit the previous dictation (made within ten minutes);
  a sentence that merely starts with the word is inserted as said.
  Fixing the words by typing teaches it too: for a couple of minutes after each insertion FreeFlow reads
  the text box it pasted into (through Windows accessibility, never keystrokes), and once you have
  changed a word of the inserted text and stopped typing for three seconds, or the moment you press
  Enter to send, the change is noted; text you add is ignored, a further dictation into the same box
  extends the watched text, and a sent message ends the watch. Dictating the same sentence again works
  the same way. A typed or re-dictated fix becomes a rule the second time it happens: a real mishearing
  comes back, while rewording a sentence is a one-off. Any entry under Settings > History can be
  corrected by hand. Rules are applied to every later transcript in one pass (a rule's result is never
  changed again by another rule, and "low" never touches "high-low"), and the learned words are
  whispered to the speech model so it hears them right in the first place. Only fixes that look like
  mishearings are learned at all: not a change of grammar ("email" -> "emailed"), not added or dropped
  words, not ordinary English words on both sides ("sides" -> "slides"), and, unless you said
  "correction", not a single ordinary word that would then change everywhere ("low" -> "lol"). Rules
  learned before this check existed and failing it were retired once (kept in `learned.json` under
  "retired" and listed in the log). Settings > Learning lists the rules (heard as / should be / how /
  used) and lets you remove or add them; a rule you add there yourself is never second-guessed.
- **"Scratch that"**: dictated on its own, it takes the last dictation back (undo), as long as you have
  not typed since, are still in the same window and it is less than three minutes old. A "scratch that"
  inside a dictation drops the sentence before it ("Tell him Friday. Scratch that. I will call him
  myself."), keeping its lead-in when the repair re-uses a word ("This book is called Owala. Scratch
  that. It's called Keyboard." becomes "This book is called Keyboard.").
- **Copy last dictation** (tray menu): the last dictation goes on the clipboard again, for when it landed
  in the wrong place.
- **Paste last / copy last by shortcut**: `Alt+Shift+Z` inserts the last dictation again where the cursor is
  now, `Alt+Shift+X` puts it on the clipboard. Change them or clear them under Settings > General.
- **Mouse buttons as the hotkey**: `mouse3` (the wheel button), `mouse4` and `mouse5` (the side buttons) can
  be the dictation hotkey or one of the shortcuts, alone or with a key (`mouse4`, `ctrl+mouse5`); "Record
  keys…" picks them up too. A button used this way no longer does its usual job (Back / Forward). The
  mouse hook that this needs is only installed while a mouse button is actually in use.
- **Spoken punctuation**: "comma", "question mark", "exclamation mark / point", "colon", "semicolon",
  "full stop" and - only where it cannot be a noun - "period" become the mark ("Yes, exclamation mark."
  -> "Yes!"). A sentence about a mark keeps the word ("remove the comma", "the billing period", "we're not
  doing it, period").
- **"Press enter"** (off by default, Settings > Formatting): a dictation that ends with "press enter" is
  inserted without those words and sent with the Enter key. "Type your name and press enter" is an
  instruction and stays as it is.
- **Chat endings** (off by default): in chat apps the final full stop can be left out and the message
  written in lower case. Only capitals and that one mark change, never a word.
- **Snippets** (Settings > Snippets): say a phrase, get a saved text - a link, an address, a template of
  several lines. The phrase alone inserts just the text; inside a sentence it is replaced in place. The
  text is inserted after the AI clean-up, so it always arrives exactly as saved.
- **Undo the AI clean-up** (tray menu): puts the last dictation back the way it was heard. If you typed
  since, the text as heard goes on the clipboard instead.
- **Statistics** (Settings > Stats, tray menu): words dictated, words per minute, time saved against
  typing, streak, the last 14 days and the apps the words went to. Counts only, kept on this PC.
- Dictations can be up to 20 minutes long (Settings > General > "Max recording").
- Tray icon, history, start-with-Windows, crash-safe unmuting.

## Running it

- FreeFlow starts with Windows and runs silently in the background (purple mic icon in the tray).
  Use the **FreeFlow** desktop shortcut or `FreeFlow.vbs` to start it by hand; neither opens a window.
- `FreeFlow.bat` does the same but flashes a console for a moment. `Troubleshoot (console).bat` keeps a
  console open with verbose logging; only use it when something is wrong.
- Double-click the tray icon (or right-click -> Settings) to change the hotkey, muting rules, model, etc.
- Command line switches (e.g. `wscript FreeFlow.vbs --restart`): `--quit`, `--restart` (clean restart,
  useful after editing the code), `--autostart on|off`.

Quit the original Wispr Flow while using FreeFlow: both react to `Ctrl + Win`.

## Sharing it (standalone package)

`build_exe.bat` (or `.venv\Scripts\python.exe build_exe.py`) builds `dist\FreeFlow\FreeFlow.exe`, a
self-contained copy that needs no Python on the other PC, and zips it as `dist\FreeFlow-<version>-win64.zip`
(also copied to the Desktop). The zip includes the CUDA libraries (about 1.5 GB unpacked), a
`README-FreeFlow.txt` for the recipient and the source code. Add `--cpu-only` for a much smaller package
without GPU support. The recipient unzips it anywhere, runs `FreeFlow.exe`, and installs Ollama separately
if they want sentence structuring.

## Updating friends' installations

The packaged FreeFlow updates itself from the GitHub release: at start-up and then every day at 05:00
(`update_time`; `update_interval_hours` applies when the time is left empty) it downloads the small
`FreeFlow-update-latest.zip` (about 120 KB), and when that code is newer than what is installed it stages
it in `%APPDATA%/FreeFlow/update` and restarts. A PC that was asleep at that time checks as soon as it wakes. A restart
found by the daily check waits for a quiet moment: no dictation for ten minutes, no typing for five, no
settings window, no game in front. Friends can also double-click `Update FreeFlow.bat` in
their FreeFlow folder, use the tray menu's "Check for updates", or the button in Settings > About
(where the automatic check can be switched off). An update whose code does not compile is not
installed; one that fails to start is set aside automatically (the reason goes to
`%APPDATA%/FreeFlow/update-failure.log`), the built-in code runs, and that revision is not installed again.
The restart passes the running FreeFlow's process id to its successor, which closes it and takes over
(before revision 2026-10-29 the successor stopped at "FreeFlow is already running" and the update only
took effect at the next sign-in).

`Upgrade-FreeFlow.bat` (a 5 KB batch file, also a release asset) upgrades *any* installation, including
the first packages that cannot update themselves: it finds the install (folder, running process or the
start-up entry), downloads the latest full package from GitHub, mirrors it into place and restarts.

Updates are signed. `build_update.py` signs every zip with an Ed25519 key kept outside the project at
`%USERPROFILE%\.freeflow\update-signing.key` (`freeflow/signing.py`, plain Python because the packaged
exe has no crypto library), and installed copies accept an update only when the signature matches
`UPDATE_PUBLIC_KEY` in `freeflow/updater.py` - a hijacked download link or a changed `update_url` cannot
make them run other code. **Back that key file up** (password manager, USB stick): without it no further
update can be installed by anyone, only a new full package would help. The build refuses to run when
the key is missing or does not match; `build_update.py --new-key` creates one for a new set-up.

To publish an update: run `build_update.bat`, then upload the zip to the release twice (its revisioned
name and `FreeFlow-update-latest.zip`), e.g.
`gh release upload v1.1.0 dist\FreeFlow-update-r<rev>.zip dist\FreeFlow-update-latest.zip --clobber`.
Updates only carry FreeFlow's own code: a new third-party dependency or a new version number needs a
full package (`build_exe.bat`, then `gh release create v<ver> ...`); the app tells users when that is
the case and links to the release page.

Before publishing, run the tests: `.venv\Scripts\python.exe tests\run_all.py --all` (see below).

## Tests

`tests/` holds plain Python scripts (no extra packages): `tests\run_all.py` runs the unit tests in a few
seconds - learning rules, the window-context backup, the AI clean-up checks, the rule-based clean-up, the
hotkey and clipboard logic with the system calls replaced. `--all` adds the end-to-end checks: the whole app
with a scripted speech engine against a real text box (`e2e_app.py`), the restart that installs an update
(`e2e_update_restart.py`), the island on two monitors (`e2e_overlay.py`), the real local model
(`e2e_ollama.py`), real speech through Whisper (`e2e_audio.py`) and the packaged `FreeFlow.exe` running the
current code (`exe_checks.py`, which is what tells whether an update is safe to publish). They use their
own config (hotkey Ctrl+Alt+Shift+F9, no muting) and never touch the FreeFlow that is running.

## Setup on another PC

Run `setup.bat` (needs Python 3.10+). It creates `.venv` and installs everything from `requirements.txt`,
including the CUDA libraries. The speech model (about 1.6 GB) is downloaded automatically on first use.

## Files

| Path | Purpose |
|------|---------|
| `freeflow/app.py` | main state machine (hotkey -> record -> mute -> transcribe -> type) |
| `freeflow/hotkeys.py` | low-level keyboard hook, hotkey parsing |
| `freeflow/audioctl.py` | speaker mute + per-app microphone mute (Windows Core Audio) |
| `freeflow/recorder.py` | microphone capture |
| `freeflow/transcribe.py` | faster-whisper / OpenAI / Groq engines |
| `freeflow/postprocess.py` | filler removal, voice commands, replacements |
| `freeflow/gamevocab.py` | League of Legends vocabulary for game chat (Whisper prompt, corrections, champion names) |
| `freeflow/learning.py` | learned corrections: "correction ..." command, re-dictations, History edits -> rules + Whisper vocabulary |
| `freeflow/editwatch.py` | watches the text box after an insertion (UI Automation) and learns words fixed by typing |
| `freeflow/context.py`, `commonwords.py` | names and topic words of the window in front: a backup for doubtful words, confirmed by a second listen |
| `freeflow/llm.py` | AI clean-up (local Ollama, Claude, OpenAI), its checks, style per kind of app |
| `freeflow/selfcorrect.py` | spoken self-corrections by rule ("at 3, I mean 4") |
| `freeflow/stats.py` | usage statistics (counts only, `stats.json`) |
| `freeflow/updater.py`, `signing.py` | signed code updates from the GitHub release (Ed25519) |
| `freeflow/inject.py` | clipboard paste or keystroke typing into the focused app |
| `freeflow/overlay.py`, `tray.py`, `settings_ui.py` | UI |
| `tests/` | unit and end-to-end tests (`run_all.py`) |
| `%APPDATA%\FreeFlow\` | `config.json`, `history.jsonl`, `learned.json`, `freeflow.log` (5 MB x 5) |

## Notes

- Muting works through the Windows audio session API, the same mechanism as the Volume Mixer. Windows
  remembers per-app mute states, so FreeFlow records what it muted and restores it even after a crash
  (`mute_state.json`); an app that is not running yet when FreeFlow starts (Discord at sign-in) is
  unmuted at the next dictation.
- The speaker mute only touches the *default* playback device, so virtual cables and voice changers
  keep working.
- Everything runs locally unless you switch on a cloud engine or AI polish in Settings.
- When Ollama is installed but not running yet, FreeFlow starts `ollama serve` itself in a hidden console
  (never with "no console": Ollama's model runner would then open a console window every time a model
  loads) and keeps retrying for a quarter of an hour after sign-in, since the Ollama tray app usually
  starts a little later than FreeFlow. Ollama's own updater closes that server when it installs a new
  version; FreeFlow notices at the next dictation or within five minutes and starts it again.
- The keyboard hook runs on a high-priority thread and re-installs itself when Windows called it late
  (a busy game can make Windows drop slow hooks without notice); such late calls are logged as warnings,
  and so is any dictation start that took longer than 0.4 s, with a breakdown of where the time went.
