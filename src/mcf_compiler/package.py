"""Version-dispatched public package API."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, cast

from .features import READER_QUESTION_TYPES, reader_features
from .model import Chapter, Course, Lesson, McfPackage, ValidationError, ValidationIssue
from .package_reader import PackageSource, open_package_source
from .parser import parse_course10
from .parser11 import parse_package11
from .schema import validate_schema
from .yaml_profile import YamlError, diagnostic, load_yaml, parse_mcf_yaml
from .yamlio import read_source

VERSIONS = ("1.0", "1.1", "1.2-rc.1")


@dataclass(slots=True)
class ParseOptions:
    expected_version: str | None = None
    supported_extensions: list[str] = field(default_factory=list)
    allow_remote_resources: bool = False
    package_inputs: list[str | Path] = field(default_factory=list)


@dataclass(slots=True)
class ValidationResult:
    valid: bool
    diagnostics: list[ValidationIssue]
    version: str | None = None
    kind: str | None = None
    package: Course | McfPackage | None = None


def validate_package(
    input_path: str | Path, options: ParseOptions | None = None
) -> ValidationResult:
    settings = options or ParseOptions()
    issues: list[ValidationIssue] = []
    source = open_package_source(input_path, issues)
    if source is None:
        return ValidationResult(False, issues)
    parsed: Course | McfPackage | None = None
    declared: str | None = None
    kind: str | None = None
    try:
        raw = read_source(source.root / "manifest.yaml")
        # The version decides which YAML rules apply. The rules of 1.0 are the widest.
        detected = load_yaml(raw.removeprefix("\ufeff"), version="1.0")
    except UnicodeError:
        issues.append(diagnostic("MCF_YAML_INVALID", "manifest.yaml", "The file is not UTF-8."))
    except OSError:
        issues.append(
            diagnostic(
                "MCF_PACKAGE_ENTRY_MISSING", "manifest.yaml", "Package root has no manifest.yaml."
            )
        )
    except YamlError:
        parse_mcf_yaml(raw, "manifest.yaml", issues)
    else:
        manifest = detected if isinstance(detected, dict) else {}
        version = manifest.get("mcf")
        declared = version if isinstance(version, str) else None
        if declared not in VERSIONS:
            message = f"Unsupported MCF version {version!r}."
            issues.append(diagnostic("MCF_VERSION_UNSUPPORTED", "manifest.yaml", message))
        elif settings.expected_version and settings.expected_version != declared:
            message = f"Expected MCF {settings.expected_version}, but the package declares "
            message += f"{declared}."
            issues.append(diagnostic("MCF_VERSION_UNSUPPORTED", "manifest.yaml", message))
        else:
            parsed = _parse(source, raw, declared, issues, settings)
        found = manifest.get("kind", "course")
        kind = parsed.kind if parsed else found if isinstance(found, str) else None
    valid = parsed is not None and not any(item.severity == "error" for item in issues)
    if not valid:
        source.close()
    elif source.temporary and parsed is not None:
        parsed.metadata["_temporary_package_root"] = str(source.temporary)
    return ValidationResult(valid, issues, declared, kind, parsed)


def _parse(
    source: PackageSource,
    raw: str,
    version: str,
    issues: list[ValidationIssue],
    settings: ParseOptions,
) -> Course | McfPackage | None:
    if version == "1.0":
        # ZIP is transport only. Safe extraction happens before exact version dispatch, so
        # the 1.0 parser remains authoritative.
        try:
            course = parse_course10(source.root)
        except ValidationError as error:
            issues.extend(error.issues)
            return None
        course.source_type = source.source_type
        course.diagnostics = issues
        return course
    count = len(issues)
    manifest = parse_mcf_yaml(raw, "manifest.yaml", issues, version=version)
    if len(issues) != count:
        return None
    return parse_package11(
        source.root,
        manifest,
        issues,
        source.source_type,
        set(settings.supported_extensions),
        version,
    )


def parse_package(
    input_path: str | Path, options: ParseOptions | None = None
) -> Course | McfPackage:
    result = validate_package(input_path, options)
    if not result.valid or result.package is None:
        raise ValidationError(result.diagnostics)
    return result.package


def parse_package_set(
    packages: list[str | Path], options: ParseOptions | None = None
) -> list[Course | McfPackage]:
    settings = options or ParseOptions()
    child_options = ParseOptions(
        expected_version=settings.expected_version,
        supported_extensions=settings.supported_extensions,
        allow_remote_resources=settings.allow_remote_resources,
    )
    parsed = [parse_package(path, child_options) for path in packages]
    issues: list[ValidationIssue] = []
    seen: set[tuple[str, str | None]] = set()
    for item in parsed:
        identity = (item.id, item.version)
        if identity in seen:
            issues.append(
                diagnostic(
                    "MCF_PACKAGE_ID_COLLISION",
                    "manifest.yaml",
                    f"Duplicate package identity {identity!r}.",
                )
            )
        seen.add(identity)
    packages_by_id = {item.id: item for item in parsed}
    banks = {
        item.id: item
        for item in parsed
        if isinstance(item, McfPackage) and item.kind == "question_bank"
    }
    for item in parsed:
        for relationship in item.relationships or []:
            if relationship.get("type") == "requires" and (
                (target := packages_by_id.get(str(relationship.get("package")))) is None
                or (
                    relationship.get("version") is not None
                    and relationship.get("version") != target.version
                )
                or (
                    relationship.get("language") is not None
                    and str(relationship.get("language")).lower() != target.language.lower()
                )
            ):
                issues.append(
                    diagnostic(
                        "MCF_RELATIONSHIP_UNRESOLVED",
                        "manifest.yaml",
                        f'Required package "{relationship.get("package")}" is absent.',
                    )
                )
        lessons = (
            [lesson for chapter in item.chapters for lesson in chapter.lessons]
            if item.kind == "course"
            else item.lessons
            if isinstance(item, McfPackage) and item.kind == "module"
            else [item.lesson]
            if isinstance(item, McfPackage) and item.kind == "lesson" and item.lesson
            else []
        )
        for lesson in lessons:
            for activity in lesson.activities:
                for reference in activity.question_references or []:
                    bank = banks.get(str(reference.get("bank")))
                    question = (
                        next(
                            (
                                candidate
                                for candidate in bank.questions
                                if candidate.id == reference.get("question")
                            ),
                            None,
                        )
                        if bank
                        else None
                    )
                    if question is None:
                        issues.append(
                            diagnostic(
                                "MCF_QUESTION_BANK_REFERENCE_UNRESOLVED",
                                lesson.source,
                                f"Question reference {reference!r} does not resolve.",
                            )
                        )
                    else:
                        activity.questions.append(replace(question, source_reference=reference))
    if issues:
        raise ValidationError(issues)
    return parsed


def parse_course(input_path: str | Path, options: ParseOptions | None = None) -> Course:
    settings = options or ParseOptions()
    parsed = (
        parse_package_set([input_path, *settings.package_inputs], settings)[0]
        if settings.package_inputs
        else parse_package(input_path, settings)
    )
    if parsed.kind not in {"course", "module", "lesson"}:
        raise ValidationError(
            [
                diagnostic(
                    "MCF_PACKAGE_KIND_UNSUPPORTED",
                    "manifest.yaml",
                    f"Compilation requires a course, module, or lesson package; "
                    f"received {parsed.kind}.",
                )
            ]
        )
    if isinstance(parsed, Course):
        return parsed
    if parsed.kind == "course":
        chapters = parsed.chapters
    else:
        lessons = parsed.lessons if parsed.kind == "module" else [cast(Lesson, parsed.lesson)]
        chapters = [Chapter(id=parsed.id, title=parsed.title, source="", lessons=lessons)]
    return Course(
        id=parsed.id,
        title=parsed.title,
        language=parsed.language,
        root=parsed.root,
        chapters=chapters,
        mcf=parsed.mcf,
        description=parsed.description,
        authors=parsed.authors,
        license=parsed.license,
        version=parsed.version,
        cover=parsed.cover,
        relationships=parsed.relationships,
        assets=parsed.assets,
        rubrics=parsed.rubrics,
        extensions=parsed.extensions,
        diagnostics=parsed.diagnostics,
        source_type=cast(Any, parsed.source_type),
        # Compilation uses the historical Course adapter internally, but the
        # learner-facing package kind remains part of normalized semantics.
        metadata={
            **parsed.metadata,
            "_source_kind": parsed.kind,
            # The course-shaped compile adapter must not erase the authored
            # standalone entry identity from normalized output.
            **({"entry": parsed.entry} if parsed.kind == "lesson" else {}),
        },
    )


def capabilities(implementation_version: str = "0.0.0") -> dict[str, Any]:
    """The capability declaration of the validator together with its static reader.

    The question types and features added in MCF 1.2 are validated and can be evaluated from
    Python, but the reader shows their fallback, so they are not listed (Section 20). Figures
    are listed when the interactive runtime is packaged.
    """
    return {
        "mcf_capabilities": "1.2-rc.1",
        "implementation": {"name": "mcf-compiler", "version": implementation_version},
        "mcf_versions": list(VERSIONS),
        "conformance": [],
        "package_kinds": ["course", "module", "lesson", "question_bank", "asset_collection"],
        "question_types": list(READER_QUESTION_TYPES),
        "activity_types": ["notes", "practice", "assessment", "assignment"],
        "features": reader_features(),
        "extensions": [],
    }


def validate_capability_declaration(value: Any) -> list[ValidationIssue]:
    """Check a capability document of MCF 1.1 or 1.2."""
    declared = value.get("mcf_capabilities") if isinstance(value, dict) else None
    version = "1.2-rc.1" if declared == "1.2-rc.1" else "1.1"
    return validate_schema(value, version, "capabilities.schema.json", "capabilities.yaml")
