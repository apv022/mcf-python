# Conformance cases of MCF 1.2-rc.1

`suite.yaml` lists the files. All are plain YAML or JSON; no tool of this repository is needed to use them.
YAML files follow the scalar rules of Section 4 (load them with a YAML 1.2 library).

| File | Tests | One case is |
|---|---|---|
| `expression-cases.json` | Section 27 | an expression and its value, `"undefined"`, or `invalid`; groups `authored`, `context` (with definitions and datasets), `limits`, `learner` |
| `model-cases.json` | Section 30 | a figure, the status and length of its run, and samples `[t, state...]` |
| `mark-cases.yaml` | Sections 28.4, 29.1 | a mark, and the numeric fields of each copy |
| `figure-cases.yaml`, `limit-cases.json` | Sections 28 to 30, 35 | a figure and the exact set of codes |
| `question-cases.yaml`, `steps-cases.yaml` | Sections 14, 31 | a question or steps block and the exact set of codes |
| `evaluation-cases.yaml` | Section 32 | a question, responses, and results, for all fourteen types |
| `text-cases.yaml` | Sections 4, 14.5, 14.7, 28.5, 28.8 | label text, word counts, normalization, CSV files, YAML scalars |
| `lesson-cases.yaml` | Sections 10, 33, Appendix A | a lesson, its codes, blocks, features, and fallbacks |
| `capability-cases.yaml` | Section 20 | a capability document |
| `suite.yaml` | packages, archives, Section 36 | a package and its codes; an input and its 1.1 output |

`error-codes.yaml` is the catalog, `limits.yaml` the canonical limits. Tolerances are stated in each file. The limits on fence bytes, blocks per lesson, and
dataset rows are too large for a file; `scripts/check_spec_1_2.py` builds these lessons, and an implementation can do the same: the largest allowed
size is valid, one more gives `MCF_FIGURE_LIMIT_EXCEEDED`.

Not covered by any case: the limit on CSV bytes, the bound on the work of one drawing (Section 35), how deep beyond 32 levels
a reader accepts YAML (Section 4, its own policy), and everything that Sections 33 and 34 ask of an interactive reader beyond the IDs of
fallbacks. A person has to check these; there is no written procedure yet. Passing the suite is therefore no proof of the class `interactive-reader`.

The suite has 808 cases. mcf-go, mcf-npm, and mcf-python pass every case that applies to them on their candidate branches (`docs/ecosystem.md`).

The reference implementation is `scripts/mcf_expression.py` and `scripts/mcf12.py`; `scripts/suite12.py` runs the cases. When a case and the
specification disagree, report it: the text decides until one of them is corrected.
