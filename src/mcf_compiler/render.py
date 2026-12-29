"""Sanitized Markdown, media, math, question, and page rendering."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, quote, urlparse

import bleach
from latex2mathml.converter import convert as mathml
from markdown_it import MarkdownIt

from .html_text import escape
from .model import Course, Lesson, Question
from .render12 import figure_html, pending_notice, steps_html, supported, unsupported_question_html

MARKDOWN = MarkdownIt("commonmark", {"html": True}).enable("table")
MEDIA_RE = re.compile(r"@\[(audio|video)\]\((\S+)(?:\s+(?:\"([^\"]*)\"|'([^']*)'))?\)")
IMAGE_RE = re.compile(r"(!\[[^\]]*\]\()([^\s)]+)([^)]*\))")
LINK_RE = re.compile(r"(?<!!)(\[[^\]]+\]\()([^\s)]+)([^)]*\))")
DISPLAY_MATH_RE = re.compile(r"\$\$([\s\S]*?)\$\$")
INLINE_MATH_RE = re.compile(r"(?<!\\)\$([^\n$]+)\$")

# A packaged SVG or HTML file that is opened as a page could run scripts beside the course.
ACTIVE_LINK_RE = re.compile(
    r'<a href="\.\./[^"?#]*\.(?:svgz?|x?html?|xml)(?:[?#][^"]*)?"', re.IGNORECASE
)

ALLOWED_TAGS = set(bleach.sanitizer.ALLOWED_TAGS) | {
    "p",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "pre",
    "img",
    "audio",
    "video",
    "source",
    "iframe",
    "figure",
    "figcaption",
    "small",
    "span",
    "div",
    "table",
    "thead",
    "tbody",
    "tr",
    "th",
    "td",
    "math",
    "mrow",
    "mi",
    "mn",
    "mo",
    "mtext",
    "mspace",
    "ms",
    "mfrac",
    "msqrt",
    "mroot",
    "mstyle",
    "merror",
    "mpadded",
    "mphantom",
    "mfenced",
    "menclose",
    "msub",
    "msup",
    "msubsup",
    "munder",
    "mover",
    "munderover",
    "mmultiscripts",
    "mtable",
    "mtr",
    "mtd",
    "semantics",
    "annotation",
}
ALLOWED_ATTRIBUTES: dict[str, list[str]] = {
    "*": ["class", "data-mcf-question", "data-mcf-figure", "data-mcf-steps"],
    "img": ["src", "alt", "title", "loading"],
    "audio": ["src", "controls", "preload"],
    "video": ["src", "controls", "preload"],
    "iframe": [
        "src",
        "title",
        "loading",
        "referrerpolicy",
        "allow",
        "allowfullscreen",
    ],
    "a": ["href", "target", "rel", "class"],
    "code": ["class"],
    "span": ["class", "aria-hidden"],
    "div": ["class", "data-mcf-question"],
    "math": ["xmlns", "display", "alttext"],
    "annotation": ["encoding"],
    "mo": ["stretchy", "fence", "separator", "accent", "form"],
    "mspace": ["width", "height", "depth"],
    "mstyle": ["displaystyle", "scriptlevel", "mathvariant"],
    "mtable": ["columnalign", "rowspacing", "columnspacing"],
    "mtd": ["columnalign", "rowalign"],
}


def safe_url(url: str) -> str:
    return url if re.match(r"^(?:https?:|mailto:|#|\.\./)", url, re.IGNORECASE) else "#"


def local_url(source: str, lesson: Lesson, course: Course) -> str:
    if re.match(r"^(?:https?:|youtube:)", source, re.IGNORECASE):
        return source
    if source.startswith("asset:"):
        asset_id = source.removeprefix("asset:")
        declared = next(
            (asset.get("source") for asset in course.assets or [] if asset.get("id") == asset_id),
            None,
        )
        if not isinstance(declared, str):
            return "#"
        source = declared
        absolute = (course.root / source).resolve()
    else:
        absolute = ((course.root / lesson.source).parent / source).resolve()
    try:
        relative = absolute.relative_to(course.root.resolve()).as_posix()
    except ValueError:
        return "#"
    return f"../{relative}" if relative else "#"


def youtube_video_id(source: str) -> str | None:
    provider = re.fullmatch(r"youtube:([A-Za-z0-9_-]+)", source)
    if provider:
        return provider.group(1)
    try:
        parsed = urlparse(source)
        host = (parsed.hostname or "").lower().removeprefix("www.")
        parts = [part for part in parsed.path.split("/") if part]
        if host == "youtu.be":
            return parts[0] if parts else None
        if host in {"youtube.com", "m.youtube.com", "youtube-nocookie.com"}:
            if parsed.path == "/watch":
                return parse_qs(parsed.query).get("v", [None])[0]
            if len(parts) >= 2 and parts[0] in {"embed", "shorts", "live"}:
                return parts[1] if re.fullmatch(r"[A-Za-z0-9_-]+", parts[1]) else None
    except ValueError:
        return None
    return None


def _math(source: str) -> str:
    expressions: list[tuple[str, bool]] = []
    token_prefix = "MCFMATHPLACEHOLDER"
    while token_prefix in source:
        token_prefix += "_"

    def protect(match: re.Match[str], display: bool) -> str:
        expressions.append((match.group(1).strip() if display else match.group(1), display))
        return f"{token_prefix}{len(expressions) - 1}END"

    protected = DISPLAY_MATH_RE.sub(lambda match: protect(match, True), source)
    protected = INLINE_MATH_RE.sub(lambda match: protect(match, False), protected)
    rendered = MARKDOWN.render(protected)

    def restore(match: re.Match[str]) -> str:
        expression, display = expressions[int(match.group(1))]
        try:
            converted = mathml(expression, display="block" if display else "inline")
            wrapped = f'<span class="katex">{converted}</span>'
            return f'<span class="katex-display">{wrapped}</span>' if display else wrapped
        except Exception as error:  # latex2mathml intentionally has varied parse exceptions
            return f'<span class="katex-error" title="{escape(error)}">{escape(expression)}</span>'

    return re.sub(rf"{re.escape(token_prefix)}(\d+)END", restore, rendered)


def rich(source: str, lesson: Lesson, course: Course) -> str:
    def media(match: re.Match[str]) -> str:
        kind, reference = match.group(1), match.group(2)
        label = match.group(3) or match.group(4) or ""
        video_id = youtube_video_id(reference) if kind == "video" else None
        if video_id:
            safe_id = escape(video_id)
            description = escape(label or "Remote video")
            link_label = escape(label or "video")
            return (
                '<div class="remote-media">'
                f'<iframe src="https://www.youtube-nocookie.com/embed/{safe_id}" '
                f'title="{description}" loading="lazy" '
                'referrerpolicy="strict-origin-when-cross-origin" '
                'allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; '
                'picture-in-picture; web-share" allowfullscreen></iframe>'
                '<a class="remote-video-fallback" '
                f'href="https://www.youtube.com/watch?v={safe_id}" '
                'target="_blank" rel="noopener noreferrer">'
                f'<img src="https://i.ytimg.com/vi/{safe_id}/hqdefault.jpg" alt="">'
                f"<span>Open {link_label} on YouTube</span></a>"
                "<small>Remote media — internet required. YouTube embeds require an HTTP server; "
                "direct-file readers can use the link above.</small></div>"
            )
        url = escape(safe_url(local_url(reference, lesson, course)))
        caption = f"<figcaption>{escape(label)}</figcaption>" if label else ""
        notice = (
            "<small>Remote media — internet required</small>"
            if re.match(r"^https?:", reference, re.IGNORECASE)
            else ""
        )
        return (
            f'<figure><{kind} controls preload="metadata" src="{url}"></{kind}>'
            f"{caption}{notice}</figure>"
        )

    authored = MEDIA_RE.sub(media, source)
    authored = IMAGE_RE.sub(
        lambda match: (
            f"{match.group(1)}{safe_url(local_url(match.group(2), lesson, course))}{match.group(3)}"
        ),
        authored,
    )

    def link(match: re.Match[str]) -> str:
        reference = match.group(2)
        url = (
            reference
            if re.match(r"^(?:https?:|mailto:|#)", reference, re.IGNORECASE)
            else safe_url(local_url(reference, lesson, course))
        )
        return f"{match.group(1)}{url}{match.group(3)}"

    authored = LINK_RE.sub(link, authored)
    clean = bleach.clean(
        _math(authored),
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        protocols={"http", "https", "mailto"},
        strip=True,
        strip_comments=True,
    )
    return ACTIVE_LINK_RE.sub(r"\g<0> download", clean)


def package_url(target: str, course: Course) -> str:
    """The address, seen from a lesson page, of a package path or `asset:ID`."""
    if target.startswith("asset:"):
        name = target.removeprefix("asset:")
        target = next(asset["source"] for asset in course.assets or [] if asset["id"] == name)
    return f"../{target}"


def question_html(question: Question, lesson: Lesson, course: Course, *, assessment: bool) -> str:
    figure_link = ""
    if question.figure is not None:
        anchor = f"figure-{escape(lesson.id)}-{escape(question.figure)}"
        figure_link = f'<p><a href="#{anchor}">Figure for this question</a></p>\n'
    if not supported(question):
        return unsupported_question_html(
            question, lesson, lambda source: rich(source, lesson, course), figure_link
        )
    name = f"{lesson.id}-{question.id}"
    if question.type in {"multiple_choice", "multiple_select"}:
        input_type = "checkbox" if question.type == "multiple_select" else "radio"
        control = "\n".join(
            f'<label class="option"><input type="{input_type}" name="{escape(name)}" '
            f'value="{escape(option.id)}"> <span>{rich(option.text, lesson, course)}</span>'
            + (
                f'<small class="response-feedback hidden" '
                f'data-option-feedback="{escape(option.id)}">'
                f"{rich(option.feedback, lesson, course)}</small>"
                if option.feedback
                else ""
            )
            + "</label>"
            for option in question.options or []
        )
    elif question.type == "true_false":
        control = "\n".join(
            f'<label class="option"><input type="radio" name="{escape(name)}" value="{value}"> '
            f"{'True' if value == 'true' else 'False'}</label>"
            for value in ("true", "false")
        )
    elif question.type in {"essay", "open_response"}:
        label = "Essay" if question.type == "essay" else "Open"
        control = f'<textarea rows="7" aria-label="{label} response"></textarea>'
    elif question.type == "matching":
        control = "\n".join(
            '<label class="matching-item">'
            f"<span>{rich(premise.text, lesson, course)}</span>"
            f'<select data-premise="{escape(premise.id)}" '
            f'aria-label="Match {escape(premise.text)}"><option value="">Choose…</option>'
            + "".join(
                f'<option value="{escape(response.id)}">{escape(response.text)}</option>'
                for response in question.responses or []
            )
            + "</select></label>"
            for premise in question.premises or []
        )
    elif question.type == "ordering":
        control = '<ol class="ordering-list" aria-label="Items to order">' + "\n".join(
            f'<li class="ordering-item" data-ordering-item="{escape(item.id)}">'
            f"<span>{rich(item.text, lesson, course)}</span>"
            '<span class="ordering-actions">'
            f'<button type="button" data-move="up" aria-label="Move {escape(item.text)} up">'
            "Move up</button>"
            f'<button type="button" data-move="down" aria-label="Move {escape(item.text)} down">'
            "Move down</button></span></li>"
            for item in question.items or []
        )
        control += "</ol>"
    else:
        input_type = "number" if question.type == "numeric" else "text"
        step = ' step="any"' if question.type == "numeric" else ""
        unit = f'<span class="unit">{escape(question.unit)}</span>' if question.unit else ""
        control = (
            f'<div class="text-with-unit"><input class="text-response" '
            f'type="{input_type}"{step} aria-label="Response">{unit}</div>'
        )
    hint_button = '<button class="hint-button" type="button">Hint</button>' if question.hint else ""
    check_label = (
        "Submit response"
        if question.evaluation in {"manual", "ungraded"}
        else (
            "Check completion"
            if question.evaluation == "completion" or question.type in {"essay", "open_response"}
            else "Check answer"
        )
    )
    check_button = (
        "" if assessment else f'<button class="check-button" type="button">{check_label}</button>'
    )
    hint = (
        f'<div class="hint hidden">{rich(question.hint, lesson, course)}</div>'
        if question.hint
        else ""
    )
    explanation = (
        f'<div class="explanation hidden">{rich(question.explanation, lesson, course)}</div>'
        if question.explanation
        else ""
    )
    fallback = (
        '<p class="evaluation-fallback">This response requires manual evaluation. '
        "The static reader saves the response but does not assign correctness.</p>"
        if question.evaluation == "manual"
        else (
            '<p class="evaluation-fallback">This ungraded response is saved without '
            "correctness evaluation.</p>"
            if question.evaluation == "ungraded"
            else ""
        )
    )
    rubric = _resolve_rubric(question.rubric, lesson, course)
    return f"""<section class="question" data-id="{escape(question.id)}"
  data-type="{escape(question.type)}">
  <div class="prompt">{rich(question.prompt, lesson, course)}</div>{figure_link}
  <div class="responses">{control}</div>
  <div class="question-actions">{hint_button}{check_button}</div>
  {hint}
  <div class="feedback" aria-live="polite"></div>
  {explanation}
  {fallback}
  {_rubric_html(rubric) if rubric else ""}
