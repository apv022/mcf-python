"""Packages and lessons of MCF 1.1 and 1.2.

Both versions share their package layout, lesson grammar, and activity rules. What 1.2 adds to
a lesson body is in `lesson12.py`.
"""

from __future__ import annotations

import base64
import hashlib
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any, cast

from .documents import document_issues, validate_extensions
from .language import valid_language
from .lesson12 import LessonBlocks, parse_reference
from .lesson_grammar import ACTIVITY_OPEN, Fence, RawActivity, find_fences, read_lesson
from .model import Activity, Chapter, Lesson, McfPackage, Question, ValidationIssue
from .package_files import FileError, PackageFiles, path_fault
from .question import parse_question
from .schema import error_message, schema_errors
from .yaml_profile import diagnostic, parse_mcf_yaml
from .yamlio import read_source

__all__ = [
    "parse_lesson11",
    "parse_package11",
    "parse_question11",
    "valid_language",
    "validate_asset11",
    "validate_completion11",
    "validate_relationship11",
    "validate_rubric11",
]

KINDS = {
    "course": "course",
    "module": "module",
    "lesson": "lesson",
    "question_bank": "questionBank",
    "asset_collection": "assetCollection",
}
ACTIVITY_TYPES = {"notes", "practice", "assessment", "assignment"}
MAXIMUM_COMPLETION_DEPTH = 8
COMMON_METADATA = (
    "subjects",
    "keywords",
    "level",
    "estimated_duration",
    "prerequisites",
    "learning_outcomes",
)


def _add(
    issues: list[ValidationIssue],
    code: str,
    file: str,
    message: str,
    object_id: str | None = None,
    line: int | None = None,
) -> None:
    location = {"line": line} if line is not None else None
    issues.append(diagnostic(code, file, message, object_id=object_id, location=location))


def _duplicates(values: Iterable[Any]) -> list[Any]:
    counts = Counter(value for value in values if isinstance(value, str))
    return [value for value, count in counts.items() if count > 1]


def _metadata(data: dict[str, Any]) -> dict[str, Any]:
    return {key: data[key] for key in COMMON_METADATA if key in data}


def _of_type(data: dict[str, Any], key: str, kind: type) -> Any:
    """An optional field. A wrong type has been reported by its schema and reads as absent."""
    value = data.get(key)
    return value if isinstance(value, kind) else None


def _text(data: dict[str, Any], key: str) -> str | None:
    return cast(str | None, _of_type(data, key, str))


def validate_relationship11(
    value: Any, file: str = "manifest.yaml", version: str = "1.1"
) -> list[ValidationIssue]:
    return document_issues(value, version, "common.schema.json", file, definition="relationship")


def validate_asset11(
    value: Any, file: str = "manifest.yaml", version: str = "1.1"
) -> list[ValidationIssue]:
    issues = document_issues(value, version, "asset.schema.json", file)
    for _, source in _asset_sources(value):
        fault = path_fault(source)
        if fault is not None:
            _add(issues, fault.code, file, str(fault))
    return issues


def _asset_sources(asset: Any) -> list[tuple[str, str]]:
    """The local files of an asset record, each with the field that names it."""
    if not isinstance(asset, dict):
        return []
    records: list[tuple[str, Any]] = [("source", asset)]
    for key in ("transcript", "audio_description"):
        records.append((key, asset.get(key)))
    for key in ("captions", "alternates"):
        entries = asset.get(key)
        records.extend((key, entry) for entry in (entries if isinstance(entries, list) else []))
    return [
        (key, record["source"])
        for key, record in records
        if isinstance(record, dict) and isinstance(record.get("source"), str)
    ]


def validate_rubric11(
    value: Any, file: str = "manifest.yaml", version: str = "1.1"
) -> list[ValidationIssue]:
    issues = [
        diagnostic("MCF_RUBRIC_INVALID", file, error_message(error))
        for error in schema_errors(value, version, "rubric.schema.json")
    ]
    if not issues:
        issues = _rubric_semantics(value, file)
    return issues


