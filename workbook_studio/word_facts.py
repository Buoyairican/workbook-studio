"""What Studio knows about English words: which are real, how common, how they sound.

The data (``word_data/words.tsv.gz``, built by ``scripts/build_word_data.py``)
is SCOWL's word lists, levels 10 (the most common words) to 70 (rare ones),
with the CMU Pronouncing Dictionary's sounds for the words it knows.  Both
are free to share; see ``word_data/LICENSE.txt``.

Made-up words are normal in phonics books ("zab", "mip"), so where the
dictionary does not know a word, syllables and vowel sounds are worked out
from its spelling, and rhymes from its last vowel and what follows.

Every function raises ``WordError`` (a ``ValueError``) with a plain reason
when it cannot answer.
"""
from __future__ import annotations

import gzip
import re
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).with_name("word_data") / "words.tsv.gz"
UNKNOWN_LEVEL = 99
_WORD = re.compile(r"[a-z]+(?:'[a-z]+)*")
_VOWEL_LETTERS = "aeiou"


class WordError(ValueError):
    """A word question Studio cannot answer, in plain words."""


@lru_cache(maxsize=1)
def _table() -> dict[str, tuple[int, str]]:
    """word -> (SCOWL level, pronunciations separated by |), read once."""
    table: dict[str, tuple[int, str]] = {}
    with gzip.open(DATA, "rt", encoding="utf-8") as stream:
        for line in stream:
            word, level, sounds = line.rstrip("\n").split("\t")
            table[word] = (int(level), sounds)
    return table


def _words(text: str) -> list[str]:
    """The words of ``text``, lower case, with curly apostrophes and "'s" handled."""
    if not isinstance(text, str):
        raise WordError("Word checks need text.")
    words = []
    for word in _WORD.findall(text.lower().replace("’", "'")):
        if word.endswith("'s") and word not in _table():
            word = word[:-2]
        words.append(word)
    return words


def is_word(text: str) -> bool:
    """Whether every word in ``text`` is a real English word (and there is one)."""
    words = _words(text)
    if not words or re.search(r"\d", text):
        return False
    return all(word in _table() for word in words)


def word_level(text: str) -> int:
    """How common the rarest word in ``text`` is: 10 is the most common, 70 rare, 99 unknown."""
    words = _words(text)
    if not words:
        return UNKNOWN_LEVEL
    return max(_table().get(word, (UNKNOWN_LEVEL, ""))[0] for word in words)


def _pronunciations(word: str) -> list[list[str]]:
    sounds = _table().get(word, (UNKNOWN_LEVEL, ""))[1]
    return [entry.split() for entry in sounds.split("|") if entry]


def sounds(text: str) -> list[str]:
    """The sounds of ``text`` as CMU symbols without stress, e.g. cat -> K AE T."""
    found = []
    for word in _words(text):
        known = _pronunciations(word)
        if not known:
            raise WordError(f"Studio does not know how '{word}' sounds.")
        found += [re.sub(r"\d", "", sound) for sound in known[0]]
    if not found:
        raise WordError("There is no word to sound out.")
    return found


def _spelled_syllables(word: str) -> int:
    groups = re.findall(r"[aeiouy]+", word)
    count = len(groups)
    if count > 1 and word.endswith("e") and not word.endswith(("le", "ee", "ye")):
        count -= 1                                  # a silent e: cake, mistake
    return max(count, 1)


def syllables(text: str) -> int:
    """How many syllables ``text`` has (spelling decides for words Studio does not know)."""
    words = _words(text)
    if not words:
        raise WordError("There is no word to count syllables in.")
    total = 0
    for word in words:
        known = _pronunciations(word)
        total += (sum(1 for sound in known[0] if sound[-1].isdigit()) if known
                  else _spelled_syllables(word))
    return total


def _rhyme_part(pronunciation: list[str]) -> tuple[str, ...]:
    vowels = [at for at, sound in enumerate(pronunciation) if sound[-1].isdigit()]
    if not vowels:
        return tuple(pronunciation)
    stressed = [at for at in vowels if pronunciation[at][-1] in "12"]
    start = stressed[-1] if stressed else vowels[-1]
    return tuple(re.sub(r"\d", "", sound) for sound in pronunciation[start:])


