"""Spoken self-corrections, by rule: "at 3, I mean 4" -> "at 4".

The small local text model cannot be trusted with this (measured on Whisper-style text: 2-4 of 14 corrections
right, and it sometimes swaps the two halves), so the unmistakable cases are resolved here, before the model
sees the text, and everything doubtful stays exactly as it was said.

A correction has three parts: what was said first (X), a cue ("I mean", "no wait", "scratch that", "sorry")
and the repair (Y).  The cue alone proves nothing - "I mean, it's fine" and "Sorry, I sent the wrong one" are
ordinary speech - so a cue only counts when the repair visibly lines up with what came before it:

  retrace     the repair starts by repeating words of X      "to the left, or rather to the right"
  same kind   a number / name / day replaces the last one    "at 3, I mean 4 o'clock", "on Thursday. I mean Friday."
  fragment    one or two words after "I mean" / "or rather"  "the referral? Referrer, I mean."
  not A, B    "... GLE 350. Sorry, not GLE, GL 350."
  scratch     "scratch that" drops the sentence before it (keeping its lead-in when the repair re-uses a word)
"""
from __future__ import annotations

import re
from typing import List, NamedTuple, Optional, Tuple

_TOKEN = re.compile(r"\d[\d,.:]*\d(?![A-Za-z])|[A-Za-z0-9][A-Za-z0-9'’\-]*")


class Tok(NamedTuple):
    text: str
    low: str
    start: int
    end: int


_SCRATCH = [("scratch", "that"), ("strike", "that"), ("let", "me", "rephrase", "that"), ("let", "me", "rephrase"),
            ("let", "me", "start", "over")]
_STRONG = [("i", "mean"), ("i", "meant"), ("no", "wait"), ("wait", "no"), ("actually", "no"), ("no", "actually"),
           ("or", "rather"), ("or", "sorry"), ("or", "actually"), ("make", "that"), ("i", "should", "say")]
_WEAK = [("sorry",), ("no",), ("actually",), ("wait",), ("rather",)]
_CUES = sorted([(c, "scratch") for c in _SCRATCH] + [(c, "strong") for c in _STRONG] + [(c, "weak") for c in _WEAK],
               key=lambda x: -len(x[0]))
_LEAD = {"oh", "well", "uh", "um", "ah"}                 # "oh, I mean ..." - part of the cue
_FRAGMENT_CUES = {("i", "mean"), ("i", "meant"), ("or", "rather")}
_TYPED_ONLY_CUES = {("make", "that"), ("i", "should", "say")}

_FUNCTION = set("""a an the this that these those my your his her its our their to of in on at by for with from into
    about as and or but so if then than i you he she it we they me him them us i'm i've i'll i'd you're you've you'll
    he's she's it's we're we've we'll they're they've that's there's is are was were be been am do does did have has
    had will would can could should may might must not no just also there here what which who when where how
    let's""".split())
# one or two words after "I mean" that comment on the sentence instead of replacing its end
_NOT_A_REPAIR = set("""really obviously seriously honestly literally totally basically clearly exactly right yeah yes
    no though anyway whatever kind sort like maybe probably actually well okay ok sure come on wow it that this so
    technically essentially personally""".split())
_NUMBER_WORDS = set("""two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen
    seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand million""".split())
_WEEKDAYS = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "today", "tomorrow",
             "yesterday", "tonight"}
_MONTHS = {"january", "february", "march", "april", "june", "july", "august", "september", "october", "november",
           "december"}
_CLAUSE_STARTERS = set("""i you he she it we they and but so then because which there this that i'm i've i'll you're
    he's she's it's we're we've we'll they're they've that's there's if when also""".split())
_SUBORDINATORS = {"when", "whenever", "if", "by", "what", "where", "with", "because", "since", "while", "and", "so",
                  "but", "like"}
MAX_SPAN = 8            # a correction replaces something just said, never half a paragraph
WINDOW = 14             # how far back in the sentence the start of the repair is looked for


def _tokens(line: str) -> List[Tok]:
    return [Tok(m.group(0), m.group(0).lower().replace("’", "'"), m.start(), m.end()) for m in _TOKEN.finditer(line)]


def _gap(line: str, toks: List[Tok], k: int) -> str:
    """The text between token k-1 and token k (k = len: after the last token; 0: before the first)."""
    a = toks[k - 1].end if k > 0 else 0
    b = toks[k].start if k < len(toks) else len(line)
    return line[a:b]