def _rubric_semantics(rubric: dict[str, Any], file: str) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    rubric_id = rubric["id"]
    if _duplicates(criterion["id"] for criterion in rubric["criteria"]):
        _add(issues, "MCF_ID_DUPLICATE", file, "Criterion IDs repeat.", rubric_id)
    for criterion in rubric["criteria"]:
        levels = criterion["levels"]
        if _duplicates(level["id"] for level in levels):
            message = f'Level IDs of criterion "{criterion["id"]}" repeat.'
            _add(issues, "MCF_ID_DUPLICATE", file, message, rubric_id)
        if len({level["points"] for level in levels}) != len(levels):
            message = f'Two levels of criterion "{criterion["id"]}" have equal points.'
            _add(issues, "MCF_RUBRIC_INVALID", file, message, rubric_id)
    return issues


def _rubrics(
    data: dict[str, Any], file: str, issues: list[ValidationIssue], version: str
) -> set[str]:
    """Check the declared rubrics beyond their schema and return their IDs."""
    rubrics = data.get("rubrics")
    if not isinstance(rubrics, list):
        return set()
    for rubric in rubrics:
        if not schema_errors(rubric, version, "rubric.schema.json"):
            issues.extend(_rubric_semantics(rubric, file))
    ids = [rubric.get("id") for rubric in rubrics if isinstance(rubric, dict)]
    for repeated in _duplicates(ids):
        _add(issues, "MCF_ID_DUPLICATE", file, f'Rubric "{repeated}" is declared twice.', repeated)
    return {item for item in ids if isinstance(item, str)}


