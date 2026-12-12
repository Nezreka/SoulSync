"""A Plex server stand-in that answers raw queries with real Plex XML, for
the live scan-state probe (#2507)."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Dict, Iterable, Optional, Tuple


def sections_xml(sections: Iterable[Tuple[str, str, str, Optional[str]]]) -> str:
    """(key, type, title, refreshing) rows; refreshing None leaves it out."""
    rows = []
    for key, kind, title, refreshing in sections:
        flag = "" if refreshing is None else f' refreshing="{refreshing}"'
        rows.append(f'<Directory key="{key}" type="{kind}" title="{title}"{flag}/>')
    return f'<MediaContainer size="{len(rows)}">{"".join(rows)}</MediaContainer>'


def activities_xml(acts: Iterable[Tuple[str, str, Optional[str]]] = ()) -> str:
    """(type, title, librarySectionID or None) rows."""
    rows = []
    for kind, title, section_id in acts:
        ctx = f'<Context librarySectionID="{section_id}"/>' if section_id is not None else ""
        rows.append(f'<Activity type="{kind}" title="{title}" uuid="u">{ctx}</Activity>')
    return f'<MediaContainer size="{len(rows)}">{"".join(rows)}</MediaContainer>'


class XmlServer:
    """answers query(path) from a dict of path -> xml string, or raises what
    the dict holds when the value is an exception"""

    def __init__(self, responses: Dict[str, object]):
        self.responses = dict(responses)
        self.queries = []

    def query(self, path):
        self.queries.append(path)
        value = self.responses.get(path)
        if isinstance(value, BaseException):
            raise value
        if value is None:
            raise AssertionError(f"unexpected query {path}")
        return ET.fromstring(value)