def rhymes(first: str, second: str) -> bool:
    """Whether two different words rhyme: by sound when Studio knows both, else by spelling."""
    from .content_quality import rhymes as spelled_rhymes

    a, b = _words(first), _words(second)
    if not a or not b or a[-1] == b[-1]:
        return False
    sounds_a, sounds_b = _pronunciations(a[-1]), _pronunciations(b[-1])
    if sounds_a and sounds_b:
        return bool({_rhyme_part(item) for item in sounds_a} & {_rhyme_part(item) for item in sounds_b})
    return spelled_rhymes(a[-1], b[-1])


_SIMPLE_VOWELS = {"AE": "short a", "EH": "short e", "IH": "short i", "AA": "short o",
                  "EY": "long a", "IY": "long e", "AY": "long i", "OW": "long o",
                  "UH": "short oo", "AW": "ow", "OY": "oy", "ER": "er"}


def _named(pronunciation: list[str], word: str) -> list[str]:
    names = []
    for at, sound in enumerate(pronunciation):
        if not sound[-1].isdigit():
            continue
        vowel, stress = sound[:-1], sound[-1]
        after = pronunciation[at + 1] if at + 1 < len(pronunciation) else ""
        before = pronunciation[at - 1] if at else ""
        if vowel == "AA" and after == "R":
            names.append("ar")
        elif vowel == "AO":
            names.append("or" if after == "R" else
                         "short o" if "o" in word and not re.search(r"aw|au", word) else "aw")
        elif vowel == "AH":
            names.append("short u" if stress != "0" else "schwa")
        elif vowel == "UW":
            names.append("long u" if before == "Y" else "long oo")
        else:
            names.append(_SIMPLE_VOWELS.get(vowel, vowel.lower()))
    return names


def _spelled_vowels(word: str) -> list[str]:
    groups = re.findall(r"[aeiou]+", word)
    if len(groups) == 1 and len(groups[0]) == 1 and not word.endswith("e"):
        return [f"short {groups[0]}"]                               # zab, mip
    if (len(groups) == 2 and len(groups[0]) == 1 and groups[1] == "e" and word.endswith("e")
            and len(word) > 2 and word[-2] not in _VOWEL_LETTERS):
        return [f"long {groups[0]}"]                                # zabe, mipe
    raise WordError(f"Studio does not know how '{word}' sounds.")


def vowel_sounds(text: str) -> list[str]:
    """The vowel sounds of ``text`` in order, e.g. happy -> short a, long e."""
    words = _words(text)
    if not words:
        raise WordError("There is no word to sound out.")
    found = []
    for word in words:
        known = _pronunciations(word)
        found += _named(known[0], word) if known else _spelled_vowels(word)
    return found


def _singular(word: str) -> set[str]:
    forms = {word}
    if word.endswith("ies") and len(word) > 4:
        forms.add(word[:-3] + "y")
    if word.endswith("es") and len(word) > 3:
        forms.add(word[:-2])
    if word.endswith("s") and len(word) > 2:
        forms.add(word[:-1])
    return forms


def picture_words(identifier: str) -> list[str]:
    """The words a picture or icon ID names: red-apple -> red, apple, red apple."""
    if not isinstance(identifier, str):
        raise WordError("A picture or icon ID is text, such as 'red-apple'.")
    parts = [part for part in re.split(r"[-_\s]+", identifier.lower()) if part and not part.isdigit()]
    return list(dict.fromkeys(parts + ([" ".join(parts)] if len(parts) > 1 else [])))


def names_picture(text: str, identifier: str) -> bool:
    """Whether ``text`` (one word or a few) names the picture or icon with this ID."""
    words = _words(text)
    if not words:
        return False
    named = set(picture_words(identifier))
    if len(words) > 1:
        return " ".join(words) in named
    return bool(_singular(words[0]) & {form for word in named for form in _singular(word)})
