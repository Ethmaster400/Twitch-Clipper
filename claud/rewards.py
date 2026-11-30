"""Clipping reward campaigns (Content Rewards / Whop and similar) and which ones Claud qualifies for.

Campaign lists come from one of two places, set under `rewards:` in config.yaml:

  source: file    a JSON or CSV file you save yourself (default data/campaigns.json), e.g. an
                  export of a Content Rewards scraper run from the Apify console
  source: apify   Claud runs an Apify Content Rewards scraper for you when you press Refresh
                  (needs APIFY_TOKEN in .env; Apify bills its own account for each run)

Nothing is fetched until you ask: the dashboard shows the last saved list. A campaign counts
as eligible when it's live, a clipping campaign, has at least `min_pool_usd` left, pays at
least `min_cpm_usd` per 1,000 views, accepts a platform Claud posts to, and is for a
streamer on your list. Joining a campaign and submitting clips still happens on its page.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("claud")

DEFAULTS = {
    "source": "file",
    "file": "data/campaigns.json",
    "apify_actor": "automation-lab~whop-content-rewards-scraper",
    "max_items": 200,
    "min_pool_usd": 5000,
    "min_cpm_usd": 0.5,
    "show_other_streamers": True,
}
CACHE_NAME = "rewards_cache.json"
APIFY_URL = "https://api.apify.com/v2/acts/{actor}/run-sync-get-dataset-items"
ACTOR_RE = re.compile(r"^[\w.-]+[~/][\w.-]+$")

PLATFORM_NAMES = {
    "tiktok": "tiktok", "tik tok": "tiktok",
    "youtube": "youtube", "youtube shorts": "youtube", "yt": "youtube", "shorts": "youtube",
    "instagram": "instagram", "instagram reels": "instagram", "ig": "instagram", "reels": "instagram",
    "x": "x", "twitter": "x", "facebook": "facebook", "fb": "facebook", "snapchat": "snapchat",
}


def options(raw_config: dict) -> dict:
    opts = dict(DEFAULTS)
    opts.update({k: v for k, v in ((raw_config or {}).get("rewards") or {}).items() if v is not None})
    return opts


# ---------- reading campaign lists ----------

def _first(row: dict, *keys, default=None):
    for key in keys:
        if key in row and row[key] not in (None, ""):
            return row[key]
    return default


def _money(value) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).replace(",", "").strip()
    m = re.search(r"-?\d+(\.\d+)?", text)
    if not m:
        return None
    number = float(m.group(0))
    if re.search(r"\d\s*k\b", text, re.I):
        number *= 1000
    return number


def _platforms(value) -> list[str]:
    if value is None:
        return []
    items = value if isinstance(value, list) else re.split(r"[,;|/]+", str(value))
    out = []
    for item in items:
        if isinstance(item, dict):
            item = _first(item, "name", "platform", "id", default="")
        name = PLATFORM_NAMES.get(str(item).strip().lower(), str(item).strip().lower())
        if name and name not in out:
            out.append(name)
    return out


def _bool(value) -> bool | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("true", "yes", "1", "y")


def normalize(row: dict) -> dict:
    """One campaign from any of the known scraper formats, in Claud's field names."""
    total = _money(_first(row, "totalBudgetUsd", "total_budget", "budget", "budgetUsd", "poolUsd", "pool"))
    spent = _money(_first(row, "budgetSpentUsd", "budget_spent"))
    left = _money(_first(row, "budgetRemainingUsd", "budgetLeftUsd", "budget_left", "budgetRemaining", "remaining"))
    if left is None and total is not None and spent is not None:
        left = max(total - spent, 0.0)
    status = str(_first(row, "status", default="") or "").strip().lower()
    live = _bool(_first(row, "isLive", "live"))
    if live is None:
        live = status not in ("ended", "paused", "completed", "closed", "inactive", "out of budget", "draft")
    ctype = str(_first(row, "campaignType", "payoutType", "type", default="") or "").strip().lower()
    return {
        "title": str(_first(row, "title", "name", "campaign", default="") or "").strip(),
        "brand": str(_first(row, "brand", "creator", "streamer", "operator", default="") or "").strip(),
        "cpm": _money(_first(row, "rewardPer1kUsd", "rewardPerThousandUsd", "cpmUsd", "cpm", "rewardPer1k", "rate")),
        "budget_total": total,
        "budget_left": left,
        "max_per_clip": _money(_first(row, "maxPayoutUsd", "maxPayoutPerVideoUsd", "maxPayout", "max_per_clip")),
        "platforms": _platforms(_first(row, "platforms", "socialPlatforms", "allowedPlatforms")),
        "type": ctype,
        "live": live,
        "requires_application": bool(_bool(_first(row, "requiresApplication", "requires_application"))),
        "url": str(_first(row, "campaignUrl", "url", "link", default="") or "").strip(),
    }