def validate_completion11(
    value: Any,
    activities: set[str],
    questions: set[str],
    file: str,
    depth: int = 1,
    version: str = "1.1",
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    if depth > MAXIMUM_COMPLETION_DEPTH:
        message = f"Completion expressions are nested more than {MAXIMUM_COMPLETION_DEPTH} deep."
        _add(issues, "MCF_COMPLETION_INVALID", file, message)
        return issues
    entries = next(iter(value.values())) if isinstance(value, dict) and len(value) == 1 else None
    if (
        not isinstance(value, dict)
        or set(value) not in ({"all"}, {"any"})
        or not isinstance(entries, list)
        or not entries
    ):
        message = "A completion expression has exactly one of `all` and `any`, a non-empty list."
        _add(issues, "MCF_COMPLETION_INVALID", file, message)
        return issues
    for entry in entries:
        if isinstance(entry, dict) and ("all" in entry or "any" in entry):
            issues.extend(
                validate_completion11(entry, activities, questions, file, depth + 1, version)
            )
            continue
        errors = schema_errors(entry, version, "common.schema.json", "completionCondition")
        if errors:
            for error in errors:
                _add(issues, "MCF_COMPLETION_INVALID", file, error_message(error))
            continue
        kind = "activity" if "activity" in entry else "question"
        target = entry[kind]
        if target not in (activities if kind == "activity" else questions):
            message = f'A completion condition names the unknown {kind} "{target}".'
            _add(issues, "MCF_COMPLETION_REFERENCE_UNRESOLVED", file, message, target)
    return issues


def parse_question11(
    value: Any,
    file: str,
    issues: list[ValidationIssue],
    supported_extensions: set[str] | None = None,
    files: PackageFiles | None = None,
    line: int | None = None,
) -> Question | None:
    question = parse_question(value, file, issues, "1.1", files=files, line=line)
    if question is not None:
        validate_extensions(question.extensions, issues, file, supported_extensions or set())
    return question


def _reference_fence(
    fence: Fence, file: str, line: int, issues: list[ValidationIssue], supported: set[str]
) -> dict[str, Any] | None:
    """Read a question reference of MCF 1.1."""
    count = len(issues)
    code = "MCF_QUESTION_YAML_INVALID"
    raw = parse_mcf_yaml(fence.content, file, issues, code, first_line=line + 1)
    return parse_reference(raw, file, issues, supported, "1.1") if len(issues) == count else None


def _question_fence(
    fence: Fence,
    file: str,
    line: int,
    issues: list[ValidationIssue],
    supported: set[str],
    files: PackageFiles,
) -> Question | None:
    """Read a question fence of MCF 1.1."""
    count = len(issues)
    code = "MCF_QUESTION_YAML_INVALID"
    raw = parse_mcf_yaml(fence.content, file, issues, code, first_line=line + 1)
    if len(issues) != count:
        return None
    if not isinstance(raw, dict):
        _add(issues, code, file, "A question must be one YAML mapping.", line=line)
        return None
    return parse_question11(raw, file, issues, supported, files, line)


def _activity_header(
    raw: RawActivity,
    file: str,
    issues: list[ValidationIssue],
    supported: set[str],
    version: str,
) -> dict[str, Any]:
    count = len(issues)
    code = "MCF_ACTIVITY_HEADER_INVALID"
    line = raw.header_line - 1
    header = parse_mcf_yaml(
        raw.header, file, issues, code, version=version, first_line=raw.header_line
    )
    if len(issues) != count:
        return {}
    if not isinstance(header, dict):
        _add(issues, code, file, "An activity header must be one YAML mapping.", line=line)
        return {}
    activity_id = _text(header, "id")
    kind = header.get("type")
    if isinstance(kind, str) and kind not in ACTIVITY_TYPES:
        message = f'Unsupported activity type "{kind}".'
        _add(issues, "MCF_ACTIVITY_TYPE_UNSUPPORTED", file, message, activity_id, line)
        return header
    pool = header.get("question_pool_size")
    if isinstance(pool, int) and not isinstance(pool, bool) and pool < 1:
        # Reported once, with the code for pools.
        header = {key: value for key, value in header.items() if key != "question_pool_size"}
        message = "question_pool_size must be positive."
        _add(issues, "MCF_QUESTION_POOL_INVALID", file, message, activity_id, line)
    issues.extend(
        document_issues(header, version, "activity.schema.json", file, code, object_id=activity_id)
    )
    submission = header.get("submission")
    if len(issues) == count and isinstance(submission, dict):
        maximum = submission.get("maximum_files")
        if maximum is not None and submission.get("minimum_files", 0) > maximum:
            message = "minimum_files is larger than maximum_files."
            _add(issues, code, file, message, activity_id, line)
    validate_extensions(header.get("extensions"), issues, file, supported)
    return header


def _parse_activity(
    raw: RawActivity,
    file: str,
    issues: list[ValidationIssue],
    supported: set[str],
    version: str,
    files: PackageFiles,
    lesson_blocks: LessonBlocks | None,
) -> Activity:
    header = _activity_header(raw, file, issues, supported, version)
    fences = find_fences(raw.body)
    for index, line_text in enumerate(raw.body):
        if line_text == ACTIVITY_OPEN and not any(
            fence.first <= index < fence.last for fence in fences
        ):
            message = "Activities cannot be nested."
            _add(issues, "MCF_ACTIVITY_NESTED", file, message, line=raw.body_line + index)
    questions: list[Question] = []
    references: list[dict[str, Any]] = []
    content: list[str] = []
    blocks: list[dict[str, Any]] | None = None
    if lesson_blocks is not None:
        blocks = lesson_blocks.read_body(raw, fences, references, content)
    else:
        done = 0
        for fence in fences:
            if fence.info not in {"mcf-question", "mcf-question-ref"}:
                continue
            line = raw.body_line + fence.first
            content.extend(raw.body[done : fence.first])
            done = fence.last
            if fence.info == "mcf-question":
                question = _question_fence(fence, file, line, issues, supported, files)
                if question is not None:
                    questions.append(question)
                    content.append(f'<div data-mcf-question="{question.id}"></div>')
            else:
                reference = _reference_fence(fence, file, line, issues, supported)
                if reference is not None:
                    references.append(reference)
                    name = f"{reference['bank']}:{reference['question']}"
                    content.append(f'<div data-mcf-question-ref="{name}"></div>')
        content.extend(raw.body[done:])
    activity_id = _text(header, "id") or "invalid"
    pool = _of_type(header, "question_pool_size", int)
    available = sum(fence.info in {"mcf-question", "mcf-question-ref"} for fence in fences)
    if pool is not None and pool > available:
        message = f"question_pool_size is {pool}, but the activity has {available} questions."
        _add(issues, "MCF_QUESTION_POOL_INVALID", file, message, activity_id, raw.header_line - 1)
    passing = header.get("passing_score")
    return Activity(
        id=activity_id,
        type=_text(header, "type") or "invalid",
        content="\n".join(content),
        questions=questions,
        title=_text(header, "title"),
        passing_score=float(passing) if isinstance(passing, (int, float)) else None,
        randomize=_of_type(header, "randomize", bool),
        question_pool_size=pool,
        evaluation=_text(header, "evaluation"),
        submission=_of_type(header, "submission", dict),
        rubric=_text(header, "rubric"),
        question_references=references or None,
        extensions=_of_type(header, "extensions", dict),
        metadata=_metadata(header),
        blocks=blocks,
    )


def parse_lesson(
    source: str,
    file: str,
    issues: list[ValidationIssue],
    supported: set[str],
    version: str,
    files: PackageFiles,
) -> Lesson:
    """Read a lesson. Links, rubrics, and completion are checked by `check_lesson`."""

    def report(code: str, message: str, line: int) -> None:
        _add(issues, code, file, message, line=line)

    start = len(issues)
    raw = read_lesson(source, report)
    if raw is None:
        return Lesson("invalid", "", file)
    if not raw.activities and len(issues) == start:
        _add(issues, "MCF_SCHEMA_INVALID", file, "A lesson needs at least one activity.")
    count = len(issues)
    code = "MCF_LESSON_FRONTMATTER_INVALID"
    front = parse_mcf_yaml(raw.frontmatter, file, issues, code, version=version, first_line=2)
    if len(issues) == count:
        issues.extend(document_issues(front, version, "lesson-frontmatter.schema.json", file, code))
    front = front if isinstance(front, dict) else {}
    if "completion" in front and not isinstance(front["completion"], dict):
        _add(issues, "MCF_COMPLETION_INVALID", file, "`completion` must be a mapping.")
    validate_extensions(front.get("extensions"), issues, file, supported)
    lesson_blocks = None
    if version not in {"1.0", "1.1"}:
        lesson_blocks = LessonBlocks(file, issues, supported, version, files)
    activities = [
        _parse_activity(activity, file, issues, supported, version, files, lesson_blocks)
        for activity in raw.activities
    ]
    for repeated in _duplicates(activity.id for activity in activities if activity.id != "invalid"):
        _add(issues, "MCF_ID_DUPLICATE", file, f'Activity ID "{repeated}" repeats.', repeated)
    lesson = Lesson(
        id=_text(front, "id") or "invalid",
        title=_text(front, "title") or "",
        source=file,
        activities=activities,
        description=_text(front, "description"),
        authors=_of_type(front, "authors", list),
        license=_text(front, "license"),
        rubrics=_of_type(front, "rubrics", list),
        completion=_of_type(front, "completion", dict),
        extensions=_of_type(front, "extensions", dict),
        metadata=_metadata(front),
    )
    if lesson_blocks is not None:
        lesson_blocks.finish(lesson)
    else:
        ids = (question.id for activity in activities for question in activity.questions)
        for repeated in _duplicates(ids):
            _add(issues, "MCF_ID_DUPLICATE", file, f'Question ID "{repeated}" repeats.', repeated)
    return lesson


def parse_lesson11(
    source: str,
    file: str,
    issues: list[ValidationIssue],
    supported_extensions: set[str],
) -> Lesson:
    return parse_lesson(source, file, issues, supported_extensions, "1.1", PackageFiles(None))


def check_lesson(
    lesson: Lesson,
    package_rubrics: set[str],
    files: PackageFiles,
    issues: list[ValidationIssue],
    version: str,
) -> None:
    """The rules of a lesson that need the rest of the lesson or the package."""
    file = lesson.source
    rubrics = package_rubrics | _rubrics({"rubrics": lesson.rubrics}, file, issues, version)
    for activity in lesson.activities:
        for owner, rubric in [
            (activity.id, activity.rubric),
            *((question.id, question.rubric) for question in activity.questions),
        ]:
            if rubric is not None and rubric not in rubrics:
                message = f'Rubric "{rubric}" does not resolve.'
                _add(issues, "MCF_RUBRIC_REFERENCE_UNRESOLVED", file, message, owner)
        for error in files.rich_faults(activity.content, file):
            _add(issues, error.code, file, str(error), activity.id)
    if lesson.completion is not None:
        issues.extend(
            validate_completion11(
                lesson.completion,
                {activity.id for activity in lesson.activities},
                {question.id for activity in lesson.activities for question in activity.questions},
                file,
                version=version,
            )
        )


def _load_lesson(
    files: PackageFiles,
    relative: Any,
    owner: str,
    issues: list[ValidationIssue],
    supported: set[str],
    version: str,
) -> Lesson | None:
    if not isinstance(relative, str):
        return None  # reported by the schema
    try:
        source = read_source(files.path(relative))
    except FileError as error:
        _add(issues, error.code, owner, str(error))
        return None
    except (OSError, UnicodeError) as error:
        message = f"The lesson is not readable UTF-8 text: {error}"
        _add(issues, "MCF_LESSON_FRONTMATTER_INVALID", relative, message)
        return None
    return parse_lesson(source, relative, issues, supported, version, files)


def _read_document(
    files: PackageFiles, relative: str, owner: str, issues: list[ValidationIssue], version: str
) -> Any:
    """A YAML file of the package, or None after reporting why not."""
    try:
        source = read_source(files.path(relative))
    except FileError as error:
        _add(issues, error.code, owner, str(error))
        return None
    except (OSError, UnicodeError) as error:
        _add(issues, "MCF_YAML_INVALID", relative, f"The file is not readable UTF-8: {error}")
        return None
    count = len(issues)
    data = parse_mcf_yaml(source, relative, issues, version=version)
    return data if len(issues) == count else None


def _check_assets(
    manifest: dict[str, Any], files: PackageFiles, issues: list[ValidationIssue]
) -> None:
    file = "manifest.yaml"
    assets = _of_type(manifest, "assets", list) or []
    for repeated in _duplicates(asset.get("id") for asset in assets if isinstance(asset, dict)):
        _add(issues, "MCF_ID_DUPLICATE", file, f'Asset ID "{repeated}" repeats.', repeated)
    for asset in assets:
        asset_id = asset.get("id") if isinstance(asset, dict) else None
        object_id = asset_id if isinstance(asset_id, str) else None
        for field, source in _asset_sources(asset):
            try:
                path = files.path(source)
            except FileError as error:
                _add(issues, error.code, file, str(error), object_id)
                continue
            integrity = asset.get("integrity")
            if field != "source" or not isinstance(integrity, str):
                continue
            algorithm, _, encoded = integrity.partition("-")
            if algorithm in {"sha256", "sha384", "sha512"}:
                digest = hashlib.new(algorithm, path.read_bytes()).digest()
                if base64.b64encode(digest).decode("ascii") != encoded:
                    message = "The file does not match the declared integrity value."
                    _add(issues, "MCF_ASSET_INTEGRITY_MISMATCH", file, message, object_id)


def _parse_chapter(
    source: str,
    files: PackageFiles,
    issues: list[ValidationIssue],
    supported: set[str],
    version: str,
) -> Chapter | None:
    try:
        files.path(source, directory=True)
    except FileError as error:
        _add(issues, error.code, "manifest.yaml", str(error))
        return None
    file = f"{source}/chapter.yaml"
    data = _read_document(files, file, file, issues, version)
    if data is None:
        return None
    issues.extend(document_issues(data, version, "chapter.schema.json", file))
    if not isinstance(data, dict):
        return None
    validate_extensions(data.get("extensions"), issues, file, supported)
    lessons = []
    for reference in _of_type(data, "lessons", list) or []:
        relative = f"{source}/{reference}" if isinstance(reference, str) else reference
        lesson = _load_lesson(files, relative, file, issues, supported, version)
        if lesson is not None:
            lessons.append(lesson)
    return Chapter(
        id=_text(data, "id") or "invalid",
        title=_text(data, "title") or "",
        source=source,
        lessons=lessons,
        description=_text(data, "description"),
        extensions=_of_type(data, "extensions", dict),
        metadata=_metadata(data),
    )


def _parse_bank(
    entry: str,
    files: PackageFiles,
    issues: list[ValidationIssue],
    supported: set[str],
    version: str,
) -> tuple[dict[str, Any] | None, list[Question]]:
    data = _read_document(files, entry, "manifest.yaml", issues, version)
    if data is None:
        return None, []
    raw_questions = data.get("questions") if isinstance(data, dict) else None
    header = data
    if isinstance(raw_questions, list) and raw_questions:
        # The questions are checked one by one below, with their own codes.
        placeholder = {"id": "q", "type": "true_false", "prompt": "p", "answer": True}
        header = {**data, "questions": [placeholder]}
    issues.extend(document_issues(header, version, "question-bank.schema.json", entry))
    if not isinstance(data, dict) or not isinstance(raw_questions, list):
        return None, []
    validate_extensions(data.get("extensions"), issues, entry, supported)
    questions = []
    for raw in raw_questions:
        question = parse_question(raw, entry, issues, version, in_bank=True, files=files)
        if question is None:
            continue
        questions.append(question)
        validate_extensions(question.extensions, issues, entry, supported)
    for repeated in _duplicates(question.id for question in questions):
        _add(issues, "MCF_ID_DUPLICATE", entry, f'Question ID "{repeated}" repeats.', repeated)
    return {key: value for key, value in data.items() if key != "questions"}, questions


def parse_package11(
    root: Path,
    manifest: dict[str, Any],
    issues: list[ValidationIssue],
    source_type: str,
    supported_extensions: set[str],
    version: str = "1.1",
) -> McfPackage:
    file = "manifest.yaml"
    supported = supported_extensions
    kind = manifest.get("kind", "course")
    if not isinstance(kind, str) or kind not in KINDS:
        code = "MCF_PACKAGE_KIND_UNSUPPORTED" if isinstance(kind, str) else "MCF_SCHEMA_INVALID"
        _add(issues, code, file, f"Unsupported package kind {kind!r}.")
        kind = "course"
    else:
        issues.extend(
            document_issues(manifest, version, "manifest.schema.json", file, definition=KINDS[kind])
        )
    validate_extensions(manifest.get("extensions"), issues, file, supported)
    files = PackageFiles(root, manifest.get("assets"))
    _check_assets(manifest, files, issues)
    rubrics = _rubrics(manifest, file, issues, version)
    cover = _text(manifest, "cover")
    if cover is not None:
        try:
            files.path(cover)
        except FileError as error:
            _add(issues, error.code, file, str(error))

    chapters: list[Chapter] = []
    lessons: list[Lesson] = []
    lesson: Lesson | None = None
    questions: list[Question] = []
    bank: dict[str, Any] | None = None
    entry = _text(manifest, "entry")

    def sources(key: str) -> list[str]:
        items = _of_type(manifest, key, list) or []
        found = [item.get("source") for item in items if isinstance(item, dict)]
        return [source for source in found if isinstance(source, str)]

    if kind == "course":
        for source in sources("chapters"):
            chapter = _parse_chapter(source, files, issues, supported, version)
            if chapter is not None:
                chapters.append(chapter)
    elif kind == "module":
        for source in sources("lessons"):
            loaded = _load_lesson(files, source, file, issues, supported, version)
            if loaded is not None:
                lessons.append(loaded)
    elif kind == "lesson":
        lesson = _load_lesson(files, entry, file, issues, supported, version)
    elif kind == "question_bank" and entry is not None:
        bank, questions = _parse_bank(entry, files, issues, supported, version)

    content = [lesson] if lesson else lessons + [item for part in chapters for item in part.lessons]
    for name, ids in (
        ("Chapter", [chapter.id for chapter in chapters]),
        ("Lesson", [item.id for item in content]),
    ):
        for repeated in _duplicates(item for item in ids if item != "invalid"):
            _add(issues, "MCF_ID_DUPLICATE", file, f'{name} ID "{repeated}" repeats.', repeated)
    for item in content:
        check_lesson(item, rubrics, files, issues, version)
    return McfPackage(
        mcf=cast(Any, version),
        kind=cast(Any, kind),
        id=_text(manifest, "id") or "invalid",
        title=_text(manifest, "title") or "",
        language=_text(manifest, "language") or "",
        root=root,
        version=_text(manifest, "version"),
        description=_text(manifest, "description"),
        authors=_of_type(manifest, "authors", list),
        license=_text(manifest, "license"),
        cover=cover,
        chapters=chapters,
        lessons=lessons,
        lesson=lesson,
        entry=entry,
        bank=bank,
        questions=questions,
        relationships=_of_type(manifest, "relationships", list),
        assets=_of_type(manifest, "assets", list),
        rubrics=_of_type(manifest, "rubrics", list),
        extensions=_of_type(manifest, "extensions", dict),
        diagnostics=issues,
        source_type=cast(Any, source_type),
        metadata=_metadata(manifest),
    )
