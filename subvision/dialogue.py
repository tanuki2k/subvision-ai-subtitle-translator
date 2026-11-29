"""
SubVision AI — Chat log mode, for games that keep a growing log of dialogue on screen
instead of replacing one subtitle with the next.
"""

import re
from difflib import SequenceMatcher
from typing import Iterable, List, Optional, Sequence, Tuple

_SENTENCE_END = re.compile(r"""(?<=[.!?…])\s+|(?<=[.!?…]["'”’»)\]])\s+""")


# What can be switched on besides dialogue, which is always read.
READ_OPTIONS = ("names", "checks", "buttons", "choices", "reply")
READ_DEFAULT = ("choices",)

_CHECK = re.compile(r"\bDC ?\d+\s*:", re.IGNORECASE)  # "WISDOM DC 11: SUCCESS", or without the skill
_NUMBER = re.compile(r"^(\d{1,2})\s*[.)]\s*(.*)$")
_BUTTONS = {"CONTINUE"}

# Spoken by the voice preview buttons; None is dialogue and descriptions.
PREVIEW_LINES = {
    None: "The pale man sits hunched over a stack of forms. He smiles at you.",
    "names": "Visken, Local Mortician.",
    "checks": "Wisdom, difficulty 14: success. Yet his eyes say something else.",
    "buttons": "Continue.",
    "choices": '1. "Did you save my life?" 2. "I have a lot of questions."',
    "reply": "(Look around the room.)",
}

Row = Tuple[int, int, int, str]  # left, top, height, text
Entry = Tuple[str, str]  # kind, text


def is_heading(line: str) -> bool:
    """Speaker names, skill checks and buttons such as CONTINUE are set in capitals."""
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


def _join_rows(rows: Sequence[Row]) -> List[Row]:
    """Joins pieces read from the same line, such as a choice and its number."""
    lines: List[List[Row]] = []
    for row in sorted(rows, key=lambda r: r[1] + r[2] / 2):
        if lines:
            first = lines[-1][0]
            if abs((row[1] + row[2] / 2) - (first[1] + first[2] / 2)) < 0.5 * max(row[2], first[2]):
                lines[-1].append(row)
                continue
        lines.append([row])
    joined = []
    for pieces in lines:
        pieces.sort()
        joined.append(
            (pieces[0][0], pieces[0][1], max(p[2] for p in pieces), " ".join(p[3] for p in pieces))
        )
    return joined


