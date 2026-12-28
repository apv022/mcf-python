# MCF conformance fixtures

The canonical suite is declared in `conformance/suite.yaml`.

Valid cases include:

- canonical MCF 1.0 compatibility packages;
- the minimal and feature-showcase courses;
- the Calculus I reference course; and
- standalone module, lesson, question-bank, and asset-collection packages.

Invalid cases cover version, schema, paths, grammar, identifiers, references,
rubrics, extensions, ZIP safety, and resource limits. The data-driven diagnostic
fixture catalog contains an executable trigger for every standard error and
warning code. Question fixtures cover valid and invalid boundaries for all nine
types; activity fixtures enforce the evaluation matrix. The suite also exercises
extension-preserving deterministic writer round trips.
Rich-content cases also assert exact decoded TeX strings from multiple YAML
scalar representations.

The candidate `1.2-rc.1` has its own suite, `conformance/1.2/suite.yaml`, with
packages in `fixtures/1.2` and `courses/interactive-showcase`; see
`conformance/1.2/README.md`.

Run the repository reference runner with:

```bash
python3 scripts/check_conformance.py
```

Schemas catch local data shape. Fixtures also exercise semantic behavior that
cannot be expressed completely in JSON Schema.
