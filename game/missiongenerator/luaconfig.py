"""Serialize generated script settings with the pydcs Lua writer."""

from typing import Any

from dcs.lua import dumps


def _table_values(value: Any) -> Any:
    # pydcs otherwise writes the Python tuple representation into the script.
    if isinstance(value, (tuple, list)):
        return [_table_values(item) for item in value]
    if isinstance(value, dict):
        return {key: _table_values(item) for key, item in value.items()}
    return value


def dump_config(config: Any) -> str:
    return str(dumps(_table_values(config)))
