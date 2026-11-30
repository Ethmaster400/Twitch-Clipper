import json
import shutil
from pathlib import Path

import pytest
import yaml

from claud import rawconfig, rewards

EXAMPLE = Path(__file__).resolve().parents[1] / "config.example.yaml"

RAW = {
    "streamers": [{"login": "caseoh_", "permission": "program"}, {"login": "jynxzi", "permission": "DM"}],
    "platforms": {"uploadpost": {"enabled": True, "platforms": ["tiktok", "youtube"]},
                  "tiktok": {"enabled": False}, "youtube": {"enabled": False}},
    "rewards": {"min_pool_usd": 5000, "min_cpm_usd": 0.5},
}

# automation-lab scraper format
AUTOMATION_LAB = [
    {"title": "CaseOh Clipping", "brand": "CaseOh", "status": "active", "campaignType": "clipping",
     "rewardPer1kUsd": 1.5, "totalBudgetUsd": 20000, "budgetSpentUsd": 5000, "budgetRemainingUsd": 15000,
     "platforms": ["TikTok", "YouTube Shorts"], "campaignUrl": "https://contentrewards.com/c/campaigns/abc"},
    {"title": "Small pool", "brand": "Jynxzi", "status": "active", "rewardPer1kUsd": 2,
     "totalBudgetUsd": 3000, "budgetRemainingUsd": 900, "platforms": ["TikTok"]},
    {"title": "Ended", "brand": "Jynxzi", "status": "ended", "rewardPer1kUsd": 2,
     "totalBudgetUsd": 50000, "budgetRemainingUsd": 40000, "platforms": ["TikTok"]},
    {"title": "IShowSpeed x Brand", "brand": "Brand", "status": "active", "rewardPer1kUsd": 1,
     "totalBudgetUsd": 8000, "budgetRemainingUsd": 7300, "platforms": ["TikTok", "Instagram"]},
    {"title": "Jynxzi IG only", "brand": "Jynxzi", "status": "active", "rewardPer1kUsd": 1,
     "totalBudgetUsd": 10000, "budgetRemainingUsd": 10000, "platforms": ["Instagram"]},
    {"title": "Jynxzi cheap", "brand": "Jynxzi", "status": "active", "rewardPer1kUsd": 0.25,
     "totalBudgetUsd": 10000, "budgetRemainingUsd": 9000, "platforms": ["TikTok"]},
]

# fayoussef scraper format
FAYOUSSEF = [
    {"title": "Jynxzi Season", "brand": "Jynxzi", "payoutType": "cpm", "rewardPerThousandUsd": 1.0,
     "totalBudgetUsd": 12000, "budgetSpentUsd": 2000, "budgetLeftUsd": 10000, "socialPlatforms": ["tiktok"],
     "isLive": True, "requiresApplication": True, "campaignUrl": "https://whop.com/x"},
]


def test_normalize_both_scraper_formats():
    a = rewards.normalize(AUTOMATION_LAB[0])
    assert a["cpm"] == 1.5 and a["budget_left"] == 15000 and a["platforms"] == ["tiktok", "youtube"]
    assert a["live"] and a["brand"] == "CaseOh"
    f = rewards.normalize(FAYOUSSEF[0])
    assert f["cpm"] == 1.0 and f["budget_left"] == 10000 and f["requires_application"] and f["live"]


def test_evaluate_marks_eligible_and_explains_the_rest():
    campaigns = [rewards.normalize(r) for r in AUTOMATION_LAB + FAYOUSSEF]
    rows = rewards.evaluate(campaigns, RAW)
    titles = [r["title"] for r in rows]
    assert "Small pool" not in titles and "Ended" not in titles          # only live, large pools
    by = {r["title"]: r for r in rows}
    assert by["CaseOh Clipping"]["eligible"] and by["CaseOh Clipping"]["streamer"] == "caseoh_"
    assert by["Jynxzi Season"]["eligible"]
    assert by["IShowSpeed x Brand"]["reasons"] == ["Streamer isn't on your list"]
    assert any("Doesn't accept" in x for x in by["Jynxzi IG only"]["reasons"])
    assert any("per 1,000" in x for x in by["Jynxzi cheap"]["reasons"])
    assert [r["eligible"] for r in rows][:2] == [True, True]             # eligible first, biggest pool first
    assert rows[0]["title"] == "CaseOh Clipping"


def test_hide_other_streamers():
    raw = dict(RAW, rewards={"min_pool_usd": 5000, "show_other_streamers": False})
    rows = rewards.evaluate([rewards.normalize(r) for r in AUTOMATION_LAB], raw)
    assert all(r["streamer"] for r in rows)


