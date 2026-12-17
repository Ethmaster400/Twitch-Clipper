import http.client
import json
import shutil
import socket
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from claud import dashboard, schedule, settings

EXAMPLE = Path(__file__).resolve().parents[1] / "config.example.yaml"


@pytest.fixture
def cfg_path(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # data_dir in the example is relative
    path = tmp_path / "config.yaml"
    shutil.copyfile(EXAMPLE, path)
    return path


def test_changes_keep_comments_and_layout(cfg_path):
    doc = settings.load_doc(cfg_path)
    settings.apply_changes(doc, {
        "selection.min_views": 300,
        "platforms.uploadpost.platforms": ["youtube", "tiktok"],
        "platforms.uploadpost.enabled": True,
        "platforms.uploadpost.profile": "default",
        "render.layout_by_type.irl": "blur",
    })
    settings.save(cfg_path, doc)
    text = cfg_path.read_text()
    assert "  min_views: 300            # ignore clips below this view count" in text
    assert "    platforms: [tiktok, youtube]" in text            # option order, flow style kept
    assert "# Only streamers who have given you permission" in text
    assert (cfg_path.parent / "config.yaml.bak").exists()
    values = settings.values(settings.load_doc(cfg_path))
    assert values["selection.min_views"] == 300 and values["render.layout_by_type.irl"] == "blur"


@pytest.mark.parametrize("key,value", [
    ("selection.min_views", -5),
    ("selection.max_posts_per_run", "lots"),
    ("render.layout_by_type.irl", "sideways"),
    ("platforms.uploadpost.platforms", []),
    ("platforms.uploadpost.profile", "   "),
    ("render.captions", "yes"),
    ("data_dir", "/etc"),                                  # not editable from the dashboard
])
def test_bad_values_are_rejected(cfg_path, key, value):
    doc = settings.load_doc(cfg_path)
    with pytest.raises(ValueError):
        settings.apply_changes(doc, {key: value})


def test_add_and_remove_streamers(cfg_path):
    doc = settings.load_doc(cfg_path)
    settings.add_streamer(doc, "https://www.twitch.tv/CaseOh_/", "Clipping program, 2026-11-27", "caseoh, #clips")
    settings.save(cfg_path, doc)
    doc = settings.load_doc(cfg_path)
    caseoh = next(s for s in settings.streamers(doc) if s["login"] == "caseoh_")
    assert caseoh["hashtags"] == ["#caseoh", "#clips"]
    with pytest.raises(ValueError, match="already"):
        settings.add_streamer(doc, "caseoh_", "again")
    with pytest.raises(ValueError, match="permission"):
        settings.add_streamer(doc, "jynxzi", "")
    with pytest.raises(ValueError, match="Twitch name"):
        settings.add_streamer(doc, "no spaces allowed", "ok")
    settings.remove_streamer(doc, "caseoh_")
    settings.save(cfg_path, doc)
    assert "caseoh_" not in [s["login"] for s in settings.streamers(settings.load_doc(cfg_path))]


def test_invalid_result_is_not_saved(cfg_path):
    before = cfg_path.read_text()
    doc = settings.load_doc(cfg_path)
    doc["streamers"][0]["permission"] = ""      # config.load refuses streamers without permission
    with pytest.raises(ValueError):
        settings.save(cfg_path, doc)
    assert cfg_path.read_text() == before
    assert not list(cfg_path.parent.glob("tmp*.yaml"))


def test_schedule_times_are_validated():
    for bad in ([], ["7pm"], ["25:00"], ["12:60"]):
        with pytest.raises((ValueError, RuntimeError)):
            schedule.set_times(bad)


@pytest.fixture
def server(cfg_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    dash = dashboard.Dashboard(cfg_path)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), dashboard.make_handler(dash, port))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield dash, port
    httpd.shutdown()
    httpd.server_close()


