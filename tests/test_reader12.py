"""The static reader of MCF 1.2 packages (Section 33.2)."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

import pytest

from mcf_compiler import compile_course, compile_single_file, compiler, parse_course
from mcf_compiler.package import capabilities
from mcf_compiler.render import rich

from .conftest import SPEC_REPOSITORY

FIXTURE = SPEC_REPOSITORY / "fixtures/1.2/downlevel/input"
SHOWCASE = SPEC_REPOSITORY / "courses/interactive-showcase"


def page_data(text: str) -> dict:
    found = re.search(r"window\.MCF_COURSE = (.*?);\n?</script>", text, re.DOTALL)
    return json.loads(found[1])


def set_runtime(monkeypatch: pytest.MonkeyPatch, present: bool) -> None:
    for module in ("compiler", "render12", "features"):
        monkeypatch.setattr(f"mcf_compiler.{module}.has_figure_runtime", lambda: present)


def test_everything_is_shown_and_nothing_is_counted_as_wrong(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_runtime(monkeypatch, False)
    result = compile_course(FIXTURE, tmp_path)
    page = (result.directory / "lessons/lesson.html").read_text(encoding="utf-8")
    figure = page[page.index('<div class="mcf-figure"') : page.index('data-mcf-figure="bare"')]
    order = [
        "A line",
        'src="../assets/line (1).svg"',
        'alt="A line through the origin [0, 0].',
        "mcf-figure-description",
        "<table>",
        "<td>1e+21</td>",
        "Static <strong>note</strong>",
        "Drag the slope.",
    ]
    positions = [figure.index(text) for text in order]
    assert positions == sorted(positions)
    assert (result.directory / "assets/line (1).svg").is_file()
    steps = page[page.index('data-mcf-steps="solve"') :]
    for text in ("Step 1: Divide", "Both sides.", "Which are even?", "2; 4", "Second → First"):
        assert text in steps
    questions = re.findall(r'data-static-question="(\w+)"', page)
    assert questions == ["slope", "table", "program", "derivative", "inverse"]
    assert "m = 2, shown = false" in page
    activities = page_data(page)["lessons"][0]["activities"]
    assert [[q["id"] for q in a["questions"]] for a in activities] == [
        [],
        ["unchanged", "speed"],
        [],
    ]
    assert "passing_score" not in activities[2]
    assert "leaves out questions with 2 more points" in page
    reported = [i for i in result.course.diagnostics if i.code == "MCF_FEATURE_FALLBACK"]
    assert {item.severity for item in reported} == {"info"}
    names = [item.object_id for item in reported if item.file.endswith("/lesson.mcf")]
    assert names == ["bare", "line", "solve", *questions]
    # The normalized course keeps every question and the score.
    course = json.loads((result.directory / "course.json").read_text(encoding="utf-8"))
    assert course["lessons"][0]["activities"][2]["passing_score"] == 0.7


def test_the_runtime_is_embedded_when_it_is_packaged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_runtime(monkeypatch, False)
    assert (
        "data-figure-context"
        not in compile_single_file(FIXTURE, tmp_path / "a.html").file.read_text()
    )
    original = compiler._figure_file
    texts = {"figures.js": "MCFFigures = {};", "figures.css": ".mcf-ui {}"}
    monkeypatch.setattr(compiler, "_figure_file", lambda name: texts.get(name) or original(name))
    set_runtime(monkeypatch, True)
    result = compile_course(FIXTURE, tmp_path / "out")
    page = (result.directory / "lessons/lesson.html").read_text(encoding="utf-8")
    assert '<script src="../figures.js"></script>' in page
    assert "MCFFigures = {};" in (result.directory / "figures.js").read_text()
    assert (result.directory / "figures.css").read_text() == ".mcf-ui {}"
    figure = json.loads(html.unescape(re.search(r'data-figure="([^"]*)"', page)[1]))
    context = json.loads(html.unescape(re.search(r'data-figure-context="([^"]*)"', page)[1]))
    assert figure["id"] == "line"
    assert context["assets"] == {"assets/line (1).svg": "../assets/line (1).svg"}
    assert "Drag the slope." in context["rich"]
    single = compile_single_file(FIXTURE, tmp_path / "b.html").file.read_text()
    assert "MCFFigures = {};" in single
    assert "figures.js" not in single.replace("figures.json", "")


def test_the_showcase_compiles(tmp_path: Path) -> None:
    result = compile_course(SHOWCASE, tmp_path)
    pages = "".join(p.read_text() for p in (result.directory / "lessons").glob("*.html"))
    assert "data-mcf-figure" in pages
    assert not re.search(r'<div data-mcf-(?:figure|steps|question)="[^"]*"></div>', pages)
    assert "katex-error" not in pages


def test_capabilities_do_not_claim_static_figures(monkeypatch: pytest.MonkeyPatch) -> None:
    set_runtime(monkeypatch, False)
    assert "figure" not in capabilities()["features"]
    set_runtime(monkeypatch, True)
    assert {"figure", "figure.space", "figure.model"} <= set(capabilities()["features"])


def test_a_link_to_an_active_file_downloads_it(tmp_path: Path) -> None:
    course = parse_course(FIXTURE)
    lesson = course.chapters[0].lessons[0]
    html = rich("[a](../x.svg) [b](../x.pdf) [c](https://example.org/x.svg)", lesson, course)
    assert html.count(" download") == 1
    assert 'x.svg" download>a</a>' in html