def _ends_sentence(gap: str) -> bool:
    return bool(re.search(r"[.!?…]", gap))


def _breaks_clause(gap: str) -> bool:
    return bool(re.search(r"[,;:.!?…—–]|\s-\s", gap))


def _kind(line: str, toks: List[Tok], k: int) -> str:
    """number | day | month | name | '' for token k."""
    t = toks[k]
    if t.text[0].isdigit() or t.low in _NUMBER_WORDS:
        return "number"
    if t.low in _WEEKDAYS:
        return "day"
    if t.low in _MONTHS and t.text[0].isupper():
        return "month"
    starts_sentence = k == 0 or _ends_sentence(_gap(line, toks, k))
    if t.text[0].isupper() and t.low not in _FUNCTION and len(t.text) > 1 and not starts_sentence:
        return "name"
    return ""


def _cap(s: str) -> str:
    for i, ch in enumerate(s):
        if ch.isalpha():
            return s[:i] + ch.upper() + s[i + 1:]
        if not ch.isspace() and ch not in "\"'(“‘[":
            break
    return s


def _lower_first(s: str) -> str:
    """'Referrer' -> 'referrer' (not 'I', 'GLE', 'iPhone')."""
    word = re.match(r"[A-Za-z']+", s)
    if not word or word.group(0) == "I" or word.group(0).startswith("I'") or any(c.isupper() for c in word.group(0)[1:]):
        return s
    return s[0].lower() + s[1:]


def _join(pre: str, rest: str) -> str:
    """pre + rest, with the capital the position needs."""
    if not pre.strip() or re.search(r"[.!?…]\s*$", pre):
        return pre + _cap(rest)
    return pre + rest


class _Cue(NamedTuple):
    start: int          # index of the first cue token (a leading "oh" included)
    end: int            # index after the last cue token
    words: tuple
    strength: str       # scratch | strong | weak
    initial: bool       # the cue starts a sentence
    trailing: bool      # the cue ends a sentence: "..., I mean."


def _find_cues(line: str, toks: List[Tok]) -> List[_Cue]:
    out = []
    k = 0
    while k < len(toks):
        found = None
        for lead in (0, 1):
            if lead and toks[k].low not in _LEAD:
                break
            s = k + lead
            for words, strength in _CUES:
                e = s + len(words)
                if e > len(toks) or tuple(t.low for t in toks[s:e]) != words:
                    continue
                # nothing but commas inside the cue ("no, wait" / "actually, no")
                if any(re.search(r"[^\s,]", _gap(line, toks, i)) for i in range(s + 1, e)):
                    continue
                found = (e, words, strength)
                break
            if found:
                break
        if not found:
            k += 1
            continue
        e, words, strength = found
        before, after = _gap(line, toks, k), _gap(line, toks, e)
        if k == 0 or not _breaks_clause(before):
            k += 1                                  # "what I mean", "I actually like", a cue with nothing before it
            continue
        initial = _ends_sentence(before)
        trailing = e == len(toks) or _ends_sentence(after)
        if words in (("i", "mean"), ("i", "meant")) and not initial:
            # "When I say flow, I mean FreeFlow" / "By that, I mean ...": the verb, not a correction
            c = k - 1
            while c > 0 and not _breaks_clause(_gap(line, toks, c)):
                c -= 1
            if toks[c].low in _SUBORDINATORS:
                k = e
                continue
        comma_after = "," in after
        if strength == "weak":
            # ", sorry, Y" / "Sorry, Y": a weak cue stands between commas
            if not comma_after or trailing or (not initial and "," not in before):
                k += 1
                continue
        elif strength == "strong" and comma_after and not trailing and words in (("i", "mean"), ("i", "meant")):
            strength = "weak"                       # "I mean, ..." mostly opens an explanation
        out.append(_Cue(k, e, words, strength, initial, trailing))
        k = e
    return out


def _sentence_start(line: str, toks: List[Tok], k: int) -> int:
    """Index of the first token of the sentence that token k is in."""
    while k > 0 and not _ends_sentence(_gap(line, toks, k)):
        k -= 1
    return k


def _sentence_end(line: str, toks: List[Tok], k: int) -> int:
    """Index after the last token of the sentence that starts at/contains token k."""
    k += 1
    while k < len(toks) and not _ends_sentence(_gap(line, toks, k)):
        k += 1
    return k


def _clause_end(line: str, toks: List[Tok], k: int, limit: int) -> int:
    k += 1
    while k < limit and not _breaks_clause(_gap(line, toks, k)):
        k += 1
    return k


