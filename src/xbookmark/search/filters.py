from __future__ import annotations

import shlex
from datetime import date

from xbookmark.models import SearchQuery


def _date(value: str) -> date | None:
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def parse_query(raw: str) -> SearchQuery:
    free: list[str] = []
    values: dict[str, object] = {}
    try:
        tokens = shlex.split(raw)
    except ValueError:
        tokens = raw.split()
    for token in tokens:
        if token.startswith("from:") and len(token) > 5:
            values["from_username"] = token[5:].lstrip("@")
        elif token.startswith("domain:") and len(token) > 7:
            values["domain"] = token[7:].lower()
        elif token.startswith("folder:") and len(token) > 7:
            values["folder"] = token[7:]
        elif token == "has:media":
            values["has_media"] = True
        elif token == "has:link":
            values["has_link"] = True
        elif token.startswith("kind:") and len(token) > 5:
            values["kind"] = token[5:]
        elif token.startswith("after:") and (parsed := _date(token[6:])):
            values["after"] = parsed
        elif token.startswith("before:") and (parsed := _date(token[7:])):
            values["before"] = parsed
        else:
            free.append(token)
    values["text"] = " ".join(free).strip()
    return SearchQuery.model_validate(values)
