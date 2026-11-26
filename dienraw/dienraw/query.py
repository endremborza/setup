"""Queries: a named read that returns structured data and the sentence it makes.

A caller takes whichever it needs: a program or an agent the data (as JSON), a voice or a
notification the sentence. The sentence is a fixed template over the data's fields, so what
is read aloud is known in advance and costs no model call.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from dienraw.out import table


@dataclass(frozen=True)
class Answer:
    data: dict[str, Any]
    sentence: str


@dataclass(frozen=True)
class Query:
    about: str  # what it answers, in a few words: help text, and what a matcher picks it by
    read: Callable[[], dict[str, Any]]
    say: str  # a `str.format` template over the fields `read` returns

    def answer(self) -> Answer:
        data = self.read()
        return Answer(data, self.say.format_map(data))


def show(queries: Mapping[str, Query], name: str = "", as_json: bool = False) -> None:
    """The named query's sentence, or its data as JSON; with no name, every query and what
    it answers."""
    if not name:
        print(table([(n, q.about) for n, q in sorted(queries.items())]))
        return
    if name not in queries:
        raise SystemExit(
            f"unknown query '{name}' (known: {', '.join(sorted(queries))})"
        )
    answer = queries[name].answer()
    print(json.dumps(answer.data, ensure_ascii=False) if as_json else answer.sentence)