def _run(toks: List[Tok], i: int, i_end: int, j: int, j_end: int) -> int:
    n = 0
    while i + n < i_end and j + n < j_end and toks[i + n].low == toks[j + n].low:
        n += 1
    return n


def _retrace(line, toks, x0, x1, y0, y1, max_j: int = 0):
    """Where the repair toks[y0:y1] picks up words of toks[x0:x1]: (i, j, run) so that X[:i] + Y[j:] is the
    corrected text, or None.  j > 0 skips function words the repair starts with ("It's called ..." after
    "This book is called ...")."""
    best = None
    lo = max(x0, x1 - WINDOW)
    for j in range(y0, min(y1, y0 + max_j + 1)):
        if j > y0 and toks[j - 1].low not in _FUNCTION:
            break
        for i in range(lo, x1):
            if toks[i].low != toks[j].low:
                continue
            run = _run(toks, i, x1, j, y1)
            content = any(toks[j + n].low not in _FUNCTION for n in range(run))
            if j > y0 and not content:
                continue
            key = (content or run >= 2, -(j - y0), run, i)
            if best is None or key > best[0]:
                best = (key, i, j, run, content)
        if best and best[4]:
            break
    return best[1:] if best else None


def _last_of_kind(line, toks, x0, x1, kind: str) -> Optional[int]:
    for i in range(x1 - 1, max(x0, x1 - WINDOW) - 1, -1):
        if _kind(line, toks, i) == kind:
            return i
    return None


