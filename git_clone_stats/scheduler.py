#!/usr/bin/env python3
"""
Minimal native OS scheduler integration (macOS launchd, Linux systemd/cron).

Runs `git-clone-stats sync` on a schedule without keeping any web server running.
"""

import os
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import default_state_dir, find_env_file, parse_sync_interval, resolve_database_path

LAUNCHD_LABEL = "com.git-clone-stats.sync"
DEFAULT_CALENDAR_TIMES = ["09:00", "21:00"]


def parse_clock_time(value: str) -> Tuple[int, int]:
    """Parse HH:MM (24-hour) into (hour, minute)."""
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", value.strip())
    if not match:
        raise ValueError(f"Invalid time '{value}'. Expected HH:MM (24-hour), e.g. 09:00 or 21:30.")
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Time out of range: '{value}'. Hour must be 0-23, minute 0-59.")
    return hour, minute


def launchd_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"


def systemd_unit_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "systemd" / "user"


def sync_log_path() -> Path:
    return default_state_dir() / "sync.log"


def build_sync_command(
    db_path: str,
    env_file: Optional[str] = None,
    python_executable: Optional[str] = None,
) -> List[str]:
    """Build an absolute, PATH-independent command to run headless sync."""
    exe = python_executable or sys.executable
    abs_db = str(Path(db_path).expanduser().resolve())
    cmd = [exe, "-m", "git_clone_stats.cli", "sync", "--db", abs_db]
    if env_file:
        cmd.extend(["--env-file", str(Path(env_file).expanduser().resolve())])
    return cmd


def build_launchd_plist(
    db_path: str,
    env_file: Optional[str] = None,
    at_times: Optional[List[str]] = None,
    interval: Optional[str] = None,
    log_path: Optional[Path] = None,
    python_executable: Optional[str] = None,
) -> Dict[str, Any]:
    """Construct the launchd LaunchAgent dictionary."""
    abs_db = Path(db_path).expanduser().resolve()
    resolved_log = str((log_path or sync_log_path()).expanduser())
    program_args = build_sync_command(
        str(abs_db), env_file=env_file, python_executable=python_executable
    )

    plist: Dict[str, Any] = {
        "Label": LAUNCHD_LABEL,
        "ProgramArguments": program_args,
        "WorkingDirectory": str(abs_db.parent),
        "StandardOutPath": resolved_log,
        "StandardErrorPath": resolved_log,
        "RunAtLoad": False,
        "ProcessType": "Background",
        "EnvironmentVariables": {
            "PYTHONUNBUFFERED": "1",
            "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
        },
    }

    if interval:
        plist["StartInterval"] = parse_sync_interval(interval)
    else:
        times = at_times or DEFAULT_CALENDAR_TIMES
        parsed = [parse_clock_time(t) for t in times]
        if len(parsed) == 1:
            plist["StartCalendarInterval"] = {"Hour": parsed[0][0], "Minute": parsed[0][1]}
        else:
            plist["StartCalendarInterval"] = [
                {"Hour": h, "Minute": m} for h, m in parsed
            ]

    return plist


def render_launchd_plist_xml(plist_dict: Dict[str, Any]) -> str:
    return plistlib.dumps(plist_dict, fmt=plistlib.FMT_XML).decode("utf-8")


