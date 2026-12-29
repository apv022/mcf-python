"""The YAML profile of MCF (Section 4), read without YAML 1.1 behaviour.

PyYAML supplies the scanner and the event parser. It follows YAML 1.1, so this module
decides itself what a plain scalar means, builds the values from the events, and corrects
the scanner where 1.1 and 1.2 differ: tabs as separation, `?` inside plain flow scalars,
and U+0085, U+2028, and U+2029, which are ordinary characters in YAML 1.2.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from typing import Any

import yaml
from yaml.events import (
    AliasEvent,
    DocumentStartEvent,
    MappingEndEvent,
    MappingStartEvent,
    ScalarEvent,
    SequenceEndEvent,
    SequenceStartEvent,
    StreamEndEvent,
)
from yaml.parser import Parser
from yaml.reader import Reader
from yaml.scanner import Scanner
from yaml.tokens import ScalarToken

from .model import ValidationIssue

MAXIMUM_DEPTH = 100
MAXIMUM_NODES = 2_000_000
CORE = "tag:yaml.org,2002:"

INTEGER = re.compile(r"[-+]?[0-9]+")
FLOAT = re.compile(r"[-+]?(\.[0-9]+|[0-9]+(\.[0-9]*)?)([eE][-+]?[0-9]+)?")
CORE_INFINITE = re.compile(r"[-+]?\.(inf|Inf|INF)|\.(nan|NaN|NAN)")


class YamlError(Exception):
    """The profile does not accept the document. `reason`: `invalid`, `duplicate`, or `depth`."""

    def __init__(self, message: str, mark: Any = None, reason: str = "invalid") -> None:
        super().__init__(message)
        self.reason = reason
        self.line = mark.line + 1 if mark is not None else None
        self.column = mark.column + 1 if mark is not None else None


def diagnostic(
    code: str,
    file: str,
    message: str,
    severity: str = "error",
    object_id: str | None = None,
    location: dict[str, int] | None = None,
) -> ValidationIssue:
    return ValidationIssue(
        file=file,
        message=message,
        severity=severity,  # type: ignore[arg-type]
        code=code,
        object_id=object_id,
        location=location,
    )


def _integer(text: str) -> int:
    try:
        return int(text)
    except ValueError as error:  # Python limits the length of a decimal integer
        raise OverflowError from error


def plain_scalar_mcf12(text: str) -> Any:
    """Section 4 of MCF 1.2: the short list of spellings, everything else is a string."""
    if text in {"", "~", "null"}:
        return None
    if text in {"true", "false"}:
        return text == "true"
    if INTEGER.fullmatch(text):
        return _integer(text)
    if FLOAT.fullmatch(text):
        return float(text)
    if CORE_INFINITE.fullmatch(text):
        return math.inf  # no MCF value: refused with every other number that is not finite
    return text


def plain_scalar_core(text: str) -> Any:
    """The YAML 1.2 core schema, which MCF 1.0 and 1.1 packages use."""
    if text in {"", "~", "null", "Null", "NULL"}:
        return None
    if text in {"true", "True", "TRUE", "false", "False", "FALSE"}:
        return text.lower() == "true"
    if INTEGER.fullmatch(text):
        return _integer(text)
    if re.fullmatch(r"0o[0-7]+", text):
        return int(text[2:], 8)
    if re.fullmatch(r"0x[0-9a-fA-F]+", text):
        return int(text[2:], 16)
    if FLOAT.fullmatch(text):
        return float(text)
    if CORE_INFINITE.fullmatch(text):
        return math.nan if "n" in text.lower().lstrip("+-.")[:1] else math.inf
    return text


class _Events(Reader, Scanner, Parser):
    def __init__(self, source: str) -> None:
        Reader.__init__(self, source)
        Scanner.__init__(self)
        Parser.__init__(self)

    def _skip_tabs(self) -> bool:
        """Skip white space that contains a tab, where YAML 1.2 allows it."""
        length = 0
        while self.peek(length) in " \t":
            length += 1
        if self.peek(length) not in "\0\r\n#" and not self.flow_level:
            start = max(self.buffer.rfind(end, 0, self.pointer) for end in "\r\n") + 1
            indentation = not self.buffer[start : self.pointer].strip(" ")
            if indentation and self.column <= self.indent:
                return False
            # No block collection may start after a tab.
            self.allow_simple_key = False
        self.forward(length)
        return True

    def scan_to_next_token(self) -> None:
        while True:
            while self.peek() == " ":
                self.forward()
            if self.peek() == "\t" and not self._skip_tabs():
                return
            if self.peek() == "#":
                while self.peek() not in "\0\r\n":
                    self.forward()
            if not self.scan_line_break():
                return
            if not self.flow_level:
                self.allow_simple_key = True

    def scan_plain(self) -> ScalarToken:
        chunks: list[str] = []
        start_mark = end_mark = self.get_mark()
        indent = self.indent + 1
        spaces: list[str] | None = []
        while self.peek() != "#":
            length = 0
            while True:
                character = self.peek(length)
                if character in "\0 \t\r\n" or (self.flow_level and character in ",[]{}"):
                    break
                following = "\0 \t\r\n,[]{}" if self.flow_level else "\0 \t\r\n"
                if character == ":" and self.peek(length + 1) in following:
                    break
                length += 1
            if length == 0:
                break
            self.allow_simple_key = False
            chunks.extend(spaces or [])
            chunks.append(self.prefix(length))
            self.forward(length)
            end_mark = self.get_mark()
            spaces = self.scan_plain_spaces(indent, start_mark)
            if not spaces or (not self.flow_level and self.column < indent):
                break
        return ScalarToken("".join(chunks), True, start_mark, end_mark)

    def scan_plain_spaces(self, indent: int, start_mark: Any) -> list[str] | None:
        length = 0
        while self.peek(length) in " \t":
            length += 1
        if self.peek(length) not in "\r\n":
            if self.peek(length) == "\0":
                return None
            spaces = self.prefix(length)
            self.forward(length)
            return [spaces] if spaces else None
        self.forward(length)
        breaks: list[str] = []
        self.scan_line_break()
        self.allow_simple_key = True
        while True:
            if self.prefix(3) in {"---", "..."} and self.peek(3) in "\0 \t\r\n":
                return None
            length = 0
            while self.peek(length) == " ":
                length += 1
            blank = length
            while self.peek(blank) in " \t":
                blank += 1
            if self.peek(blank) not in "\r\n":
                break
            self.forward(blank)
            breaks.append(self.scan_line_break())
        self.forward(length)
        if self.column >= indent:
            while self.peek() in " \t":
                self.forward()
        return breaks or [" "]


class _Builder:
    def __init__(self, source: str, plain: Callable[[str], Any], aliases: bool) -> None:
        self.events = _Events(source)
        self.plain = plain
        self.aliases = aliases
        self.anchors: dict[str, tuple[Any, int]] = {}
        self.nodes = 0

    def document(self) -> Any:
        self.events.get_event()
        if self.events.check_event(StreamEndEvent):
            raise YamlError("MCF YAML must contain exactly one document.")
        start = self.events.get_event()
        assert isinstance(start, DocumentStartEvent)
        value = self.node(0)
        self.events.get_event()
        if not self.events.check_event(StreamEndEvent):
            raise YamlError("MCF YAML must contain exactly one document.", start.start_mark)
        return value

    def node(self, depth: int) -> Any:
        event = self.events.get_event()
        before = self.nodes
        self.nodes += 1
        if depth > MAXIMUM_DEPTH:
            raise YamlError(
                f"YAML is nested more than {MAXIMUM_DEPTH} levels deep.", event.start_mark, "depth"
            )
        if isinstance(event, AliasEvent):
            if not self.aliases:
                raise YamlError("Aliases are not permitted.", event.start_mark)
            if event.anchor not in self.anchors:
                raise YamlError(f"Undefined or recursive alias {event.anchor!r}.", event.start_mark)
            value, size = self.anchors[event.anchor]
            self.nodes += size
            if self.nodes > MAXIMUM_NODES:
                raise YamlError("Aliases expand to too many nodes.", event.start_mark)
            return value
        if event.anchor is not None and not self.aliases:
            raise YamlError("Anchors are not permitted.", event.start_mark)
        value = self.value(event, depth)
        if event.anchor is not None:
            self.anchors[event.anchor] = (value, self.nodes - before)
        return value

    def value(self, event: Any, depth: int) -> Any:
        if isinstance(event, ScalarEvent):
            return self.scalar(event)
        expected = "seq" if isinstance(event, SequenceStartEvent) else "map"
        if event.tag not in {None, "!", CORE + expected}:
            raise YamlError(f"The tag {event.tag!r} is not permitted.", event.start_mark)
        if isinstance(event, SequenceStartEvent):
            items = []
            while not self.events.check_event(SequenceEndEvent):
                items.append(self.node(depth + 1))
            self.events.get_event()
            return items
        assert isinstance(event, MappingStartEvent)
        result: dict[Any, Any] = {}
        while not self.events.check_event(MappingEndEvent):
            key_event = self.events.peek_event()
            key = self.node(depth + 1)
            mark = key_event.start_mark
            if not isinstance(key, str):
                raise YamlError("Mapping keys must be strings.", mark)
            if not self.aliases and key == "<<" and key_event.implicit[0]:
                raise YamlError("Merge keys are not permitted.", mark)
            if key in result:
                raise YamlError(f"The key {key!r} occurs more than once.", mark, "duplicate")
            result[key] = self.node(depth + 1)
        self.events.get_event()
        return result

    def scalar(self, event: ScalarEvent) -> Any:
        text = event.value
        tag = event.tag
        try:
            if tag is None:
                value = self.plain(text) if event.implicit[0] else text
            elif tag in {"!", CORE + "str"}:
                return text
            else:
                value = self.plain(text)
                if tag == CORE + "float" and type(value) is int:
                    value = float(value)
                types = {"null": type(None), "bool": bool, "int": int, "float": float}
                if type(value) is not types.get(tag.removeprefix(CORE)):
                    raise YamlError(f"The tag {tag!r} is not permitted here.", event.start_mark)
            if isinstance(value, (int, float)) and not math.isfinite(value):
                raise OverflowError
        except OverflowError as error:
            raise YamlError("Numbers must be finite.", event.start_mark) from error
        return value


def load_yaml(source: str, *, version: str = "1.1") -> Any:
    """Read one YAML document of a package of this MCF version. Raises `YamlError`.

    MCF 1.0 asks for valid YAML only, so anchors and aliases are allowed there.
    """
    placeholders: dict[str, str] = {}
    for character in "\x85\u2028\u2029":
        if character in source:
            stand_in = next(
                chr(code)
                for code in range(0xE000, 0xF8FF)
                if chr(code) not in source and chr(code) not in placeholders
            )
            placeholders[stand_in] = character
            source = source.replace(character, stand_in)
    scalar = plain_scalar_core if version in {"1.0", "1.1"} else plain_scalar_mcf12

    def restore(text: str) -> str:
        for stand_in, character in placeholders.items():
            text = text.replace(stand_in, character)
        return text

    plain = (lambda text: scalar(restore(text))) if placeholders else scalar
    try:
        value = _Builder(source, plain, version == "1.0").document()
    except yaml.MarkedYAMLError as error:
        message = error.problem or error.context or "Invalid YAML."
        raise YamlError(
            message[:1].upper() + message[1:], error.problem_mark or error.context_mark
        ) from error
    except yaml.YAMLError as error:
        raise YamlError(str(error).splitlines()[0]) from error
    return _restore_strings(value, restore) if placeholders else value


def _restore_strings(value: Any, restore: Callable[[str], str]) -> Any:
    if isinstance(value, str):
        return restore(value)
    if isinstance(value, list):
        return [_restore_strings(item, restore) for item in value]
    if isinstance(value, dict):
        return {restore(key): _restore_strings(item, restore) for key, item in value.items()}
    return value


def parse_mcf_yaml(
    source: str,
    file: str,
    issues: list[ValidationIssue],
    code: str = "MCF_YAML_INVALID",
    *,
    version: str = "1.1",
    first_line: int = 1,
    duplicate_code: str = "MCF_YAML_DUPLICATE_KEY",
) -> Any:
    """Read one YAML document, or report why not and return an empty mapping.

    `first_line` is the line of `file` on which `source` starts.
    """
    if source.startswith("\ufeff"):
        issues.append(diagnostic(code, file, "UTF-8 byte-order marks are not allowed."))
        return {}
    try:
        return load_yaml(source, version=version)
    except YamlError as error:
        location = None
        if error.line is not None and error.column is not None:
            location = {"line": error.line + first_line - 1, "column": error.column}
        codes = {"duplicate": duplicate_code, "depth": "MCF_SECURITY_POLICY_REJECTED"}
        issues.append(
            diagnostic(codes.get(error.reason, code), file, str(error), location=location)
        )
        return {}
