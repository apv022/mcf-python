# Handoff

State of the branch `mcf-1.2-candidate`, version 1.2.0rc1, written against mcf-spec `e7d70a7`.

## Works

- Validation of 1.2-rc.1: expressions, figures, models, datasets, worked examples, the five new
  question types, feedback cases, canonical limits, one code per fault.
- Evaluation: `mcf_compiler.evaluation.evaluate_response`, `figure.Figure.at`, `expression`.
- Section 36: `mcf downlevel INPUT -o DIR [--package BANK] [--format json]`, or
  `downlevel_package()`. Unchanged source stays byte for byte; the result is validated before it is
  moved into place.
- Static reader: figures as title, image, description, table, text, caption; steps in full and in
  order; new question types with prompt, note, and answer to open. `MCF_FEATURE_FALLBACK` is
  reported for each. `render12.py`.
- Interactive figures: `assets/figures` holds figures.js (it defines `MCFFigures`) and figures.css
  from the figure runtime of mcf-npm. Compiled pages mount them, and the capability declaration
  lists the figure features. `python scripts/update_figures.py DIR` replaces them; without the two
  files everything above still works.

## Decisions

- An activity that contains a question this reader cannot check has no pass or fail in the
  browser, and a completion condition on such a question stays unmet (status `pending`).
- Every candidate case of `e7d70a7` passes (`tests/test_conformance_1_2.py`), and mcf-go and mcf-npm agree on
  damaged packages except for what `docs/COMPARISON.md` of mcf-go lists.
- Links to packaged SVG and HTML files download them: opened as pages they could run scripts.
- `downlevel` treats a bank that was not given as `--package` as one that gives a score.
- Rich text, plain text, and numbers are inserted as Section 36.1 says, literally.
- YAML that 1.1 would decode differently (`0x1F`, `True`) is written anew with quotes.

## Open

- Worked examples and the new question types stay static in the browser, also with the runtime.
- The player leaves points of questions that it cannot check out of an assessment's result; the page
  says so and gives the points. The player comes from mcf-npm 1.1.0.
- The vendored player moves questions behind the other content of their activity, as in 1.1.
- No writer for general packages, and no static drawing of figures without a fallback image.
- Questions about the specification text are kept with the specification work, not here.
