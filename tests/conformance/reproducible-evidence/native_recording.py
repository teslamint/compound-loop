"""Recorded real native traffic, reduced to shape, and the check that holds fakes to it.

A recording keeps no values. For each message kind it keeps every key path the
real client produced and the JSON types seen at that path. Lists appear as `[]`;
a list item that is an object with a string `type` appears as `[<type>]`.

`compare` holds a fake to a recording in both directions:
- the fake may emit only kinds, paths, and types the real client produced;
- the fake must emit every kind named in `required`.

The recordings under `recordings/` come from accepted live chains. Refresh one
with `live_chain.py record` after a live run; never write one by hand.
"""

from __future__ import annotations

import json
from pathlib import Path

SCHEMA = "native-recording/v1"
RECORDINGS = Path(__file__).resolve().parent / "recordings"


def type_name(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "object"
    raise TypeError("not a JSON value: " + type(value).__name__)


def key_paths(value, prefix="", out=None):
    """Map every key path in one JSON value to the set of types seen there."""
    out = {} if out is None else out
    out.setdefault(prefix, set()).add(type_name(value))
    if isinstance(value, dict):
        for key, item in value.items():
            key_paths(item, prefix + "." + key if prefix else key, out)
    elif isinstance(value, list):
        for item in value:
            tag = item.get("type") if isinstance(item, dict) else None
            key_paths(item, prefix + ("[" + tag + "]" if isinstance(tag, str) else "[]"), out)
    return out


def shape(messages, kind_of):
    """Reduce (message) values to {kind: {path: set(types)}}, keeping first-seen kind order."""
    kinds = {}
    for message in messages:
        kind = kind_of(message)
        if kind is None:
            continue
        key_paths(message, "", kinds.setdefault(kind, {}))
    return kinds


def to_json(kinds):
    return {kind: {path: sorted(types) for path, types in sorted(paths.items())} for kind, paths in kinds.items()}


def from_json(kinds):
    return {kind: {path: set(types) for path, types in paths.items()} for kind, paths in kinds.items()}


def check_private(value, where="recording"):
    """Refuse a recording whose keys or strings carry an absolute path or a home directory."""
    def private(text):
        return text.startswith("/") or "/Users/" in text or "/home/" in text

    if isinstance(value, dict):
        for key, item in value.items():
            if private(key) or any(private(part) for part in key.split(".")):
                raise ValueError(where + ": key carries a path: " + key)
            check_private(item, where)
    elif isinstance(value, list):
        for item in value:
            check_private(item, where)
    elif isinstance(value, str) and private(value):
        raise ValueError(where + ": value carries a path")


def load(harness):
    data = json.loads((RECORDINGS / (harness + ".json")).read_text())
    if data.get("schema") != SCHEMA or data.get("harness") != harness:
        raise ValueError("recording for " + harness + " has the wrong schema or harness")
    return data


def compare(recorded, fake, required=()):
    """Return the ways `fake` departs from `recorded`; an empty list means it conforms."""
    problems = []
    for kind in required:
        if kind not in fake:
            problems.append("missing kind " + kind)
    for kind, paths in fake.items():
        live = recorded.get(kind)
        if live is None:
            problems.append("kind never seen live: " + kind)
            continue
        for path, types in sorted(paths.items()):
            if path not in live:
                problems.append(kind + ": path never seen live: " + (path or "<root>"))
            elif not types <= live[path]:
                problems.append(kind + ": " + (path or "<root>") + " is " + "|".join(sorted(types))
                                + ", live " + "|".join(sorted(live[path])))
    return problems


def flags(argv):
    """The option names in an argv, in order, without their values."""
    return [token for token in argv if token.startswith("-")]
