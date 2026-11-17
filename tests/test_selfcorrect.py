import time
from types import SimpleNamespace

import pytest

from voxd.config import Config
from voxd.selfcorrect import apply
from voxd.session import Session


@pytest.mark.parametrize(('source', 'expected'), [
    ('Das Meeting ist am Dienstag, nein, am Mittwoch', 'Das Meeting ist am Mittwoch'),
    ('am Dienstag, nein, am Mittwoch um drei', 'am Mittwoch um drei'),
    ('um drei, nein, um vier Uhr', 'um vier Uhr'),
    ('Port achttausend, nein, Port dreitausend', 'Port dreitausend'),
    ('send it to Tom, sorry, to Anna', 'send it to Anna'),
    ('Tuesday, I mean, Wednesday', 'Wednesday'),
    ('Ich nehme den roten, äh nein, den blauen Stift', 'Ich nehme den blauen Stift'),
    ('We meet Tuesday, no, Wednesday.', 'We meet Wednesday.'),
    ('I need the red one, actually, the blue one', 'I need the blue one'),
    ('Dienstag, ich meine, Mittwoch', 'Mittwoch'),
    ('Dienstag, ich meinte, Mittwoch', 'Mittwoch'),
    ('Dienstag, besser gesagt, Mittwoch', 'Mittwoch'),
    ('Dienstag, Korrektur, Mittwoch', 'Mittwoch'),
    ('Dienstag, Quatsch, Mittwoch', 'Mittwoch'),
    ('Montag, nee, Freitag', 'Freitag'),
    ('Montag, ne, Freitag', 'Freitag'),
    ('Tuesday, wait, Wednesday', 'Wednesday'),
    ('Friday, or rather, Saturday', 'Saturday'),
    ('Monday, rather, Friday', 'Friday'),
    ('Use this, scratch that', ''),
    ('Use this, scratch that,', ''),
    ('ähm.', ''),
    ('äh,, hallo', 'Hallo'),
    ('äh, ich  komme', 'Ich komme'),
    ('Nimm das, vergiss das.', ''),
    ('Nimm das, streich das!', ''),
    ('Keep this, remove this, scratch that.', 'Keep this'),
    ('Keep this. Remove this. Scratch that.', 'Keep this.'),
    ('ähm ich komme', 'Ich komme'),
    ('Also, ich komme', 'Ich komme'),
    ('I, you know, need help', 'I need help'),
    ('I, I mean, need help', 'I need help'),
    ('ich ich ich gehe', 'ich gehe'),
    ('the the dog', 'the dog'),
    ('we should we should go', 'we should go'),
    ('we can go we can go today', 'we can go today'),
    ('Ich ich gehe', 'Ich gehe'),
    ('ja ja genau', 'ja genau'),
    ('Hello. äh, ich komme.', 'Hello. Ich komme.'),
    ('äh, ähm, Hallo.', 'Hallo.'),
    ('Ich, äh, komme.', 'Ich komme.'),
    ('Tuesday, no, Wednesday, no, Friday.', 'Friday.'),
    ('Hello\nähm ich komme', 'Hello\nIch komme'),
])
def test_positive(source, expected):
    assert apply(source) == expected


@pytest.mark.parametrize('source', [
    'Nein, das geht nicht.', 'No, I don\'t think so.', 'no problem', 'nein danke',
    'there is no time', 'kein Problem', 'oder nicht?',
    'Is it Tuesday, no, Wednesday?', 'bzw. nächste Woche',
    'nicht Montag sondern Dienstag', 'Ich meine, das ist gut.', 'I mean it.',
    'also brauche ich Salz', 'Ich sage also ja', 'die die Frau, die ich sah',
    'der der Frau hilft', 'das das Haus', 'dem dem ich helfe', 'den den ich kenne',
    'sie sie sehen', 'had had enough', 'that that matters', 'what it is is fine',
    'do do it', 'we have no problem', 'Tuesday no Wednesday', 'Monday rather Friday',
    'Montag ne Freitag', 'Actually, it works.', 'Sorry, I disagree.',
    'Tuesday, no, one two three four five six seven.',
    'https://example.com/ähm?x=1', '`the the, no, a`', 'a/b/ähm', 'x_y_ähm',
    'hello@example.com', 'uh123', r'C:\um\ähm.txt', '/tmp/um',
    '`ähm` `ähm`', 'foo_bar foo_bar', 'file1 file1',
    'Keep this? Scratch that.',
    'The path /tmp/old, no, /tmp/new.', 'um drei Uhr', 'um das Haus',
    '/tmp/old, scratch that.', 'Use /tmp/old. Scratch that.',
])
def test_negative(source):
    assert apply(source) == source


@pytest.mark.parametrize('filler', 'äh ähm öh öhm hm hmm mhm uh uhm um erm'.split())
def test_fillers(filler):
    assert apply(f'{filler}, hello', 'en') == 'Hello'


@pytest.mark.parametrize('opaque', [
    'https://example.com/ähm?x=1', 'hi@example.com', '`ähm, no, hello`',
    '/tmp/um', r'C:\ähm\file.txt', 'foo_uh', 'um123',
])
def test_opaque_next_to_edits(opaque):
    assert apply(f'ähm, {opaque} ich ich komme') == f'{opaque} ich komme'


def test_switches():
    source = 'äh, Dienstag, nein, Mittwoch'
    assert apply(source, fillers=False, corrections=False) == source
    assert apply(source, fillers=False) == 'äh, Mittwoch'
    assert apply('äh, ich ich gehe', corrections=False) == 'Ich gehe'
    assert apply('ich ich gehe', fillers=False) == 'ich ich gehe'
    assert apply('Tuesday, no, Wednesday', 'de', fillers=False) == 'Wednesday'
    assert apply('Dienstag, nein, Mittwoch', 'en') == 'Mittwoch'
    assert apply('') == ''