def request(port, method, path, body=None, token=None, host=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Host": host or f"127.0.0.1:{port}"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["X-Claud-Token"] = token
    conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    return resp.status, data


def test_server_serves_page_and_state(server):
    dash, port = server
    status, page = request(port, "GET", "/")
    assert status == 200 and dash.token.encode() in page and b"Claud" in page
    status, data = request(port, "GET", "/api/state")
    state = json.loads(data)
    assert status == 200 and state["values"]["selection.max_posts_per_run"] == 3
    assert state["schedule"] == {"supported": False}         # not Windows here
    assert any(f["key"] == "render.layout_by_type.irl" for f in state["fields"])


def test_server_saves_settings_with_token(server, cfg_path):
    dash, port = server
    status, data = request(port, "POST", "/api/settings", {"changes": {"selection.max_posts_per_run": 1}}, dash.token)
    assert status == 200 and json.loads(data)["values"]["selection.max_posts_per_run"] == 1
    assert "max_posts_per_run: 1" in cfg_path.read_text()
    status, data = request(port, "POST", "/api/settings", {"changes": {"selection.min_views": -1}}, dash.token)
    assert status == 400 and "between" in json.loads(data)["error"]
    status, _ = request(port, "POST", "/api/streamers/add",
                        {"login": "jynxzi", "permission": "Discord DM", "hashtags": ""}, dash.token)
    assert status == 200 and "login: jynxzi" in cfg_path.read_text()


def test_server_refuses_without_token_or_from_other_hosts(server, cfg_path):
    dash, port = server
    before = cfg_path.read_text()
    status, _ = request(port, "POST", "/api/settings", {"changes": {"selection.max_posts_per_run": 9}})
    assert status == 403
    status, _ = request(port, "POST", "/api/settings", {"changes": {"selection.max_posts_per_run": 9}}, "wrong")
    assert status == 403
    status, _ = request(port, "GET", "/", host="evil.example:80")   # DNS-rebinding style request
    assert status == 403
    assert cfg_path.read_text() == before


def test_schedule_actions_explain_windows_only(server):
    dash, port = server
    status, data = request(port, "POST", "/api/schedule", {"action": "run"}, dash.token)
    assert status == 400 and "Windows" in json.loads(data)["error"]


def test_server_edits_whole_config_and_hides_keys(server, cfg_path):
    dash, port = server
    cfg_path.write_text(cfg_path.read_text() + "\nupload_post_api_key: realkey123\n")
    status, data = request(port, "GET", "/api/config/raw")
    raw = json.loads(data)
    assert status == 200 and "realkey123" not in raw["text"] and "max_posts_per_run: 3" in raw["text"]

    cfg_path.write_text(cfg_path.read_text().replace("\nupload_post_api_key: realkey123\n", "\n"))
    text = cfg_path.read_text().replace("max_posts_per_run: 3", "max_posts_per_run: 2")
    status, data = request(port, "POST", "/api/config/raw", {"text": text})          # no token
    assert status == 403
    status, data = request(port, "POST", "/api/config/raw", {"text": text}, dash.token)
    out = json.loads(data)
    assert status == 200 and out["values"]["selection.max_posts_per_run"] == 2 and out["raw"]["has_backup"]
    status, data = request(port, "POST", "/api/config/raw", {"text": text + "\nselection: [oops\n"}, dash.token)
    assert status == 400 and "YAML" in json.loads(data)["error"]
    status, data = request(port, "POST", "/api/config/raw",
                           {"text": text.replace("max_posts_per_run: 2", "max_posts_per_run: 500")}, dash.token)
    assert status == 400 and "between" in json.loads(data)["error"]
    assert "max_posts_per_run: 2" in cfg_path.read_text()
    status, _ = request(port, "POST", "/api/config/restore", {}, dash.token)
    assert status == 200 and "max_posts_per_run: 3" in cfg_path.read_text()        # undo brings back the old file


def test_server_lists_rewards(server, cfg_path):
    dash, port = server
    status, data = request(port, "GET", "/api/rewards")
    assert status == 200 and "campaigns.json" in json.loads(data)["error"]
    (cfg_path.parent / "data").mkdir(exist_ok=True)
    (cfg_path.parent / "data" / "campaigns.json").write_text(json.dumps([
        {"title": "Example clipping", "brand": "examplestreamer", "status": "active", "rewardPer1kUsd": 1,
         "budgetRemainingUsd": 9000, "platforms": ["TikTok", "YouTube"]}]))
    status, data = request(port, "GET", "/api/rewards")
    rows = json.loads(data)["rows"]
    assert status == 200 and rows[0]["eligible"] and rows[0]["streamer"] == "examplestreamer"
    status, _ = request(port, "POST", "/api/rewards/refresh", {}, dash.token)
    assert status == 404                                                           # no online fetching


def test_uploadpost_panel_never_shows_the_key(server, cfg_path, monkeypatch):
    from claud.uploaders import uploadpost
    dash, port = server
    monkeypatch.chdir(cfg_path.parent)
    monkeypatch.delenv("UPLOAD_POST_API_KEY", raising=False)
    status, data = request(port, "POST", "/api/uploadpost/check", {}, dash.token)
    out = json.loads(data)
    assert status == 200 and not out["key_set"] and "UPLOAD_POST_API_KEY" in out["error"]

    monkeypatch.setenv("UPLOAD_POST_API_KEY", "up-secret-key-123")
    monkeypatch.setattr(uploadpost, "profiles", lambda: [
        {"name": "newtiktok", "accounts": {"tiktok": "my_new_handle"}},
        {"name": "old", "accounts": {"tiktok": "old_handle", "youtube": "chan"}}])
    status, data = request(port, "GET", "/api/uploadpost")
    assert status == 200 and json.loads(data)["key_set"] and b"up-secret-key-123" not in data
    status, data = request(port, "POST", "/api/uploadpost/check", {}, dash.token)
    out = json.loads(data)
    assert status == 200 and out["checked"] and b"up-secret-key-123" not in data
    assert any("Pick the profile" in w for w in out["warnings"])               # example profile is ""

    status, data = request(port, "POST", "/api/uploadpost/profile", {"profile": "newtiktok"})   # no token
    assert status == 403
    status, data = request(port, "POST", "/api/uploadpost/profile", {"profile": "newtiktok"}, dash.token)
    assert status == 200 and json.loads(data)["uploadpost"]["profile"] == "newtiktok"
    assert "profile: newtiktok" in cfg_path.read_text()
    status, data = request(port, "POST", "/api/uploadpost/check", {}, dash.token)
    warnings = json.loads(data)["warnings"]
    assert any("youtube isn't connected" in w for w in warnings)                # example posts to tiktok + youtube

    def boom():
        raise RuntimeError("401 bad key up-secret-key-123")
    monkeypatch.setattr(uploadpost, "profiles", boom)
    status, data = request(port, "POST", "/api/uploadpost/check", {}, dash.token)
    assert status == 200 and b"up-secret-key-123" not in data and "didn't accept" in json.loads(data)["error"]


def test_uploadpost_accounts_parsing():
    from claud.uploaders import uploadpost
    user = {"username": "p", "social_accounts": {"tiktok": {"display_name": "Me"}, "youtube": "", "instagram": None}}
    assert uploadpost._accounts(user) == {"tiktok": "Me"}