def _resolve_cue(line: str, toks: List[Tok], cue: _Cue) -> Optional[str]:
    """The line with this one correction applied, or None when the cue is not clearly a correction."""
    n = len(toks)
    cue_text_start = toks[cue.start].start
    s0 = _sentence_start(line, toks, cue.start)

    # ---- "X, Y, I mean, ..." / "Y, I mean." : the repair comes before the cue -----------------------------
    is_mean = cue.words in (("i", "mean"), ("i", "meant"))
    if is_mean and not cue.initial and cue.start > s0 and (cue.trailing or "," in _gap(line, toks, cue.end)):
        y1 = cue.start
        c0 = y1 - 1
        while c0 > s0 and not _breaks_clause(_gap(line, toks, c0)):
            c0 -= 1
        y0 = c0 + 1 if (y1 - c0 >= 2 and toks[c0].low in ("or", "oh", "well")) else c0   # "X, or Y, I mean"
        if cue.trailing:
            rest = line[toks[cue.end - 1].end:]                 # ". Next sentence"
        else:
            nxt = toks[cue.end]
            rest = (", " if nxt.low in _CLAUSE_STARTERS else " ") + line[nxt.start:]
        if c0 > s0:
            x0, x1 = s0, c0
            hit = _retrace(line, toks, x0, x1, y0, y1)
            if hit:
                i, j, run, content = hit
                if (x1 - i) <= MAX_SPAN and (content or run >= 2 or (y1 - j) <= (x1 - i) + 2):
                    head = _join(line[:toks[i].start], _match_case(toks[i].text, line[toks[j].start:toks[y1 - 1].end]))
                    return head + rest
            if cue.trailing:
                return _in_place(line, toks, x0, x1, y0, y1, True, "", rest, keep_tail_punct=False)
        elif cue.trailing and s0 > 0:
            x1 = s0                                             # "... X?  Y, I mean."
            x0 = _sentence_start(line, toks, x1 - 1)
            return _in_place(line, toks, x0, x1, y0, y1, True, line[toks[x1 - 1].end:toks[y0].start].rstrip(), rest)
    if cue.trailing and cue.strength != "scratch":
        return None

    # ---- the repair follows the cue ----------------------------------------------------------------------
    if cue.end >= n:
        return None
    y0 = cue.end
    y1 = _sentence_end(line, toks, y0) if not _ends_sentence(_gap(line, toks, y0)) or cue.strength == "scratch" else y0
    if cue.strength == "scratch" and _ends_sentence(_gap(line, toks, y0)):
        y1 = _sentence_end(line, toks, y0)                      # "Scratch that. <next sentence>"
    if y1 <= y0:
        return None
    if cue.initial:
        if s0 == 0:
            return None
        x1 = s0
        x0 = _sentence_start(line, toks, x1 - 1)
    else:
        x0, x1 = s0, cue.start
    if x1 <= x0:
        return None
    question = "?" in _gap(line, toks, x1) if cue.initial else False

    if cue.strength == "scratch":
        hit = _retrace(line, toks, x0, x1, y0, y1, max_j=2)
        if hit and (hit[3] or hit[2] >= 2):
            i, j = hit[0], hit[1]
            return _join(line[:toks[i].start], _match_case(toks[i].text, line[toks[j].start:]))
        return _join(line[:toks[x0].start], line[toks[y0].start:])   # drop what was scratched

    # "not A, B"
    if toks[y0].low == "not":
        fixed = _not_a_b(line, toks, x0, x1, y0, y1, cue)
        if fixed is not None:
            return fixed
    if cue.strength == "weak" and question:
        return None                                             # "Do we need it? No, we don't." is an answer
    yc = _clause_end(line, toks, y0, y1)                        # the repair's first clause
    typed_only = cue.words in _TYPED_ONLY_CUES

    # retrace
    hit = None if typed_only else _retrace(line, toks, x0, x1, y0, y1)
    if hit:
        i, j, run, content = hit
        span = x1 - i
        ok = span <= MAX_SPAN
        if ok and cue.strength == "strong":
            ok = content or run >= 2 or (yc - y0) <= span + 2
            if ok and cue.initial and not (content or run >= 2):
                ok = False                                      # "He's nice. I mean he's never been rude."
        elif ok:
            # a weak cue: the two versions must differ in the same place and to the same extent
            x_rest, y_rest = span - run, (y1 - j) - run
            same_kind = _kind(line, toks, x1 - 1) and _kind(line, toks, x1 - 1) == _kind(line, toks, y1 - 1)
            ok = (content or run >= 2) and (same_kind or (not cue.initial and 0 < x_rest == y_rest <= 3))
        if ok:
            return _join(line[:toks[i].start], _match_case(toks[i].text, line[toks[j].start:]))

    # a number / name / day replaces the last one of its kind
    kind = _kind(line, toks, y0)
    if kind == "" and cue.initial and toks[y0].low in _WEEKDAYS | _MONTHS:
        kind = "day" if toks[y0].low in _WEEKDAYS else "month"
    if kind:
        m = 1
        while y0 + m < yc and _kind(line, toks, y0 + m):
            m += 1
        fragment = (y0 + m == yc)
        i = _last_of_kind(line, toks, x0, x1, kind)
        if i is not None:
            if cue.initial:
                if fragment and yc == y1:
                    return _in_place(line, toks, x0, x1, y0, y1, False, line[toks[x1 - 1].end:toks[cue.start].start].rstrip(),
                                     line[toks[y1 - 1].end:], kind=kind)
                return None
            if fragment and i < x1 - 1:
                run_back = 1
                while i - run_back >= x0 and run_back < m and _kind(line, toks, i - run_back):
                    run_back += 1
                first = i - run_back + 1
                x_tail = line[toks[i].end:toks[x1 - 1].end]
                return _join(line[:toks[first].start], line[toks[y0].start:toks[yc - 1].end] + x_tail + line[toks[yc - 1].end:])
            return _join(line[:toks[i].start], line[toks[y0].start:])
    if typed_only or cue.strength != "strong" or cue.words not in _FRAGMENT_CUES:
        return None

    # "X, I mean Y" with a Y of one or two words: it replaces the end of X
    m = yc - y0
    if m > 2 or any(t.low in _NOT_A_REPAIR for t in toks[y0:yc]) or x1 - x0 < m + 1:
        return None
    if cue.initial:
        if yc != y1:
            return None
        return _in_place(line, toks, x0, x1, y0, y1, False, line[toks[x1 - 1].end:toks[cue.start].start].rstrip(),
                         line[toks[y1 - 1].end:])
    if all(t.low in _FUNCTION for t in toks[y0:yc]):
        return None
    return _join(line[:toks[x1 - m].start], line[toks[y0].start:])


def _match_case(x_word: str, y_text: str) -> str:
    """The repair repeats a word of X: write it the way X had it ("Send ..." / "send ...")."""
    if x_word[:1].islower():
        return _lower_first(y_text)
    return _cap(y_text) if x_word[:1].isupper() else y_text