</section>"""


def _resolve_rubric(
    rubric_id: str | None, lesson: Lesson, course: Course
) -> dict[str, object] | None:
    if not rubric_id:
        return None
    return next(
        (
            rubric
            for rubric in [*(lesson.rubrics or []), *(course.rubrics or [])]
            if rubric.get("id") == rubric_id
        ),
        None,
    )


def _rubric_html(rubric: dict[str, object]) -> str:
    rows = []
    criteria = rubric.get("criteria", [])
    if not isinstance(criteria, list):
        criteria = []
    for criterion in criteria:
        if not isinstance(criterion, dict):
            continue
        levels = "".join(
            f"<li>{escape(level.get('description'))} — {escape(level.get('points'))} points</li>"
            for level in criterion.get("levels", [])
            if isinstance(level, dict)
        )
        rows.append(
            f'<tr><th scope="row">{escape(criterion.get("description"))}</th>'
            f"<td><ul>{levels}</ul></td></tr>"
        )
    return (
        f'<section class="rubric" aria-label="{escape(rubric.get("title"))} rubric">'
        f"<h3>{escape(rubric.get('title'))}</h3>"
        f"<table><thead><tr><th>Criterion</th><th>Levels</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
        "<p>Review against this rubric is required; the static reader does not grade it.</p>"
        "</section>"
    )


def _assignment_html(activity: object, lesson: Lesson, course: Course) -> str:
    submission = getattr(activity, "submission", None)
    if not isinstance(submission, dict):
        return ""
    modes = submission.get("modes", [])
    controls = []
    if "text" in modes:
        controls.append(
            '<label>Text response<textarea rows="6" data-assignment-text></textarea></label>'
        )
    if "url" in modes:
        controls.append('<label>URL response<input type="url" data-assignment-url></label>')
    if "file" in modes:
        multiple = "" if submission.get("maximum_files") == 1 else " multiple"
        accept = submission.get("accepted_media_types")
        accept_attr = (
            f' accept="{escape(",".join(accept))}' + '"' if isinstance(accept, list) else ""
        )
        controls.append(
            f'<label>Choose local file metadata<input type="file" '
            f"data-assignment-files{multiple}{accept_attr}></label>"
        )
    fields = [f"<dt>Modes</dt><dd>{escape(', '.join(modes))}</dd>"]
    for key, label in (
        ("minimum_files", "Minimum files"),
        ("maximum_files", "Maximum files"),
        ("maximum_file_size", "Maximum file size"),
    ):
        if key in submission:
            suffix = " bytes" if key == "maximum_file_size" else ""
            fields.append(f"<dt>{label}</dt><dd>{escape(submission[key])}{suffix}</dd>")
    if submission.get("accepted_media_types"):
        fields.append(
            "<dt>Accepted media types</dt>"
            f"<dd>{escape(', '.join(submission['accepted_media_types']))}</dd>"
        )
    fields.append(
        f"<dt>Evaluation</dt><dd>{escape(getattr(activity, 'evaluation', None) or 'manual')}</dd>"
    )
    rubric = _resolve_rubric(getattr(activity, "rubric", None), lesson, course)
    return (
        '<section class="assignment-ui"><h3>Submission requirements</h3>'
        f"<dl>{''.join(fields)}</dl>{''.join(controls)}"
        '<button type="button" class="assignment-submit">Submit locally</button>'
        '<p class="assignment-result" aria-live="polite"></p>'
        "<p>Text and URL responses can be stored in this browser. File names remain "
        "available only for this browser session. Persistent upload and instructor "
        "delivery require a host platform.</p>"
        f"{_rubric_html(rubric) if rubric else ''}</section>"
    )


def lesson_body(lesson: Lesson, course: Course) -> str:
    sections: list[str] = []

    def as_html(source: str) -> str:
        return rich(source, lesson, course)

    def address(target: str) -> str:
        return package_url(target, course)

    for activity in lesson.activities:
        body = rich(activity.content, lesson, course)
        for question in activity.questions:
            body = body.replace(
                f'<div data-mcf-question="{question.id}"></div>',
                question_html(question, lesson, course, assessment=activity.type == "assessment"),
            )
        for block in activity.blocks or []:
            if block["kind"] in {"figure", "steps"}:
                data = block[block["kind"]]
                shown = (
                    figure_html(data, lesson, as_html, address)
                    if block["kind"] == "figure"
                    else steps_html(data, lesson, as_html)
                )
                body = body.replace(f'<div data-mcf-{block["kind"]}="{data["id"]}"></div>', shown)
        type_label = (
            ""
            if activity.type == "notes"
            else (f'<span class="eyebrow">{escape(activity.type)}</span>')
        )
        notes_button = (
            '<button class="notes-complete" type="button">Mark notes complete</button>'
            if activity.type == "notes"
            else ""
        )
        assessment_button = (
            f"{pending_notice(activity.questions)}"
            '<button class="assessment-submit" type="button">Submit assessment</button>'
            '<p class="assessment-result" aria-live="polite"></p>'
            if activity.type == "assessment"
            else ""
        )
        assignment_fallback = (
            _assignment_html(activity, lesson, course) if activity.type == "assignment" else ""
        )
        sections.append(
            f"""<section class="activity" data-activity="{escape(activity.id)}"
  data-type="{escape(activity.type)}">
  <header>{type_label}<h2>{escape(activity.title or activity.id)}</h2></header>
  <div class="questions">{body}</div>
  {notes_button}
  {assessment_button}
  {assignment_fallback}
</section>"""
        )
    return "\n".join(sections)


def page(
    title: str,
    language: str,
    body: str,
    css: str = "styles.css",
    script: str | None = None,
    extra_css: str | None = None,
) -> str:
    return f"""<!doctype html>
<html lang="{escape(language)}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>{escape(title)}</title>
  <link rel="stylesheet" href="{escape(css)}">
  {f'<link rel="stylesheet" href="{escape(extra_css)}">' if extra_css else ""}
</head>
<body>
{body}
{f'<script src="{escape(script)}"></script>' if script else ""}
</body>
</html>
"""


def encoded_lesson_id(lesson_id: str) -> str:
    return quote(lesson_id, safe="")