def parse_panel(rows: Sequence[Row], margin: Optional[float] = None) -> Tuple[List[Entry], Optional[float]]:
    """
    Sorts a chat panel's lines into (kind, text) entries: name, check, body, choice, button
    and reply (the player's chosen line, shown again). The kinds sit at different distances
    from the left edge of the headings, counted here in text heights. Returns the entries and
    that edge, to pass back in for a read where no heading is visible.
    shortcut: tuned to Esoteric Ebb's layout; another game may need its own distances.
    """
    lines = _join_rows(rows)
    if not lines:
        return [], margin
    text_height = sorted(line[2] for line in lines)[len(lines) // 2] or 1
    leftmost = min(line[0] for line in lines)
    headings = [  # real headings form the left column
        x for x, _y, _h, text in lines
        if x <= leftmost + text_height
        and (_CHECK.search(text) or (is_heading(text) and text.strip().upper() not in _BUTTONS))
    ]
    if headings:
        margin = min(headings)
    edge = margin if margin is not None else leftmost - 0.9 * text_height

    entries: List[Entry] = []
    for x, _y, _h, text in lines:
        indent = (x - edge) / text_height
        numbered = _NUMBER.match(text)
        if _CHECK.search(text):
            kind = "check"
        elif text.strip().upper() in _BUTTONS:
            kind = "button"
        elif indent > 5:  # set far to the right
            kind = "button" if is_heading(text) else "reply"
        elif numbered and numbered.group(2):
            kind = "choice"
        elif is_heading(text):
            kind = "name" if indent < 0.45 else "button"
        elif indent >= 1.45:
            kind = "choice"
        else:
            kind = "body"

        previous = entries[-1] if entries else None
        if previous and previous[0] == kind == "body":
            entries[-1] = (kind, f"{previous[1]} {text}")
        elif (
            previous and previous[0] == kind == "choice" and not numbered
            and not previous[1].rstrip().endswith(('.', '?', '!', '"', ')'))
        ):
            entries[-1] = (kind, f"{previous[1]} {text}")  # a choice that wraps
        else:
            entries.append((kind, text))
    return entries, margin


def _spoken_heading(text: str) -> str:
    """Capitals can be spelled out letter by letter by a voice, so write them normally."""
    text = re.sub(r",(?=\S)", ", ", text.strip())
    check = _CHECK.search(text)
    if check:
        skill = text[: check.start()].strip().title()
        number = re.search(r"\d+", check.group()).group()
        result = text[check.end():].strip().lower()
        text = f"{skill + ', difficulty' if skill else 'Difficulty'} {number}: {result}"
    elif is_heading(text):
        text = text.title()
    return text if text.endswith((".", "!", "?", '"')) else text + "."


def panel_speech(
    entries: Sequence[Entry], heard: Sequence[Tuple[str, str]], read: Iterable[str]
) -> Tuple[str, List[Tuple[str, str]]]:
    """panel_segments() as one piece of text."""
    segments, remember = panel_segments(entries, heard, read)
    return " ".join(text for _kind, text in segments), remember


def panel_segments(
    entries: Sequence[Entry], heard: Sequence[Tuple[str, str]], read: Iterable[str]
) -> Tuple[List[Tuple[Optional[str], str]], List[Tuple[str, str]]]:
    """
    Returns what to say about this read of the panel as (type, text) pieces, and what to
    remember once it's said. The type is one of READ_OPTIONS, or None for dialogue and
    descriptions; the description under a check counts as "checks".
    `heard` holds (group, sentence) pairs. A heading is spoken only with a new first sentence
    under it, and a button only alongside something else.
    """
    read = set(read)
    memory = {
        group: [sentence for g, sentence in heard if g == group] for group in ("text", "reply")
    }
    parts: List[Tuple[Optional[str], str]] = []
    buttons: List[Tuple[Optional[str], str]] = []
    remember: List[Tuple[str, str]] = []
    heading: Optional[Entry] = None
    for kind, text in entries:
        if kind in ("name", "check"):
            heading = (kind, text)
        elif kind == "body":
            sentences = split_sentences(text)
            fresh = new_sentences(text, memory["text"])
            if fresh:
                option = {"name": "names", "check": "checks"}.get(heading[0]) if heading else None
                if option in read and fresh[0] == sentences[0]:
                    parts.append((option, _spoken_heading(heading[1])))
                voice = "checks" if option == "checks" else None
                parts.extend((voice, sentence) for sentence in fresh)
                remember.extend(("text", s) for s in fresh)
            heading = None
        elif kind in ("choice", "reply"):
            group = "text" if kind == "choice" else "reply"
            numbered = _NUMBER.match(text)
            words = numbered.group(2) if numbered else text
            if sentence_key(words) and not _already_heard(
                sentence_key(words), [sentence_key(s) for s in memory[group]]
            ):
                remember.append((group, words))
                if ("choices" if kind == "choice" else "reply") in read:
                    spoken = f"{numbered.group(1)}. {words}" if numbered else words
                    if not spoken.endswith((".", "!", "?", '"', ")")):
                        spoken += "."
                    parts.append(("choices" if kind == "choice" else "reply", spoken))
        elif kind == "button":
            buttons.append(("buttons", _spoken_heading(text)))
    if parts and "buttons" in read:
        parts.extend(buttons)
    return parts, remember