def _in_place(line, toks, x0, x1, y0, y1, y_starts_sentence: bool, x_punct: str, after: str, kind: str = "",
              keep_tail_punct: bool = True) -> Optional[str]:
    """Y (a few words) replaces the end of X - or X's last word of the same kind - and X keeps its own ending:
    "... under the referral?  Referrer, I mean." -> "... under the referrer?"."""
    m = y1 - y0
    if m > 3 or x1 - x0 < m + 1:
        return None
    y_kind = kind or ("" if y_starts_sentence else _kind(line, toks, y0))
    if not y_kind and toks[y0].low in _WEEKDAYS:
        y_kind = "day"
    if y_kind:
        i = _last_of_kind(line, toks, x0, x1, y_kind)
        if i is None:
            return None
        first, last = i, i
    else:
        if m > 2 or any(t.low in _NOT_A_REPAIR for t in toks[y0:y1]) or all(t.low in _FUNCTION for t in toks[y0:y1]):
            return None
        first, last = x1 - m, x1 - 1
    y_text = line[toks[y0].start:toks[y1 - 1].end]
    if y_starts_sentence and toks[first].text[:1].islower():
        y_text = _lower_first(y_text)
    tail = line[toks[last].end:toks[x1 - 1].end]
    out = _join(line[:toks[first].start], y_text + tail)
    if keep_tail_punct and x_punct:
        return out + x_punct + re.sub(r"^[.!?…,;:]+", "", after)   # X's own ending, not the repair's as well
    return out + after


def _not_a_b(line, toks, x0, x1, y0, y1, cue: _Cue) -> Optional[str]:
    """"... Mercedes GLE 350.  Sorry, not GLE, GL 350." -> "... Mercedes GL 350."."""
    a0 = y0 + 1
    a1 = _clause_end(line, toks, a0, y1) if a0 < y1 else a0
    if not (a0 < a1 < y1) or a1 - a0 > 3 or "," not in _gap(line, toks, a1):
        return None
    wanted = [t.low for t in toks[a0:a1]]
    at = None
    for i in range(x1 - len(wanted), max(x0, x1 - WINDOW) - 1, -1):
        if [t.low for t in toks[i:i + len(wanted)]] == wanted:
            at = i
            break
    if at is None:
        return None
    b = toks[a1:y1]
    tail = toks[at + len(wanted):x1]
    b_text = line[b[0].start:b[-1].end]
    # B often re-says what followed A ("GL 350"): then X's own tail is not written twice
    overlap = len(tail) and [t.low for t in b[-len(tail):]] == [t.low for t in tail]
    tail_text = "" if (overlap or not tail) else line[toks[at + len(wanted) - 1].end:toks[x1 - 1].end]
    out = _join(line[:toks[at].start], b_text + tail_text)
    if cue.initial:
        x_punct = line[toks[x1 - 1].end:toks[cue.start].start].rstrip()
        return out + x_punct + re.sub(r"^[.!?…,;:]+", "", line[toks[y1 - 1].end:])
    return out + line[toks[y1 - 1].end:]


def _resolve_line(line: str, changes: list) -> str:
    for _ in range(8):                                    # several corrections in one dictation
        toks = _tokens(line)
        fixed = None
        for cue in _find_cues(line, toks):
            fixed = _resolve_cue(line, toks, cue)
            if fixed is not None and fixed.strip() and fixed != line:
                break
            fixed = None
        if fixed is None:
            # "Not GLE, GL 350." as a sentence of its own, no cue word
            fixed = _bare_not(line, toks)
            if fixed is None:
                return line
        fixed = re.sub(r"[ \t]{2,}", " ", fixed)
        fixed = re.sub(r"\s+([,.!?;:])", r"\1", fixed).strip()
        changes.append((line, fixed))
        line = fixed
    return line


def _bare_not(line: str, toks: List[Tok]) -> Optional[str]:
    for k in range(1, len(toks)):
        if toks[k].low == "not" and _ends_sentence(_gap(line, toks, k)):
            x1 = k
            x0 = _sentence_start(line, toks, x1 - 1)
            y1 = _sentence_end(line, toks, k)
            fixed = _not_a_b(line, toks, x0, x1, k, y1, _Cue(k, k, ("not",), "strong", True, False))
            if fixed is not None and fixed != line:
                return fixed
    return None


def resolve(text: str) -> Tuple[str, list]:
    """Apply the spoken self-corrections that are beyond doubt.  Returns (text, [(before, after), ...])."""
    if not text or not re.search(r"(?i)\b(mean|meant|scratch|strike|rephrase|start over|sorry|no|not|actually|wait|"
                                 r"rather|make that|should say)\b", text):
        return text, []
    changes: list = []
    lines = [_resolve_line(line, changes) if line.strip() else line for line in text.split("\n")]
    return "\n".join(lines), changes
