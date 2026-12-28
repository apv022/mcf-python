"""Exact text rules: normalization (14.5), counting (14.7), and label text (28.8)."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

# The Unicode property White_Space. `str.isspace` also accepts U+001C to U+001F.
WHITE_SPACE = "\t\n\v\f\r \u0085\u00a0\u1680" + "".join(map(chr, range(0x2000, 0x200B)))
WHITE_SPACE += "\u2028\u2029\u202f\u205f\u3000"
MARKDOWN_CHARACTERS = str.maketrans(dict.fromkeys("\\`*_~#>[]()|", " "))
SPACE_RUN = re.compile(f"[{WHITE_SPACE}]+")


def is_blank(text: str) -> bool:
    return not text.strip(WHITE_SPACE)


def normalize_answer(text: str, options: dict[str, Any] | None = None) -> str:
    """The form in which short answers are compared (Section 14.5)."""
    options = options or {}
    form = options.get("unicode", "NFC")

    def normalize(value: str) -> str:
        return value if form == "none" else unicodedata.normalize(form, value)

    text = normalize(text)
    if options.get("trim", True):
        text = text.strip(WHITE_SPACE)
    if options.get("collapse_whitespace", False):
        text = SPACE_RUN.sub(" ", text)
    if not options.get("case_sensitive", False):
        text = normalize(text.casefold())
    return text


def _plain(text: str) -> str:
    return unicodedata.normalize("NFC", text).translate(MARKDOWN_CHARACTERS)


def words(text: str) -> list[str]:
    separated = "".join(
        " " if unicodedata.category(character).startswith("P") else character
        for character in _plain(text)
    )
    return [word for word in SPACE_RUN.split(separated) if word]


def count_words(text: str) -> int:
    return len(words(text))


def count_sentences(text: str) -> int:
    ended = re.findall(r"[^.!?]+(?=[.!?])", _plain(text))
    return sum(not is_blank(part) for part in ended)


def count_keywords(text: str, keywords: list[str]) -> int:
    """How many of the keywords occur in the text as consecutive words."""
    found = [word.casefold() for word in words(text)]
    count = 0
    for keyword in keywords:
        wanted = [word.casefold() for word in words(keyword)]
        size = len(wanted)
        if size and any(
            found[start : start + size] == wanted for start in range(len(found) - size + 1)
        ):
            count += 1
    return count


LABEL_PART = re.compile(
    r"\\(?P<escape>[_^{}\\])"
    r"|(?P<sign>[_^])(?:\{(?P<braced>(?:\\[_^{}\\]|[^}\\])*)\}"
    rf"|(?P<single>[^{{}}_^\\{WHITE_SPACE}]))"
    r"|(?P<character>[\s\S])"
)


def label_runs(source: str) -> list[dict[str, str]]:
    """Label text as runs of `{text, script}`, with script `base`, `sub`, or `sup`."""
    runs: list[dict[str, str]] = []
    for part in LABEL_PART.finditer(source):
        if part["sign"] is None:
            text = part["escape"] or part["character"]
            if runs and runs[-1]["script"] == "base":
                runs[-1]["text"] += text
            else:
                runs.append({"text": text, "script": "base"})
            continue
        text = part["single"] or re.sub(r"\\([_^{}\\])", r"\1", part["braced"] or "")
        if text:
            runs.append({"text": text, "script": "sub" if part["sign"] == "_" else "sup"})
    return runs
