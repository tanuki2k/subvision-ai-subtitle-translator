"""
SubVision AI — Chat log mode, for games that keep a growing log of dialogue on screen
instead of replacing one subtitle with the next.
"""

import re
from difflib import SequenceMatcher
from typing import Iterable, List

_SENTENCE_END = re.compile(r"""(?<=[.!?…])\s+|(?<=[.!?…]["'”’»)\]])\s+""")


def is_heading(line: str) -> bool:
    """
    Speaker names, skill checks and buttons such as CONTINUE are set in capitals.
    shortcut: dialogue written entirely in capitals is skipped too; use text colour or
    position if a game needs that.
    """
    letters = [c for c in line if c.isalpha()]
    return len(letters) >= 2 and sum(c.isupper() for c in letters) / len(letters) >= 0.8


def sentence_key(sentence: str) -> str:
    """Ignores case, spacing and punctuation, which text recognition often gets wrong."""
    return "".join(c for c in sentence.lower() if c.isalnum())


def _already_heard(key: str, heard_keys: List[str]) -> bool:
    for old in heard_keys:
        # Long enough to be part of an older sentence that is scrolling out of the box.
        if len(key) >= 12 and key in old:
            return True
        # A sentence that has grown holds new words, however similar it still looks.
        if len(key) <= len(old) + 3 and SequenceMatcher(None, key, old, autojunk=False).ratio() >= 0.88:
            return True
    return False


def split_sentences(text: str) -> List[str]:
    return [s for s in _SENTENCE_END.split(text.strip()) if s]


def new_sentences(panel_text: str, heard: Iterable[str]) -> List[str]:
    """
    Returns the sentences in the panel that aren't in `heard`.
    shortcut: a line repeated word for word while it's still remembered stays silent.
    """
    heard_keys = [sentence_key(s) for s in heard]
    fresh = []
    for sentence in split_sentences(panel_text):
        key = sentence_key(sentence)
        if key and not _already_heard(key, heard_keys):
            fresh.append(sentence)
    return fresh