def parse(text: str, name: str = "") -> list[dict]:
    """Campaign rows from JSON (a list, or an object with items/data/campaigns) or CSV text."""
    stripped = text.lstrip("﻿").strip()
    if not stripped:
        return []
    if name.lower().endswith(".csv") or not stripped.startswith(("[", "{")):
        rows = list(csv.DictReader(io.StringIO(stripped)))
    else:
        data = json.loads(stripped)
        if isinstance(data, dict):
            data = _first(data, "items", "data", "campaigns", "results", default=[])
        rows = [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []
    return [normalize(r) for r in rows]


def fetch_apify(opts: dict, timeout: int = 300) -> list[dict]:
    """Run the Apify scraper once and return its rows (raw). Needs APIFY_TOKEN in .env."""
    import requests

    token = os.environ.get("APIFY_TOKEN")
    if not token:
        raise RuntimeError("Add APIFY_TOKEN to .env to refresh campaigns from Apify (or use source: file)")
    actor = str(opts.get("apify_actor") or "").replace("/", "~")
    if not ACTOR_RE.match(actor):
        raise ValueError("rewards.apify_actor should look like username~actor-name")
    resp = requests.post(
        APIFY_URL.format(actor=actor),
        headers={"Authorization": f"Bearer {token}"},  # header, so the token never lands in a URL or log
        json={"maxItems": int(opts.get("max_items") or 200)},
        timeout=timeout,
    )
    if resp.status_code in (401, 403):
        raise RuntimeError("Apify refused the token in APIFY_TOKEN")
    if not resp.ok:
        raise RuntimeError(f"Apify run failed ({resp.status_code})")
    data = resp.json()
    return data if isinstance(data, list) else []


# ---------- deciding what Claud qualifies for ----------

def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def match_streamer(campaign: dict, logins: list[str]) -> str | None:
    haystack = _norm(campaign["brand"]) + " " + _norm(campaign["title"])
    for login in logins:
        key = _norm(login)
        if len(key) >= 3 and key in haystack:
            return login
    return None


def posting_platforms(raw_config: dict) -> list[str]:
    platforms = (raw_config or {}).get("platforms") or {}
    out = []
    up = platforms.get("uploadpost") or {}
    if up.get("enabled"):
        out += [p for p in (up.get("platforms") or []) if p not in out]
    for name in ("tiktok", "youtube"):
        if (platforms.get(name) or {}).get("enabled") and name not in out:
            out.append(name)
    return out


def evaluate(campaigns: list[dict], raw_config: dict) -> list[dict]:
    """Large-pool live campaigns, each with `eligible` and the reasons it isn't."""
    opts = options(raw_config)
    min_pool = float(opts.get("min_pool_usd") or 0)
    min_cpm = float(opts.get("min_cpm_usd") or 0)
    logins = [str(s.get("login", "")) for s in (raw_config.get("streamers") or []) if isinstance(s, dict)]
    ours = posting_platforms(raw_config)
    out = []
    for c in campaigns:
        pool = c["budget_left"] if c["budget_left"] is not None else c["budget_total"]
        if not c["live"] or pool is None or pool < min_pool:
            continue  # only live, large pools are shown
        reasons = []
        if c["type"] and ("ugc" in c["type"] or c["type"] in ("retainer", "perpost", "per_post")):
            reasons.append("Not a clipping-per-view campaign")
        if c["cpm"] is not None and c["cpm"] < min_cpm:
            reasons.append(f"Pays under ${min_cpm:g} per 1,000 views")
        if c["platforms"] and ours and not set(c["platforms"]) & set(ours):
            reasons.append("Doesn't accept " + "/".join(ours))
        if not ours:
            reasons.append("No posting platform is on in your config")
        streamer = match_streamer(c, logins)
        if not streamer:
            reasons.append("Streamer isn't on your list")
        row = dict(c, pool=pool, streamer=streamer, eligible=not reasons, reasons=reasons,
                   platforms_ok=[p for p in c["platforms"] if p in ours])
        if not streamer and not opts.get("show_other_streamers", True):
            continue
        out.append(row)
    out.sort(key=lambda r: (not r["eligible"], -(r["pool"] or 0), -(r["cpm"] or 0)))
    return out


# ---------- the list the dashboard shows ----------

def _cache_path(data_dir: Path) -> Path:
    return Path(data_dir) / CACHE_NAME


def load(raw_config: dict, data_dir: Path, base_dir: Path | None = None) -> dict:
    """The saved campaign list, evaluated. Reads only local files."""
    opts = options(raw_config)
    result = {"source": opts["source"], "fetched_at": None, "rows": [], "error": None,
              "min_pool_usd": opts["min_pool_usd"], "min_cpm_usd": opts["min_cpm_usd"],
              "platforms": posting_platforms(raw_config), "count": 0}
    try:
        if opts["source"] == "apify":
            cache = _cache_path(data_dir)
            if not cache.exists():
                result["error"] = "No campaigns yet. Press Refresh to fetch them from Apify."
                return result
            saved = json.loads(cache.read_text(encoding="utf-8"))
            campaigns = [normalize(r) for r in saved.get("items", [])]
            result["fetched_at"] = saved.get("fetched_at")
        else:
            path = Path(opts["file"])
            if not path.is_absolute() and base_dir is not None:
                path = Path(base_dir) / path
            if path.suffix.lower() not in (".json", ".csv"):
                result["error"] = "The campaign file must be a .json or .csv file"
                return result
            if not path.exists():
                result["error"] = f"No campaign list yet. Save one as {opts['file']} (JSON or CSV)."
                return result
            campaigns = parse(path.read_text(encoding="utf-8"), path.name)
            result["fetched_at"] = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(timespec="minutes")
    except (ValueError, OSError, csv.Error) as e:
        result["error"] = f"Couldn't read the campaign list: {e}"
        return result
    result["count"] = len(campaigns)
    result["rows"] = evaluate(campaigns, raw_config)
    return result


def refresh(raw_config: dict, data_dir: Path) -> None:
    """Fetch a new list (apify source only) and save it next to the bot's database."""
    opts = options(raw_config)
    if opts["source"] != "apify":
        raise ValueError(f"Campaigns come from {opts['file']}; replace that file to update them")
    items = fetch_apify(opts)
    cache = _cache_path(data_dir)
    cache.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_suffix(".tmp")
    tmp.write_text(json.dumps({"fetched_at": datetime.now(timezone.utc).isoformat(timespec="minutes"),
                               "items": items}), encoding="utf-8")
    os.replace(tmp, cache)
    log.info("Saved %d clipping campaigns from Apify", len(items))
