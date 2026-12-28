"""What is different about our machines, per machine in its machine.toml:

    [servo]
    fixed_closed_single_layer = true   # one layer, its flap fixed closed

    [stepper_driver_uart]
    chute = false                      # the chute has its own step/dir driver
"""

from __future__ import annotations

from typing import Any, Mapping


def _config(config: Mapping[str, Any] | None) -> Mapping[str, Any]:
    if config is not None:
        return config
    import machine_toml

    return machine_toml.read()


def _switch(config: Mapping[str, Any] | None, table: str, key: str, default: bool) -> bool:
    section = _config(config).get(table)
    value = section.get(key, default) if isinstance(section, Mapping) else default
    if not isinstance(value, bool):
        raise ValueError(f"machine.toml: {table}.{key} must be true or false, not {value!r}.")
    return value


def fixed_flap(config: Mapping[str, Any] | None = None) -> bool:
    return _switch(config, "servo", "fixed_closed_single_layer", False)


def chute_has_own_driver(config: Mapping[str, Any] | None = None) -> bool:
    config = _config(config)
    return not all(_switch(config, "stepper_driver_uart", key, True) for key in ("chute", "chute_stepper"))
