# For the next person or agent

Python validator, evaluator, and compiler for MCF 1.0, 1.1, and the 1.2-rc.1 candidate. Read
`docs/HANDOFF.md` for the state and `docs/architecture.md` for the modules.

## Rules

- The specification decides, not another compiler. Where its text is unclear, write the question
  down (`docs/HANDOFF.md`) and note the reading you took.
- `mcf-go` and `mcf-npm` are independent implementations. Do not copy their logic; comparing is
  only worth something while they are independent.
- A test that contradicts the text is marked as an expected failure with the reason, never dropped.
- 1.0 and 1.1 packages keep their behaviour. 1.2 code is in separate modules (`lesson12.py`,
  `figure*.py`, `render12.py`, `downlevel.py`).
- `src/mcf_compiler/schemas` and `tests/spec` are copies (`scripts/vendor_spec.py`);
  `assets/reader` comes from mcf-npm; `assets/figures/figures.js` and `.css` come from
  `scripts/update_figures.py`. Edit none of them here. `static.css` and `boot.js` are ours.
- No authored code runs, ever: expressions are parsed, never passed to `eval`.
- Commits carry no tool or assistant credit.

## Commands

```bash
python -m venv .venv && .venv/bin/python -m pip install -e ".[dev]"
.venv/bin/python -m pytest -q          # includes the vendored 1.0-1.2 corpus
.venv/bin/ruff check src tests scripts && .venv/bin/ruff format --check src tests scripts
.venv/bin/mypy
```
