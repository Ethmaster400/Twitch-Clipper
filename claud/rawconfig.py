"""Edit the whole of config.yaml as text from the dashboard.

Every save is checked before it replaces config.yaml: the text must be valid YAML that
`config.load` accepts, settings the dashboard knows about must pass the same checks as
the form, and no secret (API key, password, token) may be written into config.yaml;
those belong in .env, which the dashboard never reads or shows. The previous file is
kept as config.yaml.bak.
"""
from __future__ import annotations

import os
import re
import shutil
import tempfile
from pathlib import Path

import yaml

from . import config

MAX_TEXT = 60 * 1024
MASK = "********"

# Key names that hold a secret value. File paths (token_file, client_secrets: x.json) are fine.
SECRET_KEY = re.compile(r"(api[_-]?key|password|passwd|secret|access[_-]?token|refresh[_-]?token|bearer)$", re.I)
PATH_VALUE = re.compile(r"^[\w ./\\:-]+\.(json|ya?ml|txt|pickle|pkl)$", re.I)

# Value shapes of well-known keys, matched anywhere in the text.
SECRET_VALUE = re.compile(
    r"(sk-ant-[A-Za-z0-9_-]{10,}|sk-[A-Za-z0-9]{20,}|apify_api_[A-Za-z0-9]{10,}"
    r"|ghp_[A-Za-z0-9]{20,}|eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,})"
)


def _secret_paths(node, prefix: str = "") -> list[str]:
    """Dotted paths of values in a loaded config that look like secrets."""
    found = []
    if isinstance(node, dict):
        for key, value in node.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if isinstance(value, (dict, list)):
                found += _secret_paths(value, path)
            elif (SECRET_KEY.search(str(key)) and isinstance(value, str) and value.strip()
                  and value.strip() != MASK and not PATH_VALUE.match(value.strip())):
                found.append(path)
    elif isinstance(node, list):
        for i, value in enumerate(node):
            found += _secret_paths(value, f"{prefix}[{i}]")
    return found


def read(path: Path) -> str:
    """config.yaml as text, with any secret that was put in it by hand masked out."""
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    text = SECRET_VALUE.sub(MASK, text)
    lines = []
    for line in text.splitlines(keepends=True):
        m = re.match(r"^(\s*-?\s*)([\w-]+)(\s*:\s*)(.*?)(\s+#.*)?(\r?\n)?$", line)
        if m and SECRET_KEY.search(m.group(2)):
            value = m.group(4).strip().strip("'\"")
            if value and not PATH_VALUE.match(value):
                line = f"{m.group(1)}{m.group(2)}{m.group(3)}{MASK}{m.group(5) or ''}{m.group(6) or ''}"
        lines.append(line)
    return "".join(lines)


def check(text: str) -> dict:
    """Raise ValueError with a plain message if `text` can't be saved as config.yaml."""
    if len(text) > MAX_TEXT:
        raise ValueError("config.yaml is too long to save from the dashboard")
    if MASK in text:
        raise ValueError("Remove the hidden (********) value; keys and passwords go in .env, not config.yaml")
    if SECRET_VALUE.search(text):
        raise ValueError("This looks like an API key. Keys go in .env, not config.yaml")
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" (line {mark.line + 1})" if mark else ""
        raise ValueError(f"Not valid YAML{where}: {getattr(e, 'problem', None) or e}") from None
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("config.yaml must be a list of settings (key: value), not a single value")
    secrets_found = _secret_paths(raw)
    if secrets_found:
        raise ValueError(f"{', '.join(secrets_found)} looks like a key or password. Put it in .env instead")
    if not isinstance(raw.get("streamers") or [], list):
        raise ValueError("streamers must be a list")
    for entry in raw.get("streamers") or []:
        if not isinstance(entry, dict) or not entry.get("login"):
            raise ValueError("Each streamer needs a login")
    _check_known_settings(raw)
    return raw


def _check_known_settings(raw: dict) -> None:
    """Settings the form knows about get the form's checks, so both ways agree."""
    try:
        from . import settings  # needs ruamel.yaml, a dependency of the dashboard
    except ImportError:
        return
    for dotted in settings.FIELDS:
        value = settings.get(raw, dotted, None)
        if value not in (None, ""):  # empty = not set yet, same as the form
            settings.coerce(dotted, list(value) if isinstance(value, (list, tuple)) else value)


def save(path: Path, text: str) -> None:
    """Check `text`, keep a backup, then replace config.yaml in one step."""
    check(text)
    if not text.endswith("\n"):
        text += "\n"
    fd, tmp = tempfile.mkstemp(suffix=".yaml", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        config.load(tmp)  # the same load a run does
        if path.exists():
            shutil.copyfile(path, path.with_name(path.name + ".bak"))
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def restore_backup(path: Path) -> None:
    """Put config.yaml.bak back (after checking it), keeping the current file as the new .bak."""
    bak = path.with_name(path.name + ".bak")
    if not bak.exists():
        raise ValueError("There's no earlier version to go back to")
    save(path, bak.read_text(encoding="utf-8"))  # save() moves the current file to .bak
