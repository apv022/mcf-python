"""Escaping of text for HTML."""

from __future__ import annotations

import html


def escape(value: object) -> str:
    return html.escape(str(value if value is not None else ""), quote=True).replace(
        "&#x27;", "&#39;"
    )
