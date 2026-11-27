"""`claud dashboard`: a local web page to change Claud's settings and control the scheduler.

Serves on 127.0.0.1 only. Changes need a per-session token embedded in the page, and
requests must address the dashboard by its own host name (blocks DNS-rebinding pages).
"""
from __future__ import annotations

import json
import logging
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import config, schedule, settings

log = logging.getLogger("claud")
MAX_BODY = 64 * 1024


class Dashboard:
    def __init__(self, config_path: str | Path):
        self.path = Path(config_path)
        self.token = secrets.token_urlsafe(24)
        self.lock = threading.Lock()  # one settings write at a time

    def state(self) -> dict:
        doc = settings.load_doc(self.path)
        out = {
            "values": settings.values(doc),
            "fields": settings.fields_for_ui(),
            "streamers": settings.streamers(doc),
            "schedule": schedule.status(),
            "history": [],
            "log": "",
            "config_error": None,
        }
        try:
            cfg = config.load(self.path)
        except Exception as e:
            out["config_error"] = str(e)
            return out
        db_path = cfg.data_dir / "claud.db"
        if db_path.exists():
            from .db import DB
            out["history"] = [dict(r) for r in DB(db_path).history(15)]
        log_path = cfg.data_dir / "claud.log"
        if log_path.exists():
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            out["log"] = "\n".join(lines[-80:])
        return out

    def handle(self, route: str, body: dict) -> dict:
        with self.lock:
            if route == "/api/settings":
                doc = settings.load_doc(self.path)
                settings.apply_changes(doc, body.get("changes") or {})
                settings.save(self.path, doc)
            elif route == "/api/streamers/add":
                doc = settings.load_doc(self.path)
                settings.add_streamer(doc, body.get("login", ""), body.get("permission", ""), body.get("hashtags"))
                settings.save(self.path, doc)
            elif route == "/api/streamers/remove":
                doc = settings.load_doc(self.path)
                settings.remove_streamer(doc, body.get("login", ""))
                settings.save(self.path, doc)
            elif route == "/api/schedule":
                if body.get("action") == "times":
                    schedule.set_times(body.get("times") or [])
                else:
                    schedule.act(body.get("action", ""))
            else:
                raise LookupError(route)
        return self.state()


def make_handler(dash: Dashboard, port: int):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            log.debug("dashboard: " + fmt, *args)

        def _send(self, code: int, payload, content_type="application/json"):
            data = payload if isinstance(payload, bytes) else json.dumps(payload, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(data)

        def _host_ok(self) -> bool:
            if self.headers.get("Host") not in allowed_hosts:
                self._send(403, {"error": "Open the dashboard at http://127.0.0.1:%d" % port})
                return False
            return True

        def do_GET(self):
            if not self._host_ok():
                return
            if self.path == "/":
                page = PAGE.replace("__TOKEN__", dash.token).encode()
                return self._send(200, page, "text/html; charset=utf-8")
            if self.path == "/api/state":
                try:
                    return self._send(200, dash.state())
                except Exception as e:
                    return self._send(500, {"error": str(e)})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._host_ok():
                return
            if not secrets.compare_digest(self.headers.get("X-Claud-Token", ""), dash.token):
                return self._send(403, {"error": "Reload the dashboard page and try again"})
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                return self._send(413, {"error": "too large"})
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
                return self._send(200, dash.handle(self.path, body))
            except LookupError:
                return self._send(404, {"error": "not found"})
            except (ValueError, RuntimeError) as e:
                return self._send(400, {"error": str(e)})
            except Exception as e:
                log.exception("dashboard request failed")
                return self._send(500, {"error": str(e)})

    return Handler


def serve(config_path: str | Path = "config.yaml", port: int = 8787, open_browser: bool = True) -> None:
    dash = Dashboard(config_path)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(dash, port))
    url = f"http://127.0.0.1:{port}"
    print(f"Claud dashboard: {url}  (leave this window open; Ctrl+C to stop)")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Claud Dashboard</title>
