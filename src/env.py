"""Read environment settings, treating a blank value the same as an unset one.

Hosting dashboards often pass every field of their settings form, including the ones
left empty, as variables set to "". Read with os.environ.get(name, default), such a
variable yields "" instead of the default: int("") then crashes at import, and a blank
path silently points at the working directory.
"""
import os


def env(name: str, default: str = "") -> str:
    value = os.environ.get(name)
    if value is None or not value.strip():
        return default
    return value.strip()


def env_int(name: str, default: int) -> int:
    try:
        return int(env(name, str(default)))
    except ValueError:
        return default


def env_float(name: str, default: float) -> float:
    try:
        return float(env(name, str(default)))
    except ValueError:
        return default
