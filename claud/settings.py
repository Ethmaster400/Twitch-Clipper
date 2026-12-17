"""Read and change config.yaml for the dashboard, keeping its comments and layout.

Only the settings listed in FIELDS can be changed, each checked against its type and
allowed values; every save is validated by loading the result with config.load before
it replaces config.yaml (the previous file is kept as config.yaml.bak).
"""
from __future__ import annotations

import io
import os
import re
import shutil
import tempfile
from pathlib import Path

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.scalarstring import PlainScalarString

from . import config

LAYOUTS = ["auto", "split", "blur", "crop", "face"]

# dotted key -> (group, label, kind, options, default, help)
FIELDS: dict[str, tuple] = {
    "selection.min_views": ("Clip filters", "Minimum views", "int", (0, 10_000_000), 300,
                            "Skip clips with fewer views than this."),
    "selection.lookback_hours": ("Clip filters", "Look back (hours)", "int", (1, 720), 168,
                                 "How far back to look for clips. 168 = 7 days."),
    "selection.max_duration_s": ("Clip filters", "Longest clip (seconds)", "int", (5, 180), 60,
                                 "Skip clips longer than this."),
    "selection.max_posts_per_run": ("Clip filters", "Posts per run", "int", (1, 50), 1,
                                    "How many clips each run posts, across all streamers."),
    "selection.same_moment_window_s": ("Clip filters", "Same-moment window (seconds)", "int", (0, 600), 90,
                                       "Clips this close together in a stream count as one moment. 0 = off."),
    "content_filter.enabled": ("Clip filters", "Skip risky titles", "bool", None, True,
                               "Skips clips whose titles mention NSFW content, doxxing, swatting or self-harm."),
    "platforms.uploadpost.enabled": ("Posting", "Post with Upload-Post", "bool", None, False,
                                     "Publish to TikTok / YouTube / Instagram through upload-post.com."),
    "platforms.uploadpost.profile": ("Posting", "Upload-Post profile", "str", None, "default",
                                     "The profile name from Manage Users (`claud profiles` lists them)."),
    "platforms.uploadpost.platforms": ("Posting", "Post to", "subset", ["tiktok", "youtube", "instagram"],
                                       ["tiktok", "youtube"], "Accounts must be connected to the profile."),
    "platforms.uploadpost.tiktok_privacy": ("Posting", "TikTok privacy", "enum",
                                            ["PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS",
                                             "FOLLOWER_OF_CREATOR", "SELF_ONLY"],
                                            "PUBLIC_TO_EVERYONE", "SELF_ONLY = only you can see it."),
    "platforms.uploadpost.youtube_privacy": ("Posting", "YouTube privacy", "enum",
                                             ["public", "unlisted", "private"], "public", ""),
    "platforms.uploadpost.queue": ("Posting", "Use Upload-Post time slots", "bool", None, False,
                                   "On = posts wait for the time slots set in the Upload-Post dashboard."),
    "platforms.tiktok.enabled": ("Posting", "Post to TikTok directly (own TikTok app)", "bool", None, False,
                                 "Separate from Upload-Post; uses the TikTok login saved by `claud auth tiktok`."),
    "platforms.youtube.enabled": ("Posting", "Post to YouTube directly (own Google app)", "bool", None, False,
                                  "Separate from Upload-Post; uses the login saved by `claud auth youtube`."),
    "platforms.manual.enabled": ("Posting", "Also save copies to data/ready", "bool", None, False,
                                 "Keeps a copy of each video with a caption file, to upload by hand."),
    "render.layout_by_type.gaming": ("Edit style", "Gaming clips", "enum", LAYOUTS, "auto",
                                     "auto = facecam on top if found, else blur."),
    "render.layout_by_type.irl": ("Edit style", "IRL / Just Chatting clips", "enum", LAYOUTS, "face",
                                  "face = full screen, centred on the person."),
    "render.gameplay_mode": ("Edit style", "Gameplay under the facecam", "enum", ["crop", "fit"], "crop",
                             "crop = zoom in to fill; fit = whole game frame on a blur."),
    "render.captions": ("Edit style", "Captions", "bool", None, True, "Word-by-word speech captions."),
    "render.whisper_model": ("Edit style", "Caption accuracy", "enum",
                             ["tiny", "base", "small", "medium", "large-v3-turbo"], "small",
                             "Bigger is more accurate but slower; large-v3-turbo needs a GPU to be quick."),
    "render.divider": ("Edit style", "Line between facecam and gameplay", "bool", None, True, ""),
    "render.normalize_volume": ("Edit style", "Even out volume", "bool", None, True, ""),
    "hook.enabled": ("Edit style", "Hook text at the start", "bool", None, True, ""),
    "hook.use_claude": ("Edit style", "Claude writes the hook", "bool", None, False,
                        "Needs ANTHROPIC_API_KEY in .env; otherwise keyword hooks are used."),
    "rewards.min_pool_usd": ("Reward filters", "Large pool = at least ($ left)", "int", (0, 10_000_000), 5000,
                             "Only campaigns with at least this much budget left are shown."),
    "rewards.min_cpm_usd": ("Reward filters", "Lowest pay per 1,000 views ($)", "float", (0, 100), 0.5,
                            "Campaigns paying less than this aren't marked eligible."),
    "rewards.show_other_streamers": ("Reward filters", "Also show streamers not on my list", "bool", None, True,
                                     "Off = only campaigns for streamers Claud already clips."),
    "rewards.file": ("Reward filters", "Campaign file", "str", None, "data/campaigns.json",
                     "The campaign list you save, as JSON or CSV."),
}