<style>
:root {
  --bg: #f6f5fa; --card: #ffffff; --fg: #1d1b24; --muted: #6b6878; --line: #e3e0ec;
  --accent: #6d28d9; --accent-fg: #ffffff; --ok: #15803d; --warn: #b45309; --bad: #b91c1c;
  --chip: #efeaff;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #121118; --card: #1c1a24; --fg: #ecebf2; --muted: #a29fb2; --line: #2e2b3a;
    --accent: #a78bfa; --accent-fg: #17141f; --ok: #4ade80; --warn: #fbbf24; --bad: #f87171;
    --chip: #2a2540;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--fg); font: 15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
header { padding: 20px 24px 8px; display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap; }
header h1 { margin: 0; font-size: 22px; }
header span { color: var(--muted); }
main { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 16px; padding: 12px 24px 40px; }
section { background: var(--card); border: 1px solid var(--line); border-radius: 12px; padding: 16px 18px; }
section.wide { grid-column: 1 / -1; }
h2 { margin: 0 0 12px; font-size: 16px; }
label.row { display: grid; grid-template-columns: 1fr auto; gap: 4px 12px; align-items: center; padding: 8px 0; border-top: 1px solid var(--line); }
label.row:first-of-type { border-top: 0; }
.help { grid-column: 1 / -1; color: var(--muted); font-size: 13px; }
input[type=number], input[type=text], select { font: inherit; color: var(--fg); background: var(--bg); border: 1px solid var(--line); border-radius: 8px; padding: 6px 8px; }
input[type=number] { width: 110px; }
input[type=text] { width: 100%; }
button { font: inherit; border-radius: 8px; border: 1px solid var(--line); background: var(--bg); color: var(--fg); padding: 7px 14px; cursor: pointer; }
button.primary { background: var(--accent); color: var(--accent-fg); border-color: var(--accent); font-weight: 600; }
button.danger { color: var(--bad); }
button:disabled { opacity: .5; cursor: default; }
.actions { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 12px; }
.badge { display: inline-block; padding: 2px 10px; border-radius: 999px; font-weight: 600; font-size: 13px; background: var(--chip); }
.badge.ok { color: var(--ok); } .badge.warn { color: var(--warn); } .badge.bad { color: var(--bad); }
.kv { display: grid; grid-template-columns: auto 1fr; gap: 4px 14px; }
.kv dt { color: var(--muted); }
.kv dd { margin: 0; }
table { width: 100%; border-collapse: collapse; font-size: 14px; }
th, td { text-align: left; padding: 6px 8px; border-top: 1px solid var(--line); vertical-align: top; }
th { color: var(--muted); font-weight: 500; border-top: 0; }
.wrap { overflow-x: auto; }
pre { background: var(--bg); border: 1px solid var(--line); border-radius: 8px; padding: 10px; max-height: 320px; overflow: auto; font-size: 12px; white-space: pre-wrap; word-break: break-word; }
.checks { display: flex; gap: 12px; flex-wrap: wrap; }
.add { display: grid; gap: 8px; margin-top: 12px; }
.muted { color: var(--muted); }
#toast { position: fixed; left: 50%; bottom: 20px; transform: translateX(-50%); background: var(--fg); color: var(--bg); padding: 10px 16px; border-radius: 10px; display: none; max-width: calc(100% - 32px); }
#toast.bad { background: var(--bad); color: #fff; }
.alert { border: 1px solid var(--bad); color: var(--bad); border-radius: 8px; padding: 8px 10px; margin: 0 24px; }
</style>
</head>
<body>
<header><h1>Claud</h1><span>Clip bot settings</span></header>
<div id="alert"></div>
<main>
  <section id="sched"><h2>Schedule</h2><div id="sched-body" class="muted">Loading…</div></section>
  <section id="streamers"><h2>Streamers</h2><div id="streamers-body"></div>
    <form class="add" id="add-form">
      <input type="text" id="add-login" placeholder="Twitch name (twitch.tv/…)" required>
      <input type="text" id="add-perm" placeholder="How did they give permission?" required>
      <input type="text" id="add-tags" placeholder="Hashtags, e.g. #caseoh (optional)">
      <div><button class="primary" type="submit">Add streamer</button></div>
    </form>
  </section>
  <div id="groups" style="display:contents"></div>
  <section class="wide"><h2>Recent posts</h2><div id="history" class="wrap"></div></section>
  <section class="wide"><h2>Log</h2><pre id="log" class="muted">No runs logged yet.</pre></section>
</main>
<div id="toast"></div>
<script>
const TOKEN = "__TOKEN__";
let state = null;

async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json", "X-Claud-Token": TOKEN}, body: JSON.stringify(body)
  };
  const r = await fetch(path, opts);
  const data = await r.json().catch(() => ({error: "Bad response"}));
  if (!r.ok) throw new Error(data.error || r.statusText);
  return data;
}
function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v; else if (k.startsWith("on")) e[k] = v; else e.setAttribute(k, v);
  }
  for (const k of kids) e.append(k instanceof Node ? k : document.createTextNode(k ?? ""));
  return e;
}
function toast(msg, bad = false) {
  const t = document.getElementById("toast");
  t.textContent = msg; t.className = bad ? "bad" : ""; t.style.display = "block";
  clearTimeout(t._h); t._h = setTimeout(() => t.style.display = "none", bad ? 6000 : 2500);
}
async function act(path, body, okMsg) {
  try { state = await api(path, body); render(); toast(okMsg); return true; }
  catch (e) { toast(e.message, true); return false; }
}

