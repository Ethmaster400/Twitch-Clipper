"""Control the Windows scheduled task ("Claud daily clips") from the dashboard.

Runs the same PowerShell commands as the README: Get-/Enable-/Disable-/Start-/Stop-
ScheduledTask, and scripts/schedule_daily.ps1 to change the run times.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

TASK = "Claud daily clips"
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "schedule_daily.ps1"
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
ACTIONS = {
    "enable": f"Enable-ScheduledTask -TaskName '{TASK}' | Out-Null",
    "disable": f"Disable-ScheduledTask -TaskName '{TASK}' | Out-Null",
    "run": f"Start-ScheduledTask -TaskName '{TASK}'",
    "stop": f"Stop-ScheduledTask -TaskName '{TASK}'",
}
STATUS_SCRIPT = (
    f"$t = Get-ScheduledTask -TaskName '{TASK}' -ErrorAction SilentlyContinue; "
    "if (-not $t) { '{\"exists\": false}'; exit }; "
    f"$i = Get-ScheduledTaskInfo -TaskName '{TASK}'; "
    "[pscustomobject]@{ exists = $true; state = [string]$t.State; "
    "next = [string]$i.NextRunTime; last = [string]$i.LastRunTime; result = $i.LastTaskResult; "
    "times = @($t.Triggers | ForEach-Object { ([datetime]$_.StartBoundary).ToString('HH:mm') }) "
    "} | ConvertTo-Json -Compress"
)


def supported() -> bool:
    return os.name == "nt"


def _powershell(args: list[str], timeout: int = 60) -> str:
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", *args],
        capture_output=True, text=True, timeout=timeout,
    )
    if result.returncode != 0:
        message = (result.stderr or result.stdout).strip().splitlines()
        raise RuntimeError(message[0] if message else "PowerShell command failed")
    return result.stdout.strip()


def status() -> dict:
    if not supported():
        return {"supported": False}
    try:
        info = json.loads(_powershell(["-Command", STATUS_SCRIPT]) or '{"exists": false}')
    except Exception as e:
        return {"supported": True, "exists": False, "error": str(e)}
    return {"supported": True, **info}


def act(action: str) -> None:
    if action not in ACTIONS:
        raise ValueError(f"Unknown action {action!r}")
    if not supported():
        raise RuntimeError("The scheduler can only be controlled on Windows")
    _powershell(["-Command", ACTIONS[action]])


def set_times(times: list[str]) -> None:
    """Replace the daily run times, e.g. ["12:00", "19:00"]."""
    times = sorted({t.strip() for t in times if t and t.strip()})
    if not times or any(not TIME_RE.match(t) for t in times):
        raise ValueError("Times must look like 07:30 or 19:00 (24-hour clock)")
    if len(times) > 12:
        raise ValueError("At most 12 runs a day")
    if not supported():
        raise RuntimeError("The scheduler can only be controlled on Windows")
    was_paused = status().get("state") == "Disabled"
    _powershell(["-ExecutionPolicy", "Bypass", "-File", str(SCRIPT), "-At", ",".join(times)], timeout=120)
    if was_paused:  # re-registering the task turns it on; keep it paused like before
        act("disable")
