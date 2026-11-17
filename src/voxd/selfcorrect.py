"""Bounded, model-free transcript cleanup.

Both languages' cues run regardless of language (mixed dictation is common).
Repetitions run only with fillers=True; grammatical doubles are retained, while
ja ja collapses. Questions are copied verbatim. No grammar inference is made.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace

_CHUNK = re.compile(r"`[^`]*`|[^\s`]+|`")
_PART = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*|[^\w\s]", re.UNICODE)
_OPAQUE = re.compile(r"[@/\\_\d]")
# Plain numbers and clock times ("15", "16:30", "3.5") are ordinary words here,
# so "um 15 Uhr, nein, 16 Uhr" can be repaired.
_NUMBER = re.compile(r"\d+(?:[.:]\d+)*")
# After these, a cue is emphasis or politeness, not a repair:
# "keine Zeit, nein, wirklich nicht", "Kaffee, nein danke", "no, thanks".
_EMPHATIC = frozenset(
    "wirklich echt gar überhaupt absolut bestimmt sicher nie niemals nicht kein keine "
    "keinen keiner keinem danke bitte really definitely absolutely certainly never not "
    "thanks thank please".split())
_FILLERS = frozenset("äh ähm öh öhm hm hmm mhm uh uhm um erm".split())
_DOUBLES = frozenset("die der das dem den sie had that is do can".split())
_FUNCTION = frozenset(
    "ich du er sie es wir ihr mir mich dich uns euch mein meine meinen meiner "
    "der die das ein eine einer einen einem und oder aber denn weil dass wenn "
    "in an auf mit von zu für bei nach vor um über unter aus am im zum zur "
    "bin bist ist sind seid war waren habe hast hat haben wird werden kann können "
    "i you he she it we they me him her us them my your our their "
    "a an the and or but if that because as of to for from with at by on in "
    "am is are was were be been have has had do does did will would shall should "
    "can could may might must ja".split())
_CUES = {
    ("nein",), ("nee",), ("ne",), ("ich", "meine"), ("ich", "meinte"),
    ("besser", "gesagt"), ("korrektur",), ("quatsch",), ("äh", "nein"), ("ähm", "nein"),
    ("sorry",), ("no",), ("i", "mean"), ("actually",), ("scratch", "that"),
    ("or", "rather"), ("rather",), ("wait",),
}
_TAIL = {("scratch", "that"), ("vergiss", "das"), ("streich", "das")}
_ALL_CUES = _CUES | _TAIL
_CUE_STARTS = {cue[0] for cue in _ALL_CUES}


@dataclass(frozen=True)
class _Token:
    text: str
    start: int
    end: int
    word: bool = False
    opaque: bool = False

    @property
    def lower(self):
        return self.text.casefold()


def _tokens(text: str) -> list[_Token]:
    out = []
    for match in _CHUNK.finditer(text):
        chunk = match.group()
        bare = chunk.rstrip(',.!?;:')
        if bare and _NUMBER.fullmatch(bare):
            out.append(_Token(bare, match.start(), match.start() + len(bare), word=True))
            for i in range(len(bare), len(chunk)):
                out.append(_Token(chunk[i], match.start() + i, match.start() + i + 1))
            continue
        if chunk.startswith('`') or _OPAQUE.search(chunk) or chunk.startswith('www.'):
            # Sentence punctuation is outside the protected payload.
            end = len(chunk) if chunk.startswith('`') else len(chunk.rstrip(',.!?;:'))
            out.append(_Token(chunk[:end], match.start(), match.start() + end, opaque=True))
            for i in range(end, len(chunk)):
                out.append(_Token(chunk[i], match.start() + i, match.start() + i + 1))
        else:
            for part in _PART.finditer(chunk):
                value = part.group()
                out.append(_Token(value, match.start() + part.start(),
                                  match.start() + part.end(), value[0].isalpha()))
    return out


def _cue(tokens: list[_Token], i: int):
    if tokens[i].lower not in _CUE_STARTS:
        return (), i
    for size in (2, 1):
        phrase = tuple(t.lower for t in tokens[i:i + size] if t.word)
        if len(phrase) == size and phrase in _ALL_CUES:
            return phrase, i + size
    return (), i


def _correct(tokens: list[_Token]) -> tuple[list[_Token], bool]:
    out = []
    i = 0
    erase_previous = False
    while i < len(tokens):
        phrase, end = _cue(tokens, i)
        if not phrase:
            out.append(tokens[i])
            i += 1
            continue
        before = bool(out and out[-1].text in (',', '-', '—', '–'))
        after = end < len(tokens) and tokens[end].text in (',', '-', '—', '–')
        tail = phrase in _TAIL and (i == 0 or (out and out[-1].text == ',')) and (end == len(tokens) or (
            end + 1 == len(tokens) and tokens[end].text in ',.!;'))
        if tail:
            if any(t.opaque for t in out):
                return tokens, False
            if before:
                out.pop()
            while out and out[-1].text != ',':
                out.pop()
            if out:
                out.pop()
            else:
                erase_previous = i == 0
            return out, erase_previous
        if phrase in _TAIL or phrase not in _CUES or not (before and after):
            out.append(tokens[i])
            i += 1
            continue
        bstart = end + int(after)
        bend = bstart
        while bend < len(tokens) and tokens[bend].word and bend - bstart < 7:
            bend += 1
        size = bend - bstart
        emphatic = size and tokens[bstart].lower in _EMPHATIC
        if (emphatic or not 1 <= size <= 6
                or (bend < len(tokens) and tokens[bend].text not in ',.!;')):
            out.append(tokens[i])
            i += 1
            continue
        aend = len(out) - int(before)
        astart = aend
        while astart > 0 and out[astart - 1].word and aend - astart < size + 2:
            astart -= 1
        if astart == aend:
            out.append(tokens[i])
            i += 1
            continue
        # A bracketed I mean after a lone pronoun is a filler, not a repair.
        if phrase == ('i', 'mean') and aend - astart == 1 and out[astart].lower == 'i':
            out.append(tokens[i])
            i += 1
            continue
        cut = max(astart, aend - size)
        for pos in range(aend - 1, astart - 1, -1):
            if out[pos].lower == tokens[bstart].lower:
                cut = pos
                break
        replacement = tokens[bstart:bend]
        if cut == 0 and out[0].text[0].isupper():
            replacement[0] = replace(replacement[0], text=replacement[0].text[0].upper()
                                     + replacement[0].text[1:])
        del out[cut:]
        out.extend(replacement)
        i = bend
    return out, erase_previous


def _fill(tokens: list[_Token], language: str) -> list[_Token]:
    out = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        end = i + 1
        remove = t.word and t.lower in _FILLERS
        # German um is also a preposition. Without a comma, retain it.
        if t.lower == 'um' and language != 'en':
            remove = end < len(tokens) and tokens[end].text == ','
        if t.word and t.lower == 'also' and not out and end < len(tokens):
            remove = tokens[end].text == ','
        if i > 0 and tokens[i - 1].text == ',' and i + 2 < len(tokens):
            pair = tuple(x.lower for x in tokens[i:i + 2])
            if pair in {('you', 'know'), ('i', 'mean')} and tokens[i + 2].text == ',':
                remove, end = True, i + 2
                if out and out[-1].text == ',':
                    out.pop()
        if remove:
            if (out and out[-1].text == ',' and end < len(tokens)
                    and tokens[end].text == ','):
                out.pop()
            if end < len(tokens) and tokens[end].text == ',':
                end += 1
            i = end
            continue
        if t.word:
            while (end < len(tokens) and tokens[end].word
                   and tokens[end].lower == t.lower):
                end += 1
            if end - i >= 3:
                capitalized = (i > 0 and t.text[0].isupper() and t.lower != 'i') or any(
                    x.text[0].isupper() and x.lower != 'i' for x in tokens[i + 1:end])
                out.extend(tokens[i:end] if capitalized else [t])
                i = end
                continue
        out.append(t)
        # A constant-size suffix check; never scan earlier transcript text.
        for size in (3, 2, 1):
            if len(out) < 2 * size:
                continue
            left, right = out[-2 * size:-size], out[-size:]
            if (all(x.word for x in left + right)
                    and [x.lower for x in left] == [x.lower for x in right]
                    and left[0].lower in _FUNCTION
                    and not any(x.text[0].isupper() and x.lower != 'i' for x in left + right if x != tokens[0])
                    and not (size == 1 and t.lower in _DOUBLES)):
                del out[-size:]
                break
        i += 1
    return out


def apply(text: str, language: str = 'de', *, fillers: bool = True,
          corrections: bool = True) -> str:
    """Clean explicit repairs and disfluencies, preserving unknown/opaque text.

    Work is linear in transcript length, with at most eight words of lookback.
    Removing a leading filler capitalises the new sentence start; otherwise the
    original initial case survives. Disable both switches for an exact bypass.
    """
    if not text or not (fillers or corrections):
        return text
    tokens = _tokens(text)
    sentences = []
    start = 0
    for i, token in enumerate(tokens):
        newline = i + 1 < len(tokens) and '\n' in text[token.end:tokens[i + 1].start]
        if token.text in '.!?;' or newline or i == len(tokens) - 1:
            sentences.append(tokens[start:i + 1])
            start = i + 1
    result = []
    changed_starts = set()
    for sentence in sentences:
        original = sentence
        leading_filler_removed = False
        # Questions keep their wording ("Is it Tuesday, no, Wednesday?" is a
        # real question), but fillers can still go: they never carry meaning.
        question = any(t.text == '?' for t in sentence)
        if corrections and not question:
            sentence, erase = _correct(sentence)
            if erase and result:
                if any(t.text == '?' or t.opaque for t in result[-1]):
                    sentence = original
                else:
                    result.pop()
        if fillers:
            first = sentence[0] if sentence else None
            sentence = _fill(sentence, language)
            leading_filler_removed = bool(sentence and sentence[0] != first)
        if sentence != original:
            changed_starts.update(t.start for t in sentence)
            # Clean punctuation only where an edit happened.
            clean = []
            for t in sentence:
                if t.text == ',' and (not clean or clean[-1].text == ','):
                    continue
                if t.text in '.!;' and clean and clean[-1].text == ',':
                    clean.pop()
                clean.append(t)
            sentence = clean if any(t.word or t.opaque for t in clean) else []
            if sentence and sentence[0].word and leading_filler_removed:
                t = sentence[0]
                sentence[0] = replace(t, text=t.text[0].upper() + t.text[1:])
        result.append(sentence)
    selected = [t for sentence in result for t in sentence]
    if selected == tokens:
        return text
    if not selected:
        return ''
    pieces = []
    previous = None
    for t in selected:
        if previous is not None:
            gap = text[previous.end:t.start]
            if gap.isspace() or not gap:
                pieces.append(re.sub(r'[ \t]{2,}', ' ', gap)
                              if t.start in changed_starts else gap)
            elif '\n' in gap:
                pieces.append('\n' * min(2, gap.count('\n')))
            elif t.word or t.opaque:
                pieces.append(' ')
        pieces.append(t.text)
        previous = t
    return ''.join(pieces).strip()