function renderSchedule() {
  const s = state.schedule, box = document.getElementById("sched-body");
  box.className = ""; box.replaceChildren();
  if (!s.supported) { box.append(el("p", {class: "muted"}, "Schedule controls work when the dashboard runs on Windows.")); return; }
  if (!s.exists) {
    box.append(el("p", {}, "No schedule set up yet. Pick run times and save."));
  } else {
    const cls = s.state === "Ready" ? "ok" : s.state === "Running" ? "warn" : "bad";
    const label = {Ready: "On", Running: "Running now", Disabled: "Paused"}[s.state] || s.state;
    box.append(el("dl", {class: "kv"},
      el("dt", {}, "Status"), el("dd", {}, el("span", {class: "badge " + cls}, label)),
      el("dt", {}, "Next run"), el("dd", {}, s.state === "Disabled" ? "—" : (s.next || "—")),
      el("dt", {}, "Last run"), el("dd", {}, s.last || "—")));
  }
  const times = el("input", {type: "text", value: (s.times || []).join(", "), "aria-label": "Run times"});
  box.append(el("label", {class: "row"}, el("span", {}, "Run times"), times,
    el("span", {class: "help"}, "24-hour times, comma separated, e.g. 12:00, 19:00")));
  const buttons = el("div", {class: "actions"},
    el("button", {class: "primary", onclick: () => act("/api/schedule", {action: "times", times: times.value.split(",")}, "Schedule saved")}, "Save times"),
    el("button", {onclick: () => act("/api/schedule", {action: "run"}, "Run started")}, "Run now"));
  if (s.exists && s.state === "Disabled")
    buttons.append(el("button", {onclick: () => act("/api/schedule", {action: "enable"}, "Schedule on")}, "Resume"));
  else if (s.exists)
    buttons.append(el("button", {onclick: () => act("/api/schedule", {action: "disable"}, "Schedule paused")}, "Pause"));
  if (s.state === "Running")
    buttons.append(el("button", {class: "danger", onclick: () => act("/api/schedule", {action: "stop"}, "Run stopped")}, "Stop run"));
  box.append(buttons);
}

function renderStreamers() {
  const box = document.getElementById("streamers-body");
  box.replaceChildren();
  if (!state.streamers.length) { box.append(el("p", {class: "muted"}, "No streamers yet.")); return; }
  const tbody = el("tbody");
  for (const s of state.streamers) {
    tbody.append(el("tr", {},
      el("td", {}, el("strong", {}, s.login)),
      el("td", {class: "muted"}, s.permission),
      el("td", {}, el("button", {class: "danger", onclick: () => {
        if (confirm("Remove " + s.login + "?")) act("/api/streamers/remove", {login: s.login}, s.login + " removed");
      }}, "Remove"))));
  }
  box.append(el("div", {class: "wrap"}, el("table", {}, el("thead", {}, el("tr", {}, el("th", {}, "Twitch name"), el("th", {}, "Permission"), el("th"))), tbody)));
}

