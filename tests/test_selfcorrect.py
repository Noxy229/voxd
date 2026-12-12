import time

import pytest

from voxd.selfcorrect import apply


@pytest.mark.parametrize(("source", "expected"), [
    ("Das Meeting ist am Dienstag, nein, am Mittwoch", "Das Meeting ist am Mittwoch"),
    ("um drei, nein, um vier Uhr", "um vier Uhr"),
    ("Port achttausend, nein, Port dreitausend", "Port dreitausend"),
    ("send it to Tom, sorry, to Anna", "send it to Anna"),
    ("We meet Tuesday, no, Wednesday", "We meet Wednesday"),
    ("I need the red one, actually, the blue one", "I need the blue one"),
    ("Use this, scratch that", ""),
    ("Nimm das, vergiss das", ""),
    ("ähm ich komme", "Ich komme"),
    ("Also, ich komme", "Ich komme"),
    ("also brauche ich Salz", "brauche ich Salz"),
    ("Ich sage also ja", "Ich sage also ja"),
    ("I, you know, need help", "I, need help"),
    ("I, I mean, need help", "I, need help"),
    ("ich ich ich gehe", "ich gehe"),
    ("the the dog", "the dog"),
    ("we we should go", "we should go"),
    ("ja ja genau", "ja genau"),
    ("die die Frau, die ich sah", "die die Frau, die ich sah"),
    ("das das Haus, das brennt", "das das Haus, das brennt"),
    ("had had enough", "had had enough"),
    ("that that matters", "that that matters"),
    ("Nein, das geht nicht.", "Nein, das geht nicht."),
    ("No problem, thanks", "No problem, thanks"),
    ("Keine Ahnung", "Keine Ahnung"),
    ("no problem", "no problem"),
    ("Nein danke", "Nein danke"),
    ("oder nicht?", "oder nicht?"),
    ("Is it Tuesday, no, Wednesday?", "Is it Tuesday, no, Wednesday?"),
    ("bzw. nächste Woche", "bzw. nächste Woche"),
    ("nicht Montag sondern Dienstag", "nicht Montag sondern Dienstag"),
    ("https://example.com/ähm?x=1", "https://example.com/ähm?x=1"),
    ("`the the`", "`the the`"),
    ("a/b/ähm", "a/b/ähm"),
    ("x_y_ähm", "x_y_ähm"),
    ("äh, hallo", "hallo"),
    ("uh, hello", "hello"),
    ("öhm das klappt", "Das klappt"),
    ("hm, vielleicht", "vielleicht"),
    ("mhm, okay", "okay"),
    ("erm, let's start", "let's start"),
    ("Tuesday, wait, Wednesday", "Wednesday"),
    ("Friday, or rather, Saturday", "Saturday"),
    ("Dienstag, besser gesagt, Mittwoch", "Mittwoch"),
    ("Dienstag, Quatsch, Mittwoch", "Mittwoch"),
    ("Tuesday, I mean, Wednesday", "Wednesday"),
    ("Monday, rather, Friday", "Friday"),
    ("Montag, nee, Freitag", "Freitag"),
    ("Tuesday, no, Wednesday. Then lunch.", "Wednesday. Then lunch."),
])
def test_cases(source, expected):
    assert apply(source) == expected


def test_switches():
    assert apply("äh, Dienstag, nein, Mittwoch", fillers=False, corrections=False) == "äh, Dienstag, nein, Mittwoch"


def test_performance():
    text = ("Das Meeting ist am Dienstag, nein, am Mittwoch. " * 220)[:10_000]
    start = time.perf_counter()
    apply(text)
    assert time.perf_counter() - start < 0.020
