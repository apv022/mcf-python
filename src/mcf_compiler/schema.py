"""Validation against the bundled JSON Schemas of the specification."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from importlib.resources import files
from typing import Any

from jsonschema import FormatChecker  # type: ignore[import-untyped]
from jsonschema.exceptions import ValidationError  # type: ignore[import-untyped]
from jsonschema.validators import validator_for  # type: ignore[import-untyped]
from referencing import Registry, Resource

from .language import valid_language
from .model import ValidationIssue
from .yaml_profile import diagnostic

DIRECTORIES = {"1.0": "1.0", "1.1": "1.1", "1.2-rc.1": "1.2"}
ABSOLUTE_URI = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:[^\s<>\"{}|\\^`\x00-\x1f]*")
FORMATS = FormatChecker(formats=())
FORMATS.checks("bcp47")(lambda value: not isinstance(value, str) or valid_language(value))
FORMATS.checks("uri")(
    lambda value: not isinstance(value, str) or ABSOLUTE_URI.fullmatch(value) is not None
)


@lru_cache(maxsize=4)
def _schemas(version: str) -> tuple[dict[str, dict[str, Any]], Registry[Any]]:
    root = files("mcf_compiler").joinpath("schemas", DIRECTORIES[version])
    schemas: dict[str, dict[str, Any]] = {}
    registry: Registry[Any] = Registry()
    for item in root.iterdir():
        if item.name.endswith(".json"):
            schema = json.loads(item.read_text(encoding="utf-8"))
            schema.setdefault("$id", f"https://mcf.local/{version}/{item.name}")
            schemas[item.name] = schema
            registry = registry.with_resource(schema["$id"], Resource.from_contents(schema))
    return schemas, registry.crawl()


@lru_cache(maxsize=256)
def _validator(version: str, schema_name: str, definition: str | None) -> Any:
    # Building a validator, and above all checking a schema against its meta-schema, is far
    # more work than validating a question, so it happens once for each schema.
    schemas, registry = _schemas(version)
    schema = schemas[schema_name]
    validator_class = validator_for(schema)
    validator_class.check_schema(schema)
    if definition is not None:
        schema = {"$schema": schema["$schema"], "$ref": f"{schema['$id']}#/$defs/{definition}"}
    return validator_class(schema, registry=registry, format_checker=FORMATS)


def schema_errors(
    value: Any, version: str, schema_name: str, definition: str | None = None
) -> list[ValidationError]:
    """The errors of `value`, ordered by place. `definition` selects one of the `$defs`."""
    errors = list(_validator(version, schema_name, definition).iter_errors(value))
    real = [error for error in errors if error.validator != "unevaluatedProperties"]
    # After another error in the same object, every property counts as unevaluated.
    errors = real + [
        error
        for error in errors
        if error.validator == "unevaluatedProperties"
        and not any(list(other.path)[: len(error.path)] == list(error.path) for other in real)
    ]
    return sorted(errors, key=lambda item: [str(part) for part in item.absolute_path])


def error_message(error: ValidationError) -> str:
    place = "/".join(str(part) for part in error.absolute_path) or "$"
    message = error.message if len(error.message) <= 300 else error.message[:300] + "..."
    return f"{place}: {message}"


def validate_schema(
    value: Any,
    version: str,
    schema_name: str,
    file: str,
    *,
    code: str = "MCF_SCHEMA_INVALID",
    definition: str | None = None,
    object_id: str | None = None,
) -> list[ValidationIssue]:
    return [
        diagnostic(code, file, error_message(error), object_id=object_id)
        for error in schema_errors(value, version, schema_name, definition)
    ]
