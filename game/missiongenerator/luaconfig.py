"""Serialize generated script settings with the pydcs Lua writer."""

from collections.abc import Iterable
from typing import Any

from dcs.lua import dumps


def dump_config(config: Any) -> str:
    # pydcs escapes string values but inserts dictionary keys verbatim. Use
    # its scalar writer for both so quoted group names survive Lua lookups.
    items: Iterable[tuple[Any, Any]]
    if isinstance(config, (tuple, list)):
        items = enumerate(config, 1)
    elif isinstance(config, dict):
        keys = list(config)
        if not all(isinstance(key, int) for key in keys):
            keys.sort(key=str)
        items = ((key, config[key]) for key in keys)
    else:
        return str(dumps(config))
    fields = (f"[{dumps(key)}]={dump_config(value)}" for key, value in items)
    return "{" + ",".join(fields) + "}"
