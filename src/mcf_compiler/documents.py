"""Schema errors with the codes of the catalog, and extension support."""

from __future__ import annotations

from typing import Any

from .model import ValidationIssue
from .package_files import path_fault
from .schema import error_message, schema_errors
from .yaml_profile import diagnostic

ID_PATTERN = "^[a-z][a-z0-9._-]*$"
EXTENSION_PATTERN = "^[a-z0-9-]+(?:\\.[a-z0-9-]+){2,}$"


def document_issues(
    value: Any,
    version: str,
    schema: str,
    file: str,
    code: str = "MCF_SCHEMA_INVALID",
    *,
    definition: str | None = None,
    object_id: str | None = None,
) -> list[ValidationIssue]:
    """Schema errors of a manifest, chapter, frontmatter, or header.

    `code` is used where the catalog has nothing more specific.
    """
    issues = []
    for error in schema_errors(value, version, schema, definition):
        path = list(error.absolute_path)
        chosen = code
        if path[:1] == ["rubrics"]:
            chosen = "MCF_RUBRIC_INVALID"
        elif path[:1] == ["completion"]:
            continue  # `validate_completion11` says more precisely what is wrong
        elif error.validator == "format" and error.validator_value == "bcp47":
            chosen = "MCF_LANGUAGE_INVALID"
        elif error.validator == "pattern" and error.validator_value == EXTENSION_PATTERN:
            chosen = "MCF_EXTENSION_NAME_INVALID"
        elif error.validator == "pattern" and error.validator_value == ID_PATTERN:
            chosen = "MCF_ID_INVALID"
        elif (
            isinstance(error.instance, str)
            and (path[-1:] in (["source"], ["entry"], ["cover"]) or path[:1] == ["lessons"])
            and path_fault(error.instance)
        ):
            continue  # reported with a path code when the file is resolved
        issues.append(diagnostic(chosen, file, error_message(error), object_id=object_id))
    return issues


def validate_extensions(
    value: Any,
    issues: list[ValidationIssue],
    file: str,
    supported: set[str],
    object_id: str | None = None,
) -> None:
    """Report extensions that are not supported. Their form is checked by the schemas."""
    if not isinstance(value, dict):
        return
    for name, entry in value.items():
        if name in supported or not isinstance(entry, dict):
            continue
        required = entry.get("required") is True
        code = f"MCF_EXTENSION_{'REQUIRED' if required else 'OPTIONAL'}_UNSUPPORTED"
        severity = "error" if required else "info"
        message = f'Extension "{name}" is not supported.'
        issues.append(diagnostic(code, file, message, severity, object_id))
