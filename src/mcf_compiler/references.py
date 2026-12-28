"""Math spans and references in rich-content source."""

from __future__ import annotations

import re
from collections.abc import Callable

from markdown_it import MarkdownIt

MARKDOWN = MarkdownIt("commonmark")

# Code comes first, then escapes: neither can start math (Section 12). A single `$` opens
# math before a character that is not white space, and closes it after such a character
# unless a digit follows, so that prices stay text.
SPANS = re.compile(
    r"(?P<block>^ {0,3}(?P<fence>`{3,}|~{3,})[^\n]*\n(?:[\s\S]*?\n)?? {0,3}(?P=fence)[`~]*[ \t]*$)"
    r"|(?P<code>(?<!`)(?P<ticks>`+)(?!`)[\s\S]*?(?<!`)(?P=ticks)(?!`))"
    r"|\\\$(?!\$)|\\[^$]"
    r"|\$\$(?P<display>(?:\\.|[^\\$]|\$(?!\$))+?)\$\$"
    r"|\$(?=\S)(?P<inline>(?:\\.|[^\\$\n])+?)(?<!\s)\$(?!\d)",
    re.MULTILINE | re.DOTALL,
)


def replace_math(source: str, replacement: Callable[[str, bool], str]) -> str:
    """Replace every math span by `replacement(tex, is_display)`."""

    def replace(match: re.Match[str]) -> str:
        if match["display"] is not None:
            return replacement(match["display"], True)
        if match["inline"] is not None:
            return replacement(match["inline"], False)
        return match.group()

    return SPANS.sub(replace, source)


def markdown_references(source: str) -> list[str]:
    """The targets of links, images, and media outside code and math."""
    references: list[str] = []
    for token in MARKDOWN.parse(replace_math(source, lambda tex, display: "x")):
        for child in token.children or []:
            name = {"link_open": "href", "image": "src"}.get(child.type)
            target = child.attrGet(name) if name else None
            if isinstance(target, str):
                references.append(target)
    return references