def test_csv_and_wrapped_json():
    csv_text = "title,brand,rewardPer1kUsd,totalBudgetUsd,budgetRemainingUsd,platforms,status\n" \
               'CaseOh run,CaseOh,$1.20,"$25,000",$12k,"TikTok, YouTube",active\n'
    rows = rewards.parse(csv_text, "campaigns.csv")
    assert rows[0]["budget_left"] == 12000 and rows[0]["cpm"] == 1.2 and rows[0]["platforms"] == ["tiktok", "youtube"]
    rows = rewards.parse(json.dumps({"items": FAYOUSSEF}), "x.json")
    assert rows[0]["title"] == "Jynxzi Season"


def test_load_from_file_and_missing_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    data = tmp_path / "data"
    data.mkdir()
    result = rewards.load(RAW, data)
    assert result["error"] and "data/campaigns.json" in result["error"]
    (data / "campaigns.json").write_text(json.dumps(AUTOMATION_LAB))
    result = rewards.load(RAW, data)
    assert result["error"] is None and result["count"] == 6 and result["rows"][0]["eligible"]
    raw = dict(RAW, rewards={"file": ".env"})                           # only .json / .csv are read
    assert "json or .csv" in rewards.load(raw, data)["error"]


def test_apify_source_needs_token_and_never_puts_it_in_the_url(tmp_path, monkeypatch):
    raw = dict(RAW, rewards={"source": "apify"})
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    with pytest.raises(RuntimeError, match="APIFY_TOKEN"):
        rewards.refresh(raw, tmp_path)
    assert "Refresh" in rewards.load(raw, tmp_path)["error"]

    calls = {}

    class Resp:
        status_code, ok = 200, True

        def json(self):
            return AUTOMATION_LAB

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.update(url=url, headers=headers, body=json)
        return Resp()

    import requests
    monkeypatch.setattr(requests, "post", fake_post)
    monkeypatch.setenv("APIFY_TOKEN", "apify_api_secretvalue123")
    rewards.refresh(raw, tmp_path)
    assert "secretvalue" not in calls["url"] and calls["headers"]["Authorization"].endswith("secretvalue123")
    assert "automation-lab~whop-content-rewards-scraper" in calls["url"]
    result = rewards.load(raw, tmp_path)
    assert result["fetched_at"] and result["rows"][0]["title"] == "CaseOh Clipping"
    assert "secretvalue" not in (tmp_path / "rewards_cache.json").read_text()


def test_file_source_refuses_refresh(tmp_path):
    with pytest.raises(ValueError, match="campaigns.json"):
        rewards.refresh(RAW, tmp_path)


# ---------- editing config.yaml as text ----------

@pytest.fixture
def cfg_path(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "config.yaml"
    shutil.copyfile(EXAMPLE, path)
    return path


def test_raw_save_keeps_backup_and_text(cfg_path):
    before = cfg_path.read_text()
    text = before.replace("max_posts_per_run: 3", "max_posts_per_run: 2")
    rawconfig.save(cfg_path, text)
    assert cfg_path.read_text() == text
    assert (cfg_path.parent / "config.yaml.bak").read_text() == before
    rawconfig.restore_backup(cfg_path)
    assert cfg_path.read_text() == before
    assert (cfg_path.parent / "config.yaml.bak").read_text() == text   # undo can be undone


@pytest.mark.parametrize("change,message", [
    (lambda t: t + "\n  bad: [indent\n", "YAML"),
    (lambda t: t.replace('permission: "Email from 2026-10-01, clipping program terms v2"', 'permission: ""'), "permission"),
    (lambda t: t + "\nanthropic_api_key: abc123def456\n", "anthropic_api_key"),
    (lambda t: t + "\nnotes: sk-ant-api03-abcdefghijklmnop\n", "API key"),
    (lambda t: "just a string\n", "list of settings"),
])
def test_raw_save_refuses_bad_text(cfg_path, change, message):
    before = cfg_path.read_text()
    with pytest.raises(ValueError, match=message):
        rawconfig.save(cfg_path, change(before))
    assert cfg_path.read_text() == before
    assert not list(cfg_path.parent.glob("tmp*.yaml"))


def test_raw_read_masks_secrets_but_not_file_paths(cfg_path):
    cfg_path.write_text(cfg_path.read_text() + "\nupload_post_api_key: realkey123   # oops\n")
    text = rawconfig.read(cfg_path)
    assert "realkey123" not in text and "upload_post_api_key: ********   # oops" in text
    assert "client_secrets: secrets/youtube_client_secret.json" in text
    assert "token_file: secrets/tiktok_token.json" in text
    with pytest.raises(ValueError, match="hidden"):
        rawconfig.save(cfg_path, text)                               # can't save the mask back


def test_example_config_rewards_section_is_valid():
    raw = yaml.safe_load(EXAMPLE.read_text())
    assert rewards.options(raw)["min_pool_usd"] == 5000
    rawconfig.check(EXAMPLE.read_text())
