"""YAML loading and scalar validation helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any, TypeAlias, cast

from .model import ValidationIssue
from .yaml_profile import YamlError, diagnostic, load_yaml

Data: TypeAlias = dict[str, Any]


def add_issue(issues: list[ValidationIssue], file: str, message: str) -> None:
    issues.append(ValidationIssue(file=file, message=message))


def as_object(value: object) -> Data:
    return cast(Data, value) if isinstance(value, dict) else {}


def read_source(path: Path) -> str:
    """Read UTF-8 text without changing its line endings."""
    return path.read_bytes().decode("utf-8")


def load_yaml_text(raw: str, display: str, issues: list[ValidationIssue], kind: str) -> Data:
    """Read the YAML of an MCF 1.0 package."""
    try:
        return as_object(load_yaml(raw, version="1.0"))
    except YamlError as error:
        label = f"{kind} YAML" if kind else "YAML"
        code = "MCF_YAML_DUPLICATE_KEY" if error.reason == "duplicate" else "MCF_YAML_INVALID"
        issues.append(diagnostic(code, display, f"Invalid {label}: {error}"))
        return {}


def load_yaml_file(path: Path, display: str, issues: list[ValidationIssue]) -> Data:
    try:
        return load_yaml_text(read_source(path), display, issues, "")
    except FileNotFoundError:
        issues.append(diagnostic("MCF_FILE_MISSING", display, "The file does not exist."))
        return {}
    except (OSError, UnicodeError) as error:
        issues.append(diagnostic("MCF_YAML_INVALID", display, f"Invalid YAML: {error}"))
        return {}


def text(
    data: Data,
    key: str,
    file: str,
    issues: list[ValidationIssue],
    *,
    required: bool = True,
) -> str | None:
    value = data.get(key)
    if isinstance(value, str) and value:
        return value
    if required:
        add_issue(issues, file, f'Required field "{key}" must be a non-empty string.')
    return None


def optional_text(data: Data, key: str, file: str, issues: list[ValidationIssue]) -> str | None:
    """An optional string. MCF 1.0 allows it to be empty."""
    if key not in data:
        return None
    value = data[key]
    if isinstance(value, str):
        return value
    add_issue(issues, file, f'Field "{key}" must be a string.')
    return None


def string_list(
    value: object, key: str, file: str, issues: list[ValidationIssue]
) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return cast(list[str], value)
    add_issue(issues, file, f'Field "{key}" must be a list of strings.')
    return None
