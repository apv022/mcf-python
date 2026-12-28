"""The lexical grammar of lessons (Section 10 of MCF 1.1 and 1.2)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from markdown_it import MarkdownIt
from markdown_it.token import Token

ACTIVITY_OPEN = ":::mcf-activity"
HEADER_CLOSE = ":::"
ACTIVITY_END = ":::mcf-end"
DELIMITER = "---"

BLOCKS = MarkdownIt("commonmark")

Report = Callable[[str, str, int], None]
"""Called with an error code, a message, and a line number counted from 1."""


@dataclass(slots=True)
class Fence:
    """A fenced code block of the body itself, not of a list, quotation, or HTML block."""

    info: str
    marker: str
    content: str
    first: int
    last: int
    """Index of the line after the closing fence, within the body."""


@dataclass(slots=True)
class RawActivity:
    header: str
    header_line: int
    body: list[str]
    body_line: int


@dataclass(slots=True)
class RawLesson:
    frontmatter: str = ""
    activities: list[RawActivity] = field(default_factory=list)


def find_fences(lines: list[str]) -> list[Fence]:
    tokens: list[Token] = []
    BLOCKS.block.parse("\n".join(lines), BLOCKS, {}, tokens)
    return [
        Fence(token.info.strip(), token.markup[:1], token.content, *token.map)
        for token in tokens
        if token.type == "fence" and token.level == 0 and token.map
    ]


def _body_end(lines: list[str], start: int) -> int | None:
    """The first end marker at or after `start` that is not inside a fence."""
    markers = [index for index in range(start, len(lines)) if lines[index] == ACTIVITY_END]
    tried = 0
    size = 1
    while tried < len(markers):
        # Read up to twice as many markers each time: usually the first one already ends the body.
        candidates = markers[:size]
        fences = find_fences(lines[start : candidates[-1] + 1])
        for marker in candidates[tried:]:
            if not any(fence.first <= marker - start < fence.last for fence in fences):
                return marker
        tried = len(candidates)
        size *= 2
    return None


def _outside(lines: list[str], index: int, report: Report) -> int:
    """Skip blank lines and comments from `index` to the next activity or the end."""
    reported = False
    while index < len(lines) and lines[index] != ACTIVITY_OPEN:
        rest = lines[index].strip()
        while rest.startswith("<!--"):
            line = index
            close = rest.find("-->", 4)
            while close < 0 and line + 1 < len(lines):
                line += 1
                rest = lines[line]
                close = rest.find("-->")
            if close < 0:
                rest = "<!--"
                break
            index = line
            rest = rest[close + 3 :].strip()
        if rest and not reported:
            message = "Only blank lines and complete comments may stand outside an activity."
            report("MCF_LESSON_CONTENT_OUTSIDE_ACTIVITY", message, index + 1)
            reported = True
        index += 1
    return index


def read_lesson(source: str, report: Report) -> RawLesson | None:
    """Split a lesson into frontmatter and activities."""
    source = source.replace("\r\n", "\n")
    if "\r" in source:
        line = source[: source.index("\r")].count("\n") + 1
        report("MCF_LESSON_FRONTMATTER_INVALID", "Lone CR line endings are invalid.", line)
        source = source.replace("\r", "\n")
    lines = source.split("\n")
    if lines[0] != DELIMITER:
        report("MCF_LESSON_FRONTMATTER_INVALID", "A lesson must start with the line ---.", 1)
        return None
    try:
        front_end = lines.index(DELIMITER, 1)
    except ValueError:
        report("MCF_LESSON_FRONTMATTER_INVALID", "The frontmatter has no closing --- line.", 1)
        return None
    lesson = RawLesson("\n".join(lines[1:front_end]))
    index = _outside(lines, front_end + 1, report)
    while index < len(lines):
        opened = index
        try:
            header_end = lines.index(HEADER_CLOSE, opened + 1)
        except ValueError:
            message = "The activity header has no closing ::: line."
            report("MCF_ACTIVITY_UNTERMINATED", message, opened + 1)
            return lesson
        end = _body_end(lines, header_end + 1)
        if end is None:
            message = "The activity has no :::mcf-end line outside a code fence."
            report("MCF_ACTIVITY_UNTERMINATED", message, opened + 1)
            return lesson
        lesson.activities.append(
            RawActivity(
                "\n".join(lines[opened + 1 : header_end]),
                opened + 2,
                lines[header_end + 1 : end],
                header_end + 2,
            )
        )
        index = _outside(lines, end + 1, report)
    return lesson
