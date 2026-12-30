# Changelog

## 1.2.0rc1

- Read and validate MCF 1.2-rc.1: figures, models, datasets, worked examples, the question types
  `expression`, `matrix`, `manipulative`, `observation`, and `code`, and feedback cases.
- Evaluate expressions, figures, models, and responses from Python.
- Add `mcf downlevel` and `downlevel_package()`, which write MCF 1.1 and report every loss.
- Show the new blocks in their static form in compiled courses; make figures
  interactive with the packaged figure runtime (`scripts/update_figures.py`).
- Follow the corrected candidate (mcf-spec `e7d70a7`): numbers are compared exactly in decimal, limits
  on ticks and feedback cases, and the edges of 1.1 output.
- Fix `downlevel` for an MCF fence without a blank line before or after it: the opening fence or the
  end marker was lost and the conversion refused. Follow mcf-spec `ce1e649`.
- Follow the YAML profile, lesson grammar, and activity, question, and asset rules of the
  specification in 1.0 and 1.1 packages more closely.

## 1.1.0

- Add exact MCF 1.0/1.1 version dispatch.
- Add all MCF 1.1 package kinds, question kinds, activities, structured
  diagnostics, extensions, relationships, question banks, and closed package
  sets.
- Add restricted MCF YAML parsing and bounded secure `.mcf.zip` extraction.
- Add `inspect` and `capabilities` commands plus JSON diagnostics and stable
  exit codes.
- Compile MCF 1.1 courses in directory and standalone modes, including declared
  `asset:` references.
- Synchronize the browser reader with the current `mcf-npm` implementation.
- Add canonical principal-suite and data-driven conformance tests.