@pytest.mark.parametrize('text', [
    ('Das Meeting ist am Dienstag, nein, am Mittwoch. '
     'We should we should go, uh, to https://example.com/a_b. ' * 110)[:10_000],
    (', nein, no, ich meine, sorry, äh nein, , wait, ' * 250)[:10_000],
    'a' * 10_000,
])
def test_performance(text):
    timings = []
    for _ in range(3):
        start = time.perf_counter()
        apply(text)
        timings.append(time.perf_counter() - start)
    assert min(timings) < .020


def test_session_switches_and_failure(monkeypatch):
    # No recorder, background model or filesystem state is needed for _edit.
    cfg = Config()
    session = object.__new__(Session)
    session.cfg = cfg
    session.log = lambda _: None
    seen = []
    session.spelling = SimpleNamespace(edit=lambda s: seen.append(s) or s)
    assert cfg.get('edit.self_correct') is True
    assert cfg.get('edit.remove_fillers') is True
    assert session._edit('äh, Dienstag, nein, Mittwoch')[0] == 'Mittwoch'
    cfg.set('edit.self_correct', False)
    cfg.set('edit.remove_fillers', False)
    assert session._edit('äh, Dienstag, nein, Mittwoch')[0] == 'äh, Dienstag, nein, Mittwoch'
    cfg.set('edit.self_correct', True)
    monkeypatch.setattr('voxd.selfcorrect.apply', lambda *a, **kw: 1 / 0)
    assert session._edit('Tuesday, no, Wednesday Fragezeichen')[0] == 'Tuesday, no, Wednesday?'
    assert len(seen) == 2


def test_spelling_does_not_reapply_legacy_filler_regex():
    from voxd.spelling import SpellingEditor

    editor = SpellingEditor('de')
    # Avoid dictionary loading; all words eligible for lookup are known.
    editor._spell = {'hello', 'drei', 'vier', 'nein'}
    assert editor.edit('um drei, nein, um vier Uhr') == 'Um drei, nein, um vier Uhr'
    assert editor.edit('Ähm, hello') == 'Ähm, hello'
    assert editor.edit('`ähm` https://example.com/um') == '`ähm` https://example.com/um'


@pytest.mark.parametrize(("text", "expected"), [
    ("Wir treffen uns um 15 Uhr, nein, 16 Uhr.", "Wir treffen uns um 16 Uhr."),
    ("Der Termin ist um 9:30, nein, um 10:00.", "Der Termin ist um 10:00."),
    ("Ich habe keine Zeit, nein, wirklich nicht.", "Ich habe keine Zeit, nein, wirklich nicht."),
    ("Möchtest du Kaffee, nein danke.", "Möchtest du Kaffee, nein danke."),
    ("I am not coming, no, really not.", "I am not coming, no, really not."),
    ("Siehe https://example.com/a, nein, danke.", "Siehe https://example.com/a, nein, danke."),
])
def test_numbers_and_emphasis(text, expected):
    assert apply(text) == expected


@pytest.mark.parametrize('source', [
    'Ich frage mich, ob ich meine Arbeit schaffe.',
    'I know what I mean by this.', 'The team discussed scratch that.',
    'Ich besuche meine Tante und ich meine Mutter.',
    'Ich hoffe, dass ich meinen Hund wiedersehe.',
    'Ich frage mich, ob ich meiner Mutter helfe.',
    'Ich weiß, was ich meine.', 'Ich glaube, ich meine das ernst.',
    'I mean it.', 'I mean business.', 'Please wait for me.',
    'There is no one here.', 'I am sorry for the delay.',
    'Wir müssen die Korrektur lesen.', 'Wir können Quatsch erzählen.',
    'Bitte vergiss das nicht.', 'Bitte streich das Wort.',
    'The phrase or rather is useful.', 'I was wondering what I mean to you.',
    'Er fragt, ob ich meinte, dass es stimmt.',
    'Das kann man besser gesagt haben.', 'Dienstag ich meinte Mittwoch',
    'Dienstag besser gesagt Mittwoch', 'Friday or rather Saturday',
    'I know I mean something to her.', 'We said scratch that yesterday.',
    'I can can tomatoes.', 'We live in Walla Walla.',
    'Ich fahre nach Baden Baden.', 'They are very very happy.',
    'I saw Will Will yesterday.', 'We go go home.',
    'Cats eat cats eat fish.',
])
def test_realistic_literal_clauses(source):
    assert apply(source) == source


@pytest.mark.parametrize(('source', 'expected'), [
    ('Tuesday — I mean — Wednesday.', 'Wednesday.'),
    ('Dienstag, ähm nein, Mittwoch.', 'Mittwoch.'),
    ('tomatoes tomatoes tomatoes grow', 'tomatoes grow'),
    ('ich ich ich ich gehe', 'ich gehe'),
    ('We should we should go.', 'We should go.'),
    ('Keep this. Streich das.', ''),
])
def test_bounded_disfluencies(source, expected):
    assert apply(source) == expected


@pytest.mark.parametrize(("text", "expected"), [
    ("Kannst du mir, äh, die Datei schicken?", "Kannst du mir die Datei schicken?"),
    ("Ähm, kommst du morgen?", "Kommst du morgen?"),
    ("Is uh uh the answer?", "Is the answer?"),
    ("Is it Tuesday, no, Wednesday?", "Is it Tuesday, no, Wednesday?"),
    ("Kommst du am Montag, nein, am Dienstag?", "Kommst du am Montag, nein, am Dienstag?"),
])
def test_questions_drop_fillers_but_keep_wording(text, expected):
    assert apply(text) == expected
