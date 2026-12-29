"""Static reader generation and safe output-library management."""

from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
import tempfile
from dataclasses import asdict, dataclass, replace
from importlib.resources import as_file, files
from pathlib import Path
from typing import Any, cast

from .features import READER_QUESTION_TYPES, fallbacks, has_figure_runtime, reader_features
from .html_text import escape
from .model import Activity, Course, Lesson, ValidationError, ValidationIssue
from .package import ParseOptions, parse_course
from .references import markdown_references
from .render import encoded_lesson_id, lesson_body, package_url, page
from .render12 import package_targets, reader_lesson, rich_strings
from .yaml_profile import diagnostic


@dataclass(frozen=True, slots=True)
class CompileResult:
    course: Course
    directory: Path


@dataclass(frozen=True, slots=True)
class SingleFileResult:
    course: Course
    file: Path


def _without_none(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _without_none(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_without_none(item) for item in value]
    return value


def unique_lessons(course: Course) -> list[Lesson]:
    return [lesson for chapter in course.chapters for lesson in chapter.lessons]


def _activity_data(activity: Activity) -> dict[str, Any]:
    value = asdict(activity)
    metadata = value.pop("metadata", {})
    value.update(metadata)
    return cast(dict[str, Any], _without_none(value))


def _lesson_data(lesson: Lesson) -> dict[str, Any]:
    value = asdict(replace(lesson, figures={}, checks={}))
    del value["figures"], value["checks"]  # the blocks hold them as authored
    metadata = value.pop("metadata", {})
    value.update(metadata)
    value["activities"] = [_activity_data(activity) for activity in lesson.activities]
    return cast(dict[str, Any], _without_none(value))


def course_data(course: Course) -> dict[str, Any]:
    lessons = unique_lessons(course)
    source_kind = str(course.metadata.get("_source_kind", course.kind))
    return cast(
        dict[str, Any],
        _without_none(
            {
                **{key: value for key, value in course.metadata.items() if not key.startswith("_")},
                "mcf": course.mcf,
                "kind": source_kind,
                "id": course.id,
                "title": course.title,
                "language": course.language,
                "description": course.description,
                "authors": course.authors,
                "license": course.license,
                "version": course.version,
                "cover": course.cover,
                "relationships": course.relationships,
                "assets": course.assets,
                "rubrics": course.rubrics,
                "extensions": course.extensions,
                "lesson": _lesson_data(lessons[0]) if source_kind == "lesson" and lessons else None,
                "chapters": [
                    {
                        **chapter.metadata,
                        "id": chapter.id,
                        "title": chapter.title,
                        "description": chapter.description,
                        "extensions": chapter.extensions,
                        "lessons": [
                            {
                                **lesson.metadata,
                                "id": lesson.id,
                                "title": lesson.title,
                                "description": lesson.description,
                                "authors": lesson.authors,
                                "license": lesson.license,
                                "rubrics": lesson.rubrics,
                                "completion": lesson.completion,
                                "extensions": lesson.extensions,
                                "activities": [
                                    _activity_data(activity) for activity in lesson.activities
                                ],
                            }
                            for lesson in chapter.lessons
                        ],
                    }
                    for chapter in course.chapters
                ],
                "lessons": [
                    {
                        **lesson.metadata,
                        "id": lesson.id,
                        "title": lesson.title,
                        "description": lesson.description,
                        "authors": lesson.authors,
                        "license": lesson.license,
                        "rubrics": lesson.rubrics,
                        "completion": lesson.completion,
                        "extensions": lesson.extensions,
                        "activities": [_activity_data(activity) for activity in lesson.activities],
                    }
                    for lesson in lessons
                ],
            }
        ),
    )


def reader_data(course: Course) -> dict[str, Any]:
    """The part of the normalized data that the browser runtime works with."""
    data = course_data(course)
    if course.mcf != "1.2-rc.1":
        return data
    data["lessons"] = [reader_lesson(lesson) for lesson in data["lessons"]]
    data["chapters"] = [{**chapter, "lessons": []} for chapter in data["chapters"]]
    data.pop("lesson", None)
    return data


def _report_fallbacks(course: Course) -> None:
    features = reader_features()
    for lesson in unique_lessons(course):
        for name in fallbacks(lesson, READER_QUESTION_TYPES, features):
            message = f'The reader shows the static form of "{name}".'
            course.diagnostics.append(
                diagnostic("MCF_FEATURE_FALLBACK", lesson.source, message, "info", name)
            )


def _kind_label(course: Course) -> str:
    return str(course.metadata.get("_source_kind", "course"))


def _json(value: object) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False).replace("<", "\\u003c")


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _copy_packaged_file(relative: str, target: Path) -> None:
    resource = files("mcf_compiler").joinpath("assets", relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    with resource.open("rb") as source, target.open("wb") as destination:
        shutil.copyfileobj(source, destination)


def reader_styles() -> str:
    styles = files("mcf_compiler").joinpath("assets", "reader", "styles")
    names = sorted(item.name for item in styles.iterdir() if item.name.endswith(".css"))
    texts = [styles.joinpath(name).read_text(encoding="utf-8") for name in names]
    return "\n".join([*texts, _figure_file("static.css")])


def _figure_file(name: str) -> str:
    return files("mcf_compiler").joinpath("assets", "figures", name).read_text(encoding="utf-8")


def _uses_runtime(course: Course) -> bool:
    lessons = unique_lessons(course)
    return has_figure_runtime() and any(lesson.figures for lesson in lessons)


def _runtime_script() -> str:
    return _figure_file("figures.js") + "\n" + _figure_file("boot.js")


def _copy_packaged_tree(relative: str, target: Path) -> None:
    resource = files("mcf_compiler").joinpath("assets", relative)
    with as_file(resource) as source:
        shutil.copytree(source, target, dirs_exist_ok=True)


def _copy_course_file(course: Course, source: Path, target: Path) -> None:
    try:
        root = course.root.resolve(strict=True)
        lexical_source = Path(os.path.abspath(source))
        relative = lexical_source.relative_to(root)
        resolved_source = lexical_source.resolve(strict=True)
        resolved_source.relative_to(root)
    except (OSError, ValueError) as error:
        raise ValidationError(
            [ValidationIssue(source.as_posix(), "Asset path escapes the course root.")]
        ) from error
    destination = target / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(resolved_source, destination)


def _copy_source_assets(course: Course, target: Path) -> None:
    assets = course.root / "assets"
    if not assets.exists():
        return
    for source in assets.rglob("*"):
        if source.is_dir():
            continue
        _copy_course_file(course, source, target)


def _copy_referenced_files(course: Course, target: Path) -> None:
    if course.cover and not course.cover.lower().startswith(("http:", "https:")):
        _copy_course_file(course, course.root / course.cover, target)
    for lesson in unique_lessons(course):
        fields: list[str] = list(rich_strings(lesson))
        for target_name in package_targets(lesson):
            package_path = package_url(target_name, course).removeprefix("../")
            _copy_course_file(course, course.root / package_path, target)
        for activity in lesson.activities:
            fields.append(activity.content)
            for question in activity.questions:
                fields.extend([question.prompt, question.hint or "", question.explanation or ""])
                fields.extend(option.text for option in question.options or [])
        for content in fields:
            for reference in markdown_references(content):
                if reference.lower().startswith(
                    ("http:", "https:", "youtube:", "mailto:")
                ) or reference.startswith("#"):
                    continue
                if reference.startswith("asset:"):
                    asset_id = reference.removeprefix("asset:")
                    declared = next(
                        (
                            asset.get("source")
                            for asset in course.assets or []
                            if asset.get("id") == asset_id
                        ),
                        None,
                    )
                    if not isinstance(declared, str):
                        continue
                    source = course.root / declared
                else:
                    source = (course.root / lesson.source).parent / reference
                _copy_course_file(course, source, target)


def _contains(parent: Path, child: Path) -> bool:
    try:
        child.relative_to(parent)
    except ValueError:
        return False
    return True


def _canonical_future(path: Path) -> Path:
    cursor = path.absolute()
    suffix: list[str] = []
    while not cursor.exists() and cursor.parent != cursor:
        suffix.append(cursor.name)
        cursor = cursor.parent
    resolved = cursor.resolve()
    return resolved.joinpath(*reversed(suffix))


def _assert_safe_library_output(course: Course, output: Path) -> None:
    source = course.root.resolve()
    output = _canonical_future(output)
    target = _canonical_future(output / course.id)
    if _contains(source, output) or _contains(source, target) or _contains(target, source):
        raise ValueError(
            "Library output overlaps the source course package. "
            "Choose an output directory outside the source package."
        )


def sidebar(course: Course, current: str | None = None) -> str:
    prefix = "" if current else "lessons/"
    chapter_html: list[str] = []
    for chapter in course.chapters:
        links = "\n".join(
            f'      <a class="lesson-link {"current" if lesson.id == current else ""}" '
            f'data-lesson-id="{escape(lesson.id)}" '
            f'href="{prefix}{encoded_lesson_id(lesson.id)}.html">{escape(lesson.title)}</a>'
            for lesson in chapter.lessons
        )
        chapter_html.append(
            f"""    <div>
      <div class="chapter-label">{escape(chapter.title)}</div>
{links}
    </div>"""
        )
    return f"""<aside class="sidebar">
  <a href="../index.html">← Learning library</a>
  <h1>{escape(course.title)}</h1>
  <div class="progress"><i data-progress-bar style="width:0"></i></div>
  <b data-progress>0%</b>
  <nav>
{chr(10).join(chapter_html)}
  </nav>
</aside>"""


def lesson_page(course: Course, lesson: Lesson, index: int, lessons: list[Lesson]) -> str:
    previous = lessons[index - 1] if index else None
    following = lessons[index + 1] if index + 1 < len(lessons) else None
    previous_link = (
        f'<a class="button" href="{encoded_lesson_id(previous.id)}.html">'
        f"← {escape(previous.title)}</a>"
        if previous
        else "<span></span>"
    )
    next_link = (
        f'<a class="button" href="{encoded_lesson_id(following.id)}.html">'
        f"{escape(following.title)} →</a>"
        if following
        else f'<a class="button" href="../index.html">{_kind_label(course).title()} overview</a>'
    )
    description = f"<p>{escape(lesson.description)}</p>" if lesson.description else ""
    body = f"""<div class="course-shell">
{sidebar(course, lesson.id)}
<main class="main">
  <div class="lesson">
    <header class="lesson-header">
      <span class="eyebrow">Lesson {index + 1} of {len(lessons)}</span>
      <h1>{escape(lesson.title)}</h1>
      {description}
    </header>
{lesson_body(lesson, course)}
    <div class="badge hidden">
      <div class="badge-mark">✓</div>
      <h2>{_kind_label(course).title()} complete</h2>
      <p>{escape(course.title)}</p>
      <p>Completed <span data-completion-date></span></p>
    </div>
    <nav class="lesson-nav">
      {previous_link}
      {next_link}
    </nav>
  </div>
</main>
</div>
<script>
window.MCF_COURSE = {_json(reader_data(course))};
</script>"""
    html = page(
        f"{lesson.title} · {course.title}",
        course.language,
        body,
        "../styles.css",
        "../player.js",
        "../katex/katex.min.css",
    )
    if _uses_runtime(course):
        link = '  <link rel="stylesheet" href="../figures.css">\n'
        html = html.replace("</head>", f"{link}</head>", 1)
        html = html.replace("</body>", '<script src="../figures.js"></script>\n</body>')
    return html.replace("<body>", f'<body data-lesson="{escape(lesson.id)}">', 1)


def _library_entry(course: Course) -> dict[str, Any]:
    return cast(
        dict[str, Any],
        _without_none(
            {
                "id": course.id,
                "title": course.title,
                "description": course.description,
                "authors": course.authors,
                "version": course.version,
                "cover": course.cover,
                "kind": _kind_label(course),
                "lessons": [lesson.id for lesson in unique_lessons(course)],
            }
        ),
    )


def update_library(output: Path, course: Course) -> None:
    catalog_file = output / "courses.json"
    catalog: list[dict[str, Any]] = []
    try:
        candidate = json.loads(catalog_file.read_text(encoding="utf-8"))
        if isinstance(candidate, list):
            catalog = [item for item in candidate if isinstance(item, dict)]
    except (OSError, json.JSONDecodeError):
        pass
    catalog = [item for item in catalog if item.get("id") != course.id]
    catalog.append(_library_entry(course))
    catalog.sort(key=lambda item: str(item.get("title", "")).casefold())
    _atomic_write(catalog_file, json.dumps(catalog, indent=2, ensure_ascii=False) + "\n")
    library_runtime = (
        files("mcf_compiler").joinpath("assets", "reader", "library.js").read_text(encoding="utf-8")
    )
    _atomic_write(
        output / "library.js", f"window.MCF_LIBRARY = {_json(catalog)};\n{library_runtime}"
    )
    library_body = """<main class="library">
  <header>
    <span class="eyebrow">Local-first learning</span>
    <h1>Learning library</h1>
    <p>Your compiled MCF packages, available offline.</p>
  </header>
  <section id="courses" class="course-grid"></section>
</main>"""
    _atomic_write(
        output / "index.html",
        page("MCF Learning Library", "en", library_body, "styles.css", "library.js"),
    )
    _atomic_write(output / "styles.css", reader_styles())


def compile_course(
    input_path: str | Path,
    output: str | Path = "courses",
    options: ParseOptions | None = None,
) -> CompileResult:
    course = parse_course(input_path, options)
    _report_fallbacks(course)
    output_root = Path(output).expanduser().resolve()
    _assert_safe_library_output(course, output_root)
    if output_root.exists() and not output_root.is_dir():
        raise OSError(f"Output path is not a directory: {output_root}")
    output_root.mkdir(parents=True, exist_ok=True)
    target = output_root / course.id
    if target.exists() and not target.is_dir():
        raise OSError(f"Course output path is not a directory: {target}")
    staging = Path(tempfile.mkdtemp(prefix=f".{course.id}.tmp-", dir=output_root))
    backup = output_root / f".{course.id}.previous"
    try:
        (staging / "lessons").mkdir()
        data = course_data(course)
        _atomic_write(
            staging / "course.json", json.dumps(data, indent=2, ensure_ascii=False) + "\n"
        )
        _atomic_write(staging / "styles.css", reader_styles())
        _copy_packaged_file("reader/player.js", staging / "player.js")
        if _uses_runtime(course):
            _atomic_write(staging / "figures.js", _runtime_script())
            _atomic_write(staging / "figures.css", _figure_file("figures.css"))
        _copy_packaged_tree("katex", staging / "katex")
        _copy_source_assets(course, staging)
        _copy_referenced_files(course, staging)
        lessons = unique_lessons(course)
        for index, lesson in enumerate(lessons):
            _atomic_write(
                staging / "lessons" / f"{lesson.id}.html",
                lesson_page(course, lesson, index, lessons),
            )
        overview = f"""<div class="course-shell">
{sidebar(course)}
<main class="main">
  <div class="lesson">
    <h1>{escape(course.title)}</h1>
    <p>{escape(course.description or "")}</p>
    <p>{escape(", ".join(course.authors or []))}</p>
    <div class="progress"><i data-progress-bar></i></div>
    <b data-progress>0%</b>
    <p><a class="button" href="lessons/{encoded_lesson_id(lessons[0].id)}.html">\
Start {_kind_label(course)}</a></p>
    <div class="progress-actions">
      <button data-export>Export progress</button>
      <label class="button">Import progress<input data-import type="file"
        accept="application/json" hidden></label>
    </div>
    <div class="badge hidden">
      <div class="badge-mark">✓</div>
      <h2>{_kind_label(course).title()} complete</h2>
      <p>{escape(course.title)}</p>
      <p>Completed <span data-completion-date></span></p>
    </div>
  </div>
</main>
</div>
<script>
window.MCF_COURSE = {_json(reader_data(course))};
</script>"""
        _atomic_write(
            staging / "index.html",
            page(
                course.title,
                course.language,
                overview,
                "styles.css",
                "player.js",
                "katex/katex.min.css",
            ),
        )

        if backup.exists():
            shutil.rmtree(backup)
        if target.exists():
            os.replace(target, backup)
        try:
            os.replace(staging, target)
        except BaseException:
            if backup.exists():
                os.replace(backup, target)
            raise
        if backup.exists():
            shutil.rmtree(backup)
        update_library(output_root, course)
        return CompileResult(course=course, directory=target)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def _data_url(source: Path) -> str:
    import base64

    mime = mimetypes.guess_type(source.name)[0] or "application/octet-stream"
    return f"data:{mime};base64,{base64.b64encode(source.read_bytes()).decode('ascii')}"


def _standalone_assets(course: Course) -> dict[str, str]:
    assets: dict[str, str] = {}
    root = course.root.resolve()
    for source in root.rglob("*"):
        if source.is_file() and re.search(
            r"\.(?:svg|png|jpe?g|webp|gif|mp3|wav|ogg|mp4|webm|woff2?|ttf)$",
            source.name,
            re.IGNORECASE,
        ):
            assets[source.relative_to(root).as_posix()] = _data_url(source)
    if course.cover and not course.cover.lower().startswith(("http:", "https:")):
        source = root / course.cover
        if source.is_file():
            assets[course.cover.replace(os.sep, "/")] = _data_url(source)
    return assets


def _standalone_sidebar(course: Course) -> str:
    chapters = []
    for chapter in course.chapters:
        links = "\n".join(
            f'<a class="lesson-link" data-lesson-id="{escape(lesson.id)}" '
            f'href="#lesson-{encoded_lesson_id(lesson.id)}">{escape(lesson.title)}</a>'
            for lesson in chapter.lessons
        )
        chapters.append(
            f'<div><div class="chapter-label">{escape(chapter.title)}</div>\n{links}</div>'
        )
    return (
        f'<aside class="sidebar"><h1>{escape(course.title)}</h1>'
        '<div class="progress"><i data-progress-bar style="width:0"></i></div>'
        "<b data-progress>0%</b><nav>\n" + "\n".join(chapters) + "\n</nav></aside>"
    )


def compile_single_file(
    input_path: str | Path,
    output: str | Path,
    options: ParseOptions | None = None,
) -> SingleFileResult:
    course = parse_course(input_path, options)
    _report_fallbacks(course)
    root = course.root.resolve()
    target = Path(output).expanduser().resolve()
    if target == root or root in target.parents:
        raise ValueError("Standalone output must not be inside the source course package.")
    lessons = unique_lessons(course)
    sections = []
    for index, lesson in enumerate(lessons):
        description = f"<p>{escape(lesson.description)}</p>" if lesson.description else ""
        sections.append(
            f'<section class="standalone-lesson" id="lesson-{encoded_lesson_id(lesson.id)}" '
            f'data-lesson="{escape(lesson.id)}">'
            f'<header class="lesson-header"><span class="eyebrow">Lesson {index + 1} of '
            f"{len(lessons)}</span><h1>{escape(lesson.title)}</h1>{description}</header>"
            f"{lesson_body(lesson, course)}</section>"
        )
    section_html = "\n".join(sections)
    body = (
        "<style>.standalone-lesson{display:none}.standalone-lesson.active{display:block}</style>"
        f'<div class="course-shell standalone"><div>{_standalone_sidebar(course)}</div>'
        '<main class="main"><div class="lesson">'
        f'<section class="standalone-overview"><h1>{escape(course.title)}</h1>'
        f"<p>{escape(course.description or '')}</p>"
        f"<p>{escape(', '.join(course.authors or []))}</p></section>{section_html}"
        f'<div class="badge hidden"><div class="badge-mark">✓</div>'
        f"<h2>{_kind_label(course).title()} complete</h2>"
        f"<p>{escape(course.title)}</p><p>Completed <span data-completion-date></span></p>"
        "</div></div></main></div>"
        f"<script>window.MCF_COURSE = {_json(reader_data(course))};</script>"
    )
    html = page(
        course.title, course.language, body, "styles.css", "player.js", "katex/katex.min.css"
    )
    html = html.replace("<body>", '<body data-standalone="true">', 1)
    for relative, url in _standalone_assets(course).items():
        html = html.replace(f"../{relative}", url).replace(relative, url)
    styles = reader_styles()
    katex = (
        files("mcf_compiler")
        .joinpath("assets", "katex", "katex.min.css")
        .read_text(encoding="utf-8")
    )
    fonts = files("mcf_compiler").joinpath("assets", "katex", "fonts")
    for resource in fonts.iterdir():
        katex = katex.replace(f"fonts/{resource.name}", _data_url(Path(str(resource))))
    player = (
        files("mcf_compiler").joinpath("assets", "reader", "player.js").read_text(encoding="utf-8")
    )
    html = re.sub(r'<link rel="stylesheet" href="[^"]+">\s*', "", html)
    html = re.sub(r'<script src="[^"]+"></script>\s*', "", html)
    html = html.replace("</head>", f"<style>{styles}</style><style>{katex}</style></head>")
    html = html.replace("</body>", f"<script>{player}</script></body>")
    if _uses_runtime(course):
        script = _runtime_script().replace("</script", "<\\/script")
        html = html.replace("</head>", f"<style>{_figure_file('figures.css')}</style></head>", 1)
        html = html.replace("</body>", f"<script>{script}</script></body>")
    _atomic_write(target, html)
    return SingleFileResult(course=course, file=target)
