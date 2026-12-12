"""Small deterministic cleanup for common spoken disfluencies."""
from __future__ import annotations

import re

_FILLER = re.compile(r"(?i)(?<!\w)(?:ähm?|öh|öhm|hm|mhm|uh|erm)(?!\w)[,]?\s*")
_SENTENCE_START = re.compile(r"(^|[.!?\n]\s+)([a-zäöüß])")
_OPAQUE = re.compile(r"`[^`]*`|(?:https?://|www\.)[^\s]+|(?:[\w.+-]+@[\w.-]+\.[A-Za-z]{2,})|\b[^\s]*[/\\_\d][^\s]*", re.UNICODE)
_CUES = ("nein", "nee", "ich meine", "ich meinte", "besser gesagt", "korrektur", "sorry", "quatsch",
         "no", "i mean", "actually", "scratch that", "rather", "or rather", "wait")
_ALLOW_DOUBLE = {"die", "das", "had", "that"}
_TOKEN = re.compile(r"\b[^\W_]+(?:['’][^\W_]+)?\b", re.UNICODE)


def _mask_opaque(text: str):
    spans = []
    def hold(m):
        spans.append(m.group())
        return f"\x00{len(spans)-1}\x00"
    return _OPAQUE.sub(hold, text), spans


def _fillers(text: str) -> str:
    text = _FILLER.sub("", text)
    # English discourse markers only disappear when bracketed by commas.
    text = re.sub(r"(?i),\s*(?:you know|I mean)\s*,", ",", text)
    # German also is only treated as a filler at the beginning of a sentence.
    text = re.sub(r"(?i)(^|[.!?]\s+)also\s*,?\s+", r"\1", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\s+([,.;!?])", r"\1", text)
    text = re.sub(r",\s*,+", ",", text)
    return _SENTENCE_START.sub(lambda m: m.group(1) + m.group(2).upper(), text)


def _repetitions(text: str) -> str:
    # Collapse adjacent same words, retaining known grammatical doubles.
    def collapse(m):
        first = m.group(1)
        return m.group(0) if first.casefold() in _ALLOW_DOUBLE else first
    return re.sub(r"(?i)\b([^\W_]+)(?:\s+\1)+\b", collapse, text, flags=re.UNICODE)


def _corrections(text: str) -> str:
    # Restrict edits to one clause line; avoid questions and sentence-initial answers.
    cue_alt = "|".join(re.escape(c) for c in sorted(_CUES, key=len, reverse=True))
    pattern = re.compile(rf"(?i)(?P<a>[^.!?\n,]+?)(?:,\s*|\s+)(?P<cue>{cue_alt})(?:,\s*|\s+)(?P<b>[^.!?\n,]+)")
    def replace(m):
        a, cue, b = m.group("a"), m.group("cue"), m.group("b").strip()
        # Keep clear content/question uses and long corrective clauses.
        if "?" in m.group(0) or len(_TOKEN.findall(b)) not in range(1, 7):
            return m.group(0)
        if cue.casefold() in {"no", "nein", "nee"} and not m.group(0).lstrip().lower().startswith(tuple(x + " " for x in ("no problem", "nein danke"))):
            # Initial answers aren't candidates because A must contain text.
            pass
        a_tokens = list(_TOKEN.finditer(a))
        b_tokens = list(_TOKEN.finditer(b))
        if not a_tokens: return m.group(0)
        # Prefer a suffix beginning at a matching token (prepositions/articles included).
        match_i = None
        b_first = b_tokens[0].group().casefold()
        for i in range(len(a_tokens)-1, -1, -1):
            if a_tokens[i].group().casefold() == b_first and len(a_tokens)-i <= len(b_tokens)+2:
                match_i = i; break
        if match_i is None:
            match_i = max(0, len(a_tokens)-len(b_tokens))
        start = a_tokens[match_i].start()
        return a[:start].rstrip(" ,") + (" " if a[:start].rstrip(" ,") else "") + b
    # Scratch-that style tail commands delete the preceding clause.
    text = re.sub(r"(?i)(?:^|.*[,;]\s*|.*\s+)(?:scratch that|vergiss das|streich das)\s*[.!?]?$", "", text).rstrip()
    return pattern.sub(replace, text)


def apply(text: str, language: str = "de", *, fillers: bool = True, corrections: bool = True) -> str:
    """Apply conservative filler, repetition, and explicit correction rules."""
    if not text: return text
    masked, opaque = _mask_opaque(text)
    if fillers: masked = _fillers(masked)
    masked = _repetitions(masked)
    if corrections: masked = _corrections(masked)
    for i, value in enumerate(opaque): masked = masked.replace(f"\x00{i}\x00", value)
    return masked