function fieldInput(f, value) {
  if (f.kind === "bool") return el("input", {type: "checkbox", "data-key": f.key, ...(value ? {checked: ""} : {})});
  if (f.kind === "int") return el("input", {type: "number", "data-key": f.key, value: value ?? ""});
  if (f.kind === "str") return el("input", {type: "text", "data-key": f.key, value: value ?? ""});
  if (f.kind === "enum") {
    const s = el("select", {"data-key": f.key});
    for (const o of f.options) s.append(el("option", {value: o, ...(o === value ? {selected: ""} : {})}, o));
    return s;
  }
  if (f.kind === "subset") {
    const wrap = el("span", {class: "checks", "data-key": f.key, "data-kind": "subset"});
    for (const o of f.options)
      wrap.append(el("label", {}, el("input", {type: "checkbox", value: o, ...((value || []).includes(o) ? {checked: ""} : {})}), " " + o));
    return wrap;
  }
}
function readField(node) {
  if (node.dataset.kind === "subset") return [...node.querySelectorAll("input:checked")].map(i => i.value);
  if (node.type === "checkbox") return node.checked;
  if (node.type === "number") return node.value === "" ? null : Number(node.value);
  return node.value;
}
function renderGroups() {
  const holder = document.getElementById("groups");
  holder.replaceChildren();
  const groups = {};
  for (const f of state.fields) (groups[f.group] ||= []).push(f);
  for (const [name, fields] of Object.entries(groups)) {
    const sec = el("section", {}, el("h2", {}, name));
    for (const f of fields) {
      const id = "f-" + f.key.replaceAll(".", "-");
      const input = fieldInput(f, state.values[f.key]); input.id = id;
      sec.append(el("label", {class: "row", for: id}, el("span", {}, f.label), input, f.help ? el("span", {class: "help"}, f.help) : ""));
    }
    sec.append(el("div", {class: "actions"}, el("button", {class: "primary", onclick: () => {
      const changes = {};
      for (const n of sec.querySelectorAll("[data-key]")) changes[n.dataset.key] = readField(n);
      act("/api/settings", {changes}, name + " saved");
    }}, "Save " + name.toLowerCase())));
    holder.append(sec);
  }
}

function renderActivity() {
  const box = document.getElementById("history");
  box.replaceChildren();
  if (!state.history.length) box.append(el("p", {class: "muted"}, "Nothing posted yet."));
  else {
    const tbody = el("tbody");
    for (const h of state.history) {
      const ok = h.status === "posted";
      tbody.append(el("tr", {},
        el("td", {class: "muted"}, h.updated_at), el("td", {}, h.platform), el("td", {}, h.streamer),
        el("td", {}, h.title), el("td", {}, el("span", {class: "badge " + (ok ? "ok" : "bad")}, ok ? "posted" : "failed")),
        el("td", {class: "muted"}, ok ? (h.remote_id || "") : (h.error || ""))));
    }
    box.append(el("table", {}, el("thead", {}, el("tr", {}, ...["When", "Where", "Streamer", "Clip", "Result", "Details"].map(t => el("th", {}, t)))), tbody));
  }
  const log = document.getElementById("log");
  if (state.log) { log.textContent = state.log; log.className = ""; log.scrollTop = log.scrollHeight; }
}

function render() {
  const alert = document.getElementById("alert");
  alert.replaceChildren(...(state.config_error ? [el("p", {class: "alert"}, "config.yaml problem: " + state.config_error)] : []));
  renderSchedule(); renderStreamers(); renderGroups(); renderActivity();
}

document.getElementById("add-form").onsubmit = (e) => {
  e.preventDefault();
  act("/api/streamers/add", {
    login: document.getElementById("add-login").value,
    permission: document.getElementById("add-perm").value,
    hashtags: document.getElementById("add-tags").value,
  }, "Streamer added").then(ok => { if (ok) e.target.reset(); });
};

async function refreshLive() {  // schedule + activity only, so it doesn't wipe edits in progress
  try { const s = await api("/api/state"); state.schedule = s.schedule; state.history = s.history; state.log = s.log; renderSchedule(); renderActivity(); }
  catch (e) { /* dashboard stopped */ }
}
api("/api/state").then(s => { state = s; render(); }).catch(e => toast(e.message, true));
setInterval(refreshLive, 20000);
</script>
</body>
</html>
"""