LOGIN_RE = re.compile(r"^[a-z0-9_]{3,25}$")


def _yaml() -> YAML:
    y = YAML()
    y.preserve_quotes = True
    y.width = 4096
    y.indent(mapping=2, sequence=4, offset=2)
    return y


def load_doc(path: Path) -> CommentedMap:
    if not path.exists():
        example = Path(__file__).resolve().parents[1] / "config.example.yaml"
        if not example.exists():
            raise FileNotFoundError(f"{path} not found")
        shutil.copyfile(example, path)
    return _yaml().load(path.read_text(encoding="utf-8")) or CommentedMap()


def dump(doc) -> str:
    buf = io.StringIO()
    _yaml().dump(doc, buf)
    return buf.getvalue()


def save(path: Path, doc) -> None:
    """Validate the new settings, keep a backup, then replace the file in one step."""
    text = dump(doc)
    fd, tmp = tempfile.mkstemp(suffix=".yaml", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        config.load(tmp)  # raises ValueError / yaml errors if the result isn't usable
        if path.exists():
            shutil.copyfile(path, path.with_name(path.name + ".bak"))
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def get(doc, dotted: str, default=None):
    node = doc
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def _set(doc, dotted: str, value) -> None:
    parts = dotted.split(".")
    node = doc
    for part in parts[:-1]:
        if not isinstance(node.get(part), dict):
            node[part] = CommentedMap()
        node = node[part]
    if type(value) is str:
        # ruamel.yaml >= 0.19 keeps the old value's quoting when a key is replaced, so
        # `profile: ""` would save as `profile: "name"`. Ask for plain style; the
        # emitter still quotes values that need it ("true", "123", "a: b", "").
        value = PlainScalarString(value)
    node[parts[-1]] = value


def coerce(dotted: str, value):
    """Check a submitted value against FIELDS and convert it; raises ValueError."""
    if dotted not in FIELDS:
        raise ValueError(f"{dotted} can't be changed from the dashboard")
    _group, label, kind, options, _default, _help = FIELDS[dotted]
    if kind == "int":
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise ValueError(f"{label}: enter a whole number") from None
        low, high = options
        if not low <= number <= high:
            raise ValueError(f"{label}: must be between {low} and {high}")
        return number
    if kind == "float":
        try:
            number = round(float(value), 4)
        except (TypeError, ValueError):
            raise ValueError(f"{label}: enter a number") from None
        low, high = options
        if not low <= number <= high:
            raise ValueError(f"{label}: must be between {low} and {high}")
        return number
    if kind == "bool":
        if isinstance(value, bool):
            return value
        raise ValueError(f"{label}: must be on or off")
    if kind == "enum":
        if value not in options:
            raise ValueError(f"{label}: pick one of {', '.join(options)}")
        return value
    if kind == "subset":
        if not isinstance(value, list) or not value or any(v not in options for v in value):
            raise ValueError(f"{label}: pick at least one of {', '.join(options)}")
        seq = CommentedSeq([v for v in options if v in value])
        seq.fa.set_flow_style()
        return seq
    if kind == "str":
        text = str(value or "").strip()
        if not text or len(text) > 100:
            raise ValueError(f"{label}: can't be empty")
        return text
    raise ValueError(f"Unknown setting type for {dotted}")


def apply_changes(doc, changes: dict) -> None:
    for dotted, value in changes.items():
        _set(doc, dotted, coerce(dotted, value))


def values(doc) -> dict:
    out = {}
    for dotted, (_g, _l, kind, _o, default, _h) in FIELDS.items():
        value = get(doc, dotted, default)
        out[dotted] = list(value) if kind == "subset" and value is not None else value
    return out


def fields_for_ui() -> list[dict]:
    return [
        {"key": k, "group": g, "label": l, "kind": kind,
         "options": list(o) if isinstance(o, (list, tuple)) else None, "help": h}
        for k, (g, l, kind, o, _d, h) in FIELDS.items()
    ]


def streamers(doc) -> list[dict]:
    return [
        {"login": s.get("login", ""), "permission": s.get("permission", ""),
         "hashtags": list(s.get("extra_hashtags") or [])}
        for s in (doc.get("streamers") or []) if isinstance(s, dict)
    ]


def add_streamer(doc, login: str, permission: str, hashtags: list[str] | str | None = None) -> None:
    login = (login or "").strip().lower().lstrip("@")
    if "twitch.tv/" in login:
        login = login.rstrip("/").rsplit("/", 1)[-1]
    if not LOGIN_RE.match(login):
        raise ValueError("Twitch name: 3-25 letters, numbers or underscores (as in twitch.tv/<name>)")
    permission = (permission or "").strip()
    if not permission:
        raise ValueError("Write down how this streamer gave permission")
    if any(s["login"].lower() == login for s in streamers(doc)):
        raise ValueError(f"{login} is already on the list")
    if isinstance(hashtags, str):
        hashtags = [h for h in re.split(r"[\s,]+", hashtags) if h]
    tags = CommentedSeq(["#" + h.lstrip("#") for h in (hashtags or [login])])
    tags.fa.set_flow_style()
    entry = CommentedMap([("login", login), ("permission", permission), ("extra_hashtags", tags)])
    if not isinstance(doc.get("streamers"), list):
        doc["streamers"] = CommentedSeq()
    doc["streamers"].append(entry)


def remove_streamer(doc, login: str) -> None:
    items = doc.get("streamers") or []
    for i, s in enumerate(items):
        if isinstance(s, dict) and str(s.get("login", "")).lower() == (login or "").lower():
            del items[i]
            return
    raise ValueError(f"{login} isn't on the list")
