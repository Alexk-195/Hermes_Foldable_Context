# @file_purpose Central defaults, safe YAML loading, validation, environment precedence, and mtime-based reload for lynx_blocks settings
# @keywords SettingsLoader load_settings DEFAULTS LYNX_BLOCKS_CONFIG configuration YAML cache invalid values precedence ops sum protect_users
"""Machine-wide settings for lynx_blocks.

The YAML file is deliberately limited to mappings and scalar values. Hermes supplies PyYAML at runtime; the small
stdlib fallback keeps the pure plugin tests and standalone use independent of Hermes imports and dependencies.
"""
import copy
import importlib
import json
import logging
import os
import re
from pathlib import Path
from typing import Any

try:
    yaml = importlib.import_module("yaml")
except ImportError:  # pure plugin tests do not install Hermes' YAML dependency
    yaml = None

log = logging.getLogger("lynx_blocks.settings")

DEFAULT_DB = "~/.local/share/lynx_blocks/lynx_blocks.db"
DEFAULT_CONFIG = "~/.local/share/lynx_blocks/config.yaml"
DEFAULTS: dict[str, Any] = {
    "db": DEFAULT_DB,
    "cleanup_fraction": 0.65,
    "emergency_fraction": 0.90,
    "emergency_target": 0.50,
    "notice_step": 0.10,
    "emergency_in_loop": True,
    "protect_users": 2,
    "protect_pairs": 3,
    "chars_per_token": 4,
    "id_style": "tools_only",
    "sum": {"model": "", "provider": "", "timeout": 120.0, "max_tokens": 8000, "stub": False},
    "emergency": {"summaries": True, "time_budget": 90.0, "loop_budget": 30.0, "chunk_tokens": 30000, "parallel": 3,
                  "keep_task": True},
    "abstract": {"enabled": True, "min_chars": 5000, "model": "", "provider": "", "timeout": 60.0, "max_tokens": 4000,
                 "parallel": 2, "max_chars": 1500},
    "ops": {"max_ops": 50, "max_ids": 200, "target_text": 500, "max_text": 1500},
}
_ENVIRONMENT = {
    "db": "LYNX_BLOCKS_DB",
    "cleanup_fraction": "LYNX_BLOCKS_CLEANUP_FRACTION",
    "emergency_fraction": "LYNX_BLOCKS_EMERGENCY_FRACTION",
    "emergency_target": "LYNX_BLOCKS_EMERGENCY_TARGET",
    "notice_step": "LYNX_BLOCKS_NOTICE_STEP",
    "emergency_in_loop": "LYNX_BLOCKS_EMERGENCY_IN_LOOP",
    "protect_users": "LYNX_BLOCKS_PROTECT_USERS",
    "protect_pairs": "LYNX_BLOCKS_PROTECT_PAIRS",
    "chars_per_token": "LYNX_BLOCKS_CHARS_PER_TOKEN",
    "id_style": "LYNX_BLOCKS_ID_STYLE",
    "sum.model": "LYNX_BLOCKS_SUM_MODEL",
    "sum.provider": "LYNX_BLOCKS_SUM_PROVIDER",
    "sum.timeout": "LYNX_BLOCKS_SUM_TIMEOUT",
    "sum.max_tokens": "LYNX_BLOCKS_SUM_MAX_TOKENS",
    "sum.stub": "LYNX_BLOCKS_SUM_STUB",
    "emergency.summaries": "LYNX_BLOCKS_EMERGENCY_SUMMARIES",
    "emergency.time_budget": "LYNX_BLOCKS_EMERGENCY_TIME_BUDGET",
    "emergency.loop_budget": "LYNX_BLOCKS_EMERGENCY_LOOP_BUDGET",
    "emergency.chunk_tokens": "LYNX_BLOCKS_EMERGENCY_CHUNK_TOKENS",
    "emergency.parallel": "LYNX_BLOCKS_EMERGENCY_PARALLEL",
    "emergency.keep_task": "LYNX_BLOCKS_EMERGENCY_KEEP_TASK",
    "abstract.enabled": "LYNX_BLOCKS_ABSTRACT_ENABLED",
    "abstract.min_chars": "LYNX_BLOCKS_ABSTRACT_MIN_CHARS",
    "abstract.model": "LYNX_BLOCKS_ABSTRACT_MODEL",
    "abstract.provider": "LYNX_BLOCKS_ABSTRACT_PROVIDER",
    "abstract.timeout": "LYNX_BLOCKS_ABSTRACT_TIMEOUT",
    "abstract.max_tokens": "LYNX_BLOCKS_ABSTRACT_MAX_TOKENS",
    "abstract.parallel": "LYNX_BLOCKS_ABSTRACT_PARALLEL",
    "abstract.max_chars": "LYNX_BLOCKS_ABSTRACT_MAX_CHARS",
}
_CHOICES = {"id_style": ("prefix", "suffix", "tools_only")}  # keep in step with message_blocks.ID_STYLES
_FRACTIONS = {"cleanup_fraction", "emergency_fraction", "emergency_target", "notice_step"}
_NONNEGATIVE = {"protect_users", "protect_pairs", "emergency.time_budget", "emergency.loop_budget"}
_POSITIVE = {"chars_per_token", "sum.timeout", "sum.max_tokens", "emergency.chunk_tokens", "emergency.parallel", "abstract.min_chars", "abstract.timeout",
             "abstract.max_tokens", "abstract.parallel", "abstract.max_chars", "ops.max_ops", "ops.max_ids",
             "ops.target_text", "ops.max_text"}