def build_systemd_units(
    db_path: str,
    env_file: Optional[str] = None,
    at_times: Optional[List[str]] = None,
    interval: Optional[str] = None,
    python_executable: Optional[str] = None,
) -> Tuple[str, str]:
    """Return (service_unit, timer_unit) contents for Linux systemd user timers."""
    abs_db = Path(db_path).expanduser().resolve()
    cmd = build_sync_command(str(abs_db), env_file=env_file, python_executable=python_executable)
    exec_start = " ".join(f'"{part}"' if " " in part else part for part in cmd)

    service = (
        "[Unit]\n"
        "Description=Sync GitHub repository traffic statistics (git-clone-stats)\n"
        "After=network-online.target\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"WorkingDirectory={abs_db.parent}\n"
        f"ExecStart={exec_start}\n"
    )

    if interval:
        seconds = parse_sync_interval(interval)
        schedule_lines = f"OnUnitActiveSec={seconds}s\nOnBootSec=5m\n"
    else:
        times = at_times or DEFAULT_CALENDAR_TIMES
        parsed = [parse_clock_time(t) for t in times]
        schedule_lines = "".join(f"OnCalendar=*-*-* {h:02d}:{m:02d}:00\n" for h, m in parsed)

    timer = (
        "[Unit]\n"
        "Description=Scheduled GitHub traffic sync for git-clone-stats\n\n"
        "[Timer]\n"
        f"{schedule_lines}"
        "Persistent=true\n\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )
    return service, timer


def build_cron_line(
    db_path: str,
    env_file: Optional[str] = None,
    at_times: Optional[List[str]] = None,
    log_path: Optional[Path] = None,
    python_executable: Optional[str] = None,
) -> str:
    """Build a crontab line fallback for Unix systems without launchd/systemd."""
    times = at_times or DEFAULT_CALENDAR_TIMES
    parsed = [parse_clock_time(t) for t in times]
    hours = ",".join(str(h) for h, _ in parsed)
    minute = parsed[0][1]
    cmd = " ".join(
        build_sync_command(db_path, env_file=env_file, python_executable=python_executable)
    )
    resolved_log = str((log_path or sync_log_path()).expanduser())
    return f"{minute} {hours} * * * {cmd} >> {resolved_log} 2>&1"


def install_schedule(
    db_path: Optional[str] = None,
    env_file: Optional[str] = None,
    at_times: Optional[List[str]] = None,
    interval: Optional[str] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Install a headless OS-level background schedule."""
    resolved_db = str(Path(resolve_database_path(db_path)).expanduser().resolve())
    found_env = find_env_file(env_file)
    resolved_env = str(found_env) if found_env else (
        str(Path(env_file).expanduser().resolve()) if env_file else None
    )

    if sys.platform == "darwin":
        plist_dict = build_launchd_plist(
            db_path=resolved_db,
            env_file=resolved_env,
            at_times=at_times,
            interval=interval,
        )
        xml_content = render_launchd_plist_xml(plist_dict)
        plist_file = launchd_plist_path()
        log_file = sync_log_path()

        if dry_run:
            return {
                "platform": "darwin",
                "dry_run": True,
                "plist_path": str(plist_file),
                "log_path": str(log_file),
                "db_path": resolved_db,
                "env_file": resolved_env,
                "content": xml_content,
            }

        plist_file.parent.mkdir(parents=True, exist_ok=True)
        log_file.parent.mkdir(parents=True, exist_ok=True)
        plist_file.write_text(xml_content, encoding="utf-8")

        uid = os.getuid()
        domain = f"gui/{uid}"
        subprocess.run(
            ["launchctl", "bootout", domain, str(plist_file)],
            capture_output=True,
            text=True,
            check=False,
        )
        bootstrap = subprocess.run(
            ["launchctl", "bootstrap", domain, str(plist_file)],
            capture_output=True,
            text=True,
            check=False,
        )
        if bootstrap.returncode != 0:
            # Fallback for older macOS or non-GUI contexts
            load = subprocess.run(
                ["launchctl", "load", "-w", str(plist_file)],
                capture_output=True,
                text=True,
                check=False,
            )
            if load.returncode != 0:
                err = (bootstrap.stderr or load.stderr or "launchctl failed").strip()
                raise RuntimeError(f"Wrote {plist_file}, but launchctl failed: {err}")

        return {
            "platform": "darwin",
            "dry_run": False,
            "installed": True,
            "label": LAUNCHD_LABEL,
            "plist_path": str(plist_file),
            "log_path": str(log_file),
            "db_path": resolved_db,
            "env_file": resolved_env,
        }

    if sys.platform.startswith("linux"):
        service_str, timer_str = build_systemd_units(
            db_path=resolved_db,
            env_file=resolved_env,
            at_times=at_times,
            interval=interval,
        )
        unit_dir = systemd_unit_dir()
        service_path = unit_dir / "git-clone-stats-sync.service"
        timer_path = unit_dir / "git-clone-stats-sync.timer"

        if dry_run:
            return {
                "platform": "linux",
                "dry_run": True,
                "service_path": str(service_path),
                "timer_path": str(timer_path),
                "content": f"# {service_path}\n{service_str}\n# {timer_path}\n{timer_str}",
                "cron_fallback": build_cron_line(
                    resolved_db, env_file=resolved_env, at_times=at_times
                ),
            }

        if shutil.which("systemctl"):
            unit_dir.mkdir(parents=True, exist_ok=True)
            service_path.write_text(service_str, encoding="utf-8")
            timer_path.write_text(timer_str, encoding="utf-8")
            subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
            subprocess.run(
                ["systemctl", "--user", "enable", "--now", "git-clone-stats-sync.timer"],
                check=True,
            )
            return {
                "platform": "linux",
                "installed": True,
                "backend": "systemd",
                "service_path": str(service_path),
                "timer_path": str(timer_path),
                "db_path": resolved_db,
                "env_file": resolved_env,
            }

        return {
            "platform": "linux",
            "installed": False,
            "backend": "cron",
            "cron_line": build_cron_line(resolved_db, env_file=resolved_env, at_times=at_times),
        }

    raise RuntimeError(
        f"Automatic scheduler installation is not supported on {sys.platform}. "
        "Run `git-clone-stats sync` from your OS task scheduler or GitHub Actions."
    )


def uninstall_schedule() -> Dict[str, Any]:
    """Remove the installed OS background schedule."""
    if sys.platform == "darwin":
        plist_file = launchd_plist_path()
        uid = os.getuid()
        subprocess.run(
            ["launchctl", "bootout", f"gui/{uid}", str(plist_file)],
            capture_output=True,
            text=True,
            check=False,
        )
        existed = plist_file.exists()
        if existed:
            plist_file.unlink()
        return {"platform": "darwin", "removed": existed, "plist_path": str(plist_file)}

    if sys.platform.startswith("linux"):
        unit_dir = systemd_unit_dir()
        service_path = unit_dir / "git-clone-stats-sync.service"
        timer_path = unit_dir / "git-clone-stats-sync.timer"
        if shutil.which("systemctl"):
            subprocess.run(
                ["systemctl", "--user", "disable", "--now", "git-clone-stats-sync.timer"],
                capture_output=True,
                check=False,
            )
        removed = False
        for p in (service_path, timer_path):
            if p.exists():
                p.unlink()
                removed = True
        if shutil.which("systemctl"):
            subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, check=False)
        return {"platform": "linux", "removed": removed}

    return {"platform": sys.platform, "removed": False}


def schedule_status() -> Dict[str, Any]:
    """Inspect whether the background schedule is installed and loaded."""
    log_file = sync_log_path()
    if sys.platform == "darwin":
        plist_file = launchd_plist_path()
        info: Dict[str, Any] = {
            "platform": "darwin",
            "label": LAUNCHD_LABEL,
            "plist_path": str(plist_file),
            "installed": plist_file.exists(),
            "loaded": False,
            "log_path": str(log_file),
            "log_exists": log_file.exists(),
        }
        if plist_file.exists():
            try:
                data = plistlib.loads(plist_file.read_bytes())
                info["program_arguments"] = data.get("ProgramArguments", [])
                info["start_calendar_interval"] = data.get("StartCalendarInterval")
                info["start_interval"] = data.get("StartInterval")
            except Exception as exc:
                info["plist_error"] = str(exc)

        proc = subprocess.run(
            ["launchctl", "list", LAUNCHD_LABEL],
            capture_output=True,
            text=True,
            check=False,
        )
        info["loaded"] = proc.returncode == 0
        return info

    if sys.platform.startswith("linux"):
        timer_path = systemd_unit_dir() / "git-clone-stats-sync.timer"
        active = False
        if shutil.which("systemctl"):
            proc = subprocess.run(
                ["systemctl", "--user", "is-active", "git-clone-stats-sync.timer"],
                capture_output=True,
                text=True,
                check=False,
            )
            active = proc.returncode == 0
        return {
            "platform": "linux",
            "installed": timer_path.exists(),
            "loaded": active,
            "timer_path": str(timer_path),
            "log_path": str(log_file),
        }

    return {"platform": sys.platform, "installed": False, "loaded": False}


def read_schedule_logs(lines: int = 50) -> str:
    """Return the last N lines of the scheduled sync log."""
    log_file = sync_log_path()
    if not log_file.exists():
        return ""
    all_lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(all_lines[-lines:])