def _strip_comment(line):
    """Remove a YAML comment marker outside a quoted scalar."""
    quote = None
    escaped = False
    for index, char in enumerate(line):
        if escaped:
            escaped = False
        elif quote == '"' and char == "\\":
            escaped = True
        elif quote and char == quote:
            quote = None
        elif not quote and char in "'\"":
            quote = char
        elif not quote and char == "#" and (index == 0 or line[index - 1].isspace()):
            return line[:index]
    if quote:
        raise ValueError("unterminated quoted scalar")
    return line


def _scalar(text):
    """Parse the scalar types used by the settings file; unsupported YAML structures fail closed."""
    if text.startswith('"'):
        value = json.loads(text)
        if not isinstance(value, str):
            raise ValueError("quoted setting must be a string")
        return value
    if text.startswith("'"):
        if len(text) < 2 or not text.endswith("'"):
            raise ValueError("unterminated quoted scalar")
        return text[1:-1].replace("''", "'")
    lowered = text.lower()
    if lowered in ("true", "false"):
        return lowered == "true"
    if lowered in ("null", "~"):
        return None
    if re.fullmatch(r"[-+]?[0-9]+", text):
        return int(text)
    if re.fullmatch(r"[-+]?(?:[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?", text):
        return float(text)
    if text.startswith(("[", "{", "&", "*", "!", "|", ">")):
        raise ValueError("only scalar settings and nested mappings are supported")
    return text


def _parse_simple_yaml(text):
    """Read the settings mapping without a third-party YAML parser."""
    root = {}
    stack = [(-2, root)]
    for line_no, raw in enumerate(text.splitlines(), 1):
        if "\t" in raw:
            raise ValueError("line %d: tabs are not supported" % line_no)
        body = _strip_comment(raw).rstrip()
        if not body.strip():
            continue
        indent = len(body) - len(body.lstrip(" "))
        if indent % 2:
            raise ValueError("line %d: indentation must use two-space steps" % line_no)
        body = body.strip()
        if body in ("---", "..."):
            raise ValueError("line %d: YAML document markers are not supported" % line_no)
        key, separator, value = body.partition(":")
        key = key.strip()
        if not separator or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", key):
            raise ValueError("line %d: expected a mapping key and value" % line_no)
        while stack[-1][0] >= indent:
            stack.pop()
        parent_indent, parent = stack[-1]
        if indent != parent_indent + 2:
            raise ValueError("line %d: unexpected indentation" % line_no)
        if key in parent:
            raise ValueError("line %d: duplicate key %s" % (line_no, key))
        if not value.strip():
            child = {}
            parent[key] = child
            stack.append((indent, child))
        else:
            parent[key] = _scalar(value.strip())
    return root


def _path_for(key):
    """Find a dotted setting in the defaults or the loaded mapping."""
    parts = key.split(".")
    return parts


def _get(mapping, key):
    for part in _path_for(key):
        mapping = mapping[part]
    return mapping


def _set(mapping, key, value):
    parts = _path_for(key)
    for part in parts[:-1]:
        mapping = mapping[part]
    mapping[parts[-1]] = value


def _valid_value(value, fallback, key, source):
    """Validate one typed value and its domain, retaining the lower-precedence value on failure."""
    default = _get(DEFAULTS, key)
    if isinstance(default, bool):
        valid = isinstance(value, bool)
    elif isinstance(default, int):
        valid = isinstance(value, int) and not isinstance(value, bool)
    elif isinstance(default, float):
        valid = isinstance(value, (int, float)) and not isinstance(value, bool)
    else:
        valid = isinstance(value, str)
    if valid and key in _FRACTIONS:
        valid = 0 <= value <= 1
    if valid and key in _NONNEGATIVE:
        valid = value >= 0
    if valid and key in _POSITIVE:
        valid = value > 0
    if valid and key in _CHOICES:
        valid = value in _CHOICES[key]
    if key == "db":
        valid = valid and bool(value.strip())
    if not valid:
        log.warning("Ignoring invalid %s value for %s; keeping %r", source, key, fallback)
        return fallback
    return float(value) if isinstance(default, float) else value


def _file_settings(data):
    """Validate a parsed file mapping; invalid and unknown keys do not affect other settings."""
    values = copy.deepcopy(DEFAULTS)
    if data is None:
        return values
    if not isinstance(data, dict):
        log.warning("Ignoring lynx_blocks config: the YAML root must be a mapping")
        return values
    known = set(DEFAULTS)
    for key in data.keys() - known:
        log.warning("Ignoring unknown lynx_blocks config key %s", key)
    for key, default in DEFAULTS.items():
        if key not in data:
            continue
        incoming = data[key]
        if isinstance(default, dict):
            if not isinstance(incoming, dict):
                log.warning("Ignoring invalid config section %s; keeping defaults", key)
                continue
            for child, child_default in default.items():
                dotted = key + "." + child
                if child not in incoming:
                    continue
                _set(values, dotted, _valid_value(incoming[child], child_default, dotted, "file"))
            for child in incoming.keys() - set(default):
                log.warning("Ignoring unknown lynx_blocks config key %s.%s", key, child)
        else:
            _set(values, key, _valid_value(incoming, default, key, "file"))
    return values


def _environment_value(raw, fallback, key):
    """Parse and validate an environment override, retaining the file value if it is invalid."""
    default = _get(DEFAULTS, key)
    try:
        if isinstance(default, bool):
            lowered = raw.strip().lower()
            if lowered not in ("1", "0", "true", "false", "yes", "no", "on", "off"):
                raise ValueError
            value = lowered in ("1", "true", "yes", "on")
        elif isinstance(default, int):
            value = int(raw)
        elif isinstance(default, float):
            value = float(raw)
        else:
            value = raw
    except ValueError:
        log.warning("Ignoring invalid environment value for %s; keeping %r", _ENVIRONMENT[key], fallback)
        return fallback
    return _valid_value(value, fallback, key, "environment")


class SettingsLoader:
    """Cache parsed file settings and re-read them when the config path or file mtime/size changes."""

    def __init__(self):
        self._path = None
        self._signature = object()
        self._file_values = copy.deepcopy(DEFAULTS)

    def _read(self, path):
        """Parse one existing config file; a broken file falls back to all defaults."""
        try:
            text = path.read_text(encoding="utf-8")
            data = yaml.safe_load(text) if yaml is not None else _parse_simple_yaml(text)
        except Exception as exc:
            log.warning("Could not read lynx_blocks config %s: %s; using defaults", path, exc)
            return copy.deepcopy(DEFAULTS)
        return _file_settings(data)

    def load(self):
        """Return current settings with environment variables overlaid on the cached file values."""
        raw_path = os.environ.get("LYNX_BLOCKS_CONFIG") or DEFAULT_CONFIG
        path = Path(raw_path).expanduser()
        try:
            stat = path.stat()
            signature = (stat.st_mtime_ns, stat.st_size)
        except FileNotFoundError:
            signature = None
        except OSError as exc:
            log.warning("Could not stat lynx_blocks config %s: %s; using defaults", path, exc)
            signature = ("error", str(exc))
        if path != self._path or signature != self._signature:
            self._path, self._signature = path, signature
            self._file_values = self._read(path) if signature is not None else copy.deepcopy(DEFAULTS)
        values = copy.deepcopy(self._file_values)
        for key, env_name in _ENVIRONMENT.items():
            raw = os.environ.get(env_name)
            if raw is None:
                continue
            fallback = _get(values, key)
            _set(values, key, _environment_value(raw, fallback, key))
        values["db"] = str(Path(values["db"]).expanduser())
        return values


_DEFAULT_LOADER = SettingsLoader()


def load_settings(loader=None):
    """Load settings through a reusable loader, or the process-wide default loader."""
    return (loader or _DEFAULT_LOADER).load()
