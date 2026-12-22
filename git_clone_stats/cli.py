#!/usr/bin/env python3
"""
Command-line interface for git-clone-stats.
"""

import argparse
import json
import logging
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any, List, Optional

from .app import run_sync_detailed
from .config import (
    find_gh_binary,
    load_env,
    parse_sync_interval,
    resolve_database_path,
    resolve_github_token,
    resolve_github_username,
)
from .db_factory import get_database_manager
from .scheduler import (
    install_schedule,
    read_schedule_logs,
    schedule_status,
    uninstall_schedule,
)
from .server_db_adapter import get_database_adapter


def _add_common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--db",
        dest="db_path",
        default=None,
        help="Path to SQLite database (defaults to DATABASE_PATH or ./github_stats.db)",
    )
    parser.add_argument(
        "--env-file",
        dest="env_file",
        default=None,
        help="Path to .env file (auto-discovers ./.env and ~/.config/git-clone-stats/.env)",
    )
    parser.add_argument("--quiet", action="store_true", help="Suppress non-error log output")
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging")


def create_parser() -> argparse.ArgumentParser:
    """Create the argument parser for the CLI."""
    parser = argparse.ArgumentParser(
        prog="git-clone-stats",
        description="GitHub repository traffic & clone statistics tracker",
    )
    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # sync
    sync_parser = subparsers.add_parser("sync", help="Synchronize traffic statistics from GitHub")
    _add_common_args(sync_parser)
    sync_parser.add_argument("--json", action="store_true", dest="as_json", help="Output JSON")

    # server
    server_parser = subparsers.add_parser("server", help="Start the web dashboard server")
    _add_common_args(server_parser)
    server_parser.add_argument(
        "--port", type=int, default=8000, help="Port to run the server on (default: 8000)"
    )
    server_parser.add_argument(
        "--no-sync",
        action="store_true",
        help="Disable in-process background sync (recommended when using `schedule`)",
    )
    server_parser.add_argument(
        "--sync-interval",
        default=None,
        help="Background sync interval (e.g. daily, 12h, weekly, or seconds)",
    )

    # status / stats
    status_parser = subparsers.add_parser(
        "status",
        aliases=["stats"],
        help="Show summary statistics and sync health in the terminal",
    )
    _add_common_args(status_parser)
    status_parser.add_argument("--json", action="store_true", dest="as_json", help="Output JSON")

    # repos
    repos_parser = subparsers.add_parser("repos", help="Manage tracked repositories")
    repos_sub = repos_parser.add_subparsers(dest="repos_action", help="Repository actions")

    repos_list = repos_sub.add_parser("list", help="List actively tracked repositories")
    _add_common_args(repos_list)

    repos_add = repos_sub.add_parser("add", help="Add a repository to tracking")
    _add_common_args(repos_add)
    repos_add.add_argument("repo_name", help="Repository name (e.g. my-repo or owner/repo)")
    repos_add.add_argument(
        "--org",
        action="store_true",
        help="Mark as an organization repository (uses GITHUB_ORG)",
    )

    repos_remove = repos_sub.add_parser("remove", help="Stop tracking a repository")
    _add_common_args(repos_remove)
    repos_remove.add_argument("repo_name", help="Repository name to stop tracking")

    # schedule
    sched_parser = subparsers.add_parser(
        "schedule",
        help="Manage headless OS background syncing (macOS launchd / Linux systemd)",
    )
    sched_sub = sched_parser.add_subparsers(dest="schedule_action", help="Schedule actions")

    sched_install = sched_sub.add_parser("install", help="Install background sync schedule")
    _add_common_args(sched_install)
    sched_install.add_argument(
        "--at",
        action="append",
        dest="at_times",
        metavar="HH:MM",
        help="Run daily at HH:MM (24h, repeatable; default: 09:00 and 21:00)",
    )
    sched_install.add_argument(
        "--interval",
        default=None,
        help="Run every interval instead of fixed times (e.g. 12h, 6h, daily)",
    )
    sched_install.add_argument(
        "--dry-run",
        action="store_true",
        help="Print generated scheduler config without installing it",
    )

    sched_uninstall = sched_sub.add_parser("uninstall", help="Remove background sync schedule")
    _add_common_args(sched_uninstall)

    sched_status = sched_sub.add_parser("status", help="Show background schedule and repo health")
    _add_common_args(sched_status)

    sched_logs = sched_sub.add_parser("logs", help="Show recent background sync logs")
    _add_common_args(sched_logs)
    sched_logs.add_argument(
        "-n", "--lines", type=int, default=50, help="Number of log lines to display (default: 50)"
    )

    sched_run = sched_sub.add_parser("run-now", help="Run a headless sync immediately")
    _add_common_args(sched_run)

    # auth
    auth_parser = subparsers.add_parser(
        "auth",
        help="Authenticate with GitHub via OAuth (`gh` CLI keyring) and check auth status",
    )
    auth_sub = auth_parser.add_subparsers(dest="auth_action", help="Auth actions")

    auth_login = auth_sub.add_parser(
        "login", help="Run interactive GitHub OAuth login via `gh` CLI (stores token in OS keyring)"
    )
    _add_common_args(auth_login)

    auth_status = auth_sub.add_parser(
        "status", help="Show active GitHub authentication source and verify token"
    )
    _add_common_args(auth_status)

    # export / import
    export_parser = subparsers.add_parser("export", help="Export database to JSON")
    _add_common_args(export_parser)
    export_parser.add_argument(
        "-o", "--output", default=None, help="Output file path (prints to stdout if omitted)"
    )

    import_parser = subparsers.add_parser("import", help="Import database from JSON")
    _add_common_args(import_parser)
    import_parser.add_argument("input_file", help="Path to JSON backup file")
    import_parser.add_argument(
        "--replace",
        action="store_true",
        help="Replace all existing data instead of merging",
    )

    return parser


def _configure_logging(quiet: bool = False, verbose: bool = False) -> None:
    if verbose:
        level = logging.DEBUG
    elif quiet:
        level = logging.ERROR
    else:
        level = logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s - %(levelname)s - %(message)s",
        force=True,
    )


def _format_table(headers: List[str], rows: List[List[str]]) -> str:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))
    sep = "  "
    lines = [
        sep.join(h.ljust(widths[i]) for i, h in enumerate(headers)),
        sep.join("-" * widths[i] for i in range(len(headers))),
    ]
    for row in rows:
        lines.append(sep.join(cell.ljust(widths[i]) for i, cell in enumerate(row)))
    return "\n".join(lines)


def _cmd_sync(args: argparse.Namespace) -> int:
    _configure_logging(quiet=args.quiet or args.as_json, verbose=args.verbose)
    success, message, results = run_sync_detailed(
        db_path=args.db_path,
        env_file=args.env_file,
        quiet=args.quiet or args.as_json,
    )
    if args.as_json:
        print(
            json.dumps(
                {
                    "success": success,
                    "message": message,
                    "results": [asdict(r) for r in results],
                },
                indent=2,
            )
        )
    elif not args.quiet:
        if results:
            rows = [
                [
                    r.repo,
                    "OK" if r.success else f"ERR: {r.error}",
                    str(r.clones_updated),
                    str(r.views_updated),
                    str(r.stars if r.stars is not None else "-"),
                    str(r.forks if r.forks is not None else "-"),
                ]
                for r in results
            ]
            print(_format_table(["Repo", "Status", "Clones", "Views", "Stars", "Forks"], rows))
        print(message)
    return 0 if success else 1


def _cmd_status(args: argparse.Namespace) -> int:
    _configure_logging(quiet=True, verbose=args.verbose)
    load_env(env_file=args.env_file)
    db_path = resolve_database_path(args.db_path)
    db_manager = get_database_manager(db_path=db_path)
    with db_manager:
        db_manager.setup_database()
        adapter = get_database_adapter(db_manager)
        summary = adapter.get_all_repos_summary()

    if args.as_json:
        print(json.dumps({"db_path": db_path, "repositories": summary}, indent=2))
        return 0

    if not summary:
        print(f"No tracked repositories found in {db_path}.")
        print("Add one with: git-clone-stats repos add <repo-name>")
        return 0

    rows = []
    stale_count = 0
    for item in summary:
        last_sync = (item["last_updated"] or "never")[:16].replace("T", " ")
        health = "OK"
        if item.get("last_sync_error"):
            health = "ERROR"
        elif item.get("stale"):
            health = "STALE"
            stale_count += 1
        rows.append(
            [
                item["repo"],
                item.get("owner_type", "user"),
                f"{item['total_clones']:,}",
                f"{item['last_14_days_clones']:,}",
                f"{item['total_views']:,}",
                f"{item['star_count']:,}",
                f"{item['forks_count']:,}",
                last_sync,
                health,
            ]
        )

    print(_format_table(
        ["Repo", "Owner", "Clones", "14d Clones", "Views", "Stars", "Forks", "Last Sync (UTC)", "Health"],
        rows,
    ))
    if stale_count:
        print(
            f"\nWarning: {stale_count} repository(ies) are >7 days stale. "
            "Run `git-clone-stats sync` or `git-clone-stats schedule install`."
        )
    return 0


def _cmd_repos(args: argparse.Namespace) -> int:
    _configure_logging(quiet=args.quiet, verbose=args.verbose)
    load_env(env_file=args.env_file)
    db_path = resolve_database_path(args.db_path)
    db_manager = get_database_manager(db_path=db_path)

    with db_manager:
        db_manager.setup_database()
        if args.repos_action == "list":
            repos = db_manager.get_tracked_repos()
            if not repos:
                print("No tracked repositories.")
                return 0
            rows = [
                [
                    r["repo_name"],
                    r["owner_type"],
                    (r.get("last_sync") or "never")[:19].replace("T", " "),
                    r.get("last_sync_error") or "",
                ]
                for r in repos
            ]
            print(_format_table(["Repository", "Owner", "Last Sync (UTC)", "Last Error"], rows))
            return 0
        if args.repos_action == "add":
            owner_type = "org" if args.org else "user"
            ok = db_manager.add_tracked_repo(args.repo_name.strip(), owner_type=owner_type)
            if ok:
                print(f"Added {args.repo_name} ({owner_type}) to {db_path}")
                return 0
            return 1
        if args.repos_action == "remove":
            ok = db_manager.remove_tracked_repo(args.repo_name.strip())
            if ok:
                print(f"Stopped tracking {args.repo_name} (historical data preserved)")
                return 0
            return 1
    return 1


def _cmd_schedule(args: argparse.Namespace) -> int:
    _configure_logging(quiet=getattr(args, "quiet", False), verbose=getattr(args, "verbose", False))
    action = args.schedule_action

    if action == "install":
        info = install_schedule(
            db_path=args.db_path,
            env_file=args.env_file,
            at_times=args.at_times,
            interval=args.interval,
            dry_run=args.dry_run,
        )
        if args.dry_run:
            print(info["content"])
            return 0
        if info.get("installed"):
            print(f"Installed headless background sync ({info['platform']}).")
            if info.get("plist_path"):
                print(f"  Plist: {info['plist_path']}")
            if info.get("timer_path"):
                print(f"  Timer: {info['timer_path']}")
            print(f"  DB:    {info['db_path']}")
            if info.get("env_file"):
                print(f"  Env:   {info['env_file']}")
            if info.get("log_path"):
                print(f"  Logs:  {info['log_path']}")
            return 0
        if info.get("cron_line"):
            print("systemctl not found; add this line to your crontab (`crontab -e`):")
            print(f"  {info['cron_line']}")
            return 0
        return 1

    if action == "uninstall":
        info = uninstall_schedule()
        if info.get("removed"):
            print("Removed headless background sync schedule.")
        else:
            print("No installed background sync schedule found.")
        return 0

    if action == "status":
        info = schedule_status()
        print(f"Platform:  {info.get('platform')}")
        print(f"Installed: {'yes' if info.get('installed') else 'no'}")
        print(f"Loaded:    {'yes' if info.get('loaded') else 'no'}")
        if info.get("plist_path"):
            print(f"Plist:     {info['plist_path']}")
        if info.get("timer_path"):
            print(f"Timer:     {info['timer_path']}")
        if info.get("start_calendar_interval"):
            print(f"Schedule:  {info['start_calendar_interval']}")
        elif info.get("start_interval"):
            print(f"Interval:  every {info['start_interval']}s")
        if info.get("log_path"):
            print(f"Logs:      {info['log_path']}")
        return 0

    if action == "logs":
        text = read_schedule_logs(lines=args.lines)
        if text:
            print(text)
        else:
            print("No schedule log output yet.")
        return 0

    if action == "run-now":
        args.as_json = False
        return _cmd_sync(args)

    return 1


def _cmd_auth(args: argparse.Namespace) -> int:
    _configure_logging(quiet=getattr(args, "quiet", False), verbose=getattr(args, "verbose", False))
    load_env(env_file=args.env_file)

    if args.auth_action == "login":
        gh_bin = find_gh_binary()
        if not gh_bin:
            print(
                "GitHub CLI (`gh`) not found. Install it (`brew install gh`) to use OAuth keyring login, "
                "or set GITHUB_TOKEN / GITHUB_CLIENT_ID + GITHUB_CLIENT_SECRET in .env.",
                file=sys.stderr,
            )
            return 1
        print("Starting GitHub OAuth login via `gh` CLI (scopes: repo, read:org)...")
        proc = subprocess.run(
            [gh_bin, "auth", "login", "--web", "--git-protocol", "https", "--scopes", "repo,read:org"],
            check=False,
        )
        if proc.returncode == 0:
            print(
                "OAuth login succeeded! Remove any stale GITHUB_TOKEN from .env "
                "(or set GITHUB_TOKEN=gh) to use your Keychain OAuth token automatically."
            )
        return proc.returncode

    if args.auth_action == "status":
        token, token_src = resolve_github_token()
        username, user_src = resolve_github_username()
        print(f"Token source:    {token_src}")
        print(f"Username:        {username or '(not set)'} ({user_src})")
        if not token:
            print("Authenticated:   no")
            return 1
        try:
            import requests

            resp = requests.get(
                "https://api.github.com/user",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/vnd.github.v3+json",
                },
                timeout=10,
            )
            if resp.status_code == 200:
                login = resp.json().get("login")
                scopes = resp.headers.get("X-OAuth-Scopes", "")
                print(f"Authenticated:   yes (as {login})")
                if scopes:
                    print(f"Token scopes:    {scopes}")
                return 0
            print(f"Authenticated:   no (GitHub API returned HTTP {resp.status_code})")
            return 1
        except Exception as exc:
            print(f"Token check failed: {exc}", file=sys.stderr)
            return 1

    return 1


def _cmd_export(args: argparse.Namespace) -> int:
    _configure_logging(quiet=True, verbose=args.verbose)
    load_env(env_file=args.env_file)
    db_path = resolve_database_path(args.db_path)
    db_manager = get_database_manager(db_path=db_path)
    with db_manager:
        db_manager.setup_database()
        data = db_manager.export_database()
    serialized = json.dumps(data, indent=2)
    if args.output:
        Path(args.output).write_text(serialized, encoding="utf-8")
        print(f"Exported database to {args.output}")
    else:
        print(serialized)
    return 0


def _cmd_import(args: argparse.Namespace) -> int:
    _configure_logging(quiet=args.quiet, verbose=args.verbose)
    load_env(env_file=args.env_file)
    db_path = resolve_database_path(args.db_path)
    raw = json.loads(Path(args.input_file).read_text(encoding="utf-8"))
    payload = raw["export"] if isinstance(raw, dict) and "export" in raw else raw

    db_manager = get_database_manager(db_path=db_path)
    with db_manager:
        db_manager.setup_database()
        ok = db_manager.import_database(payload, replace_existing=args.replace)
    if ok:
        print(f"Imported data from {args.input_file} into {db_path}")
        return 0
    return 1


def main(argv: Optional[List[str]] = None) -> int:
    """Main CLI entry point."""
    parser = create_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "sync":
            return _cmd_sync(args)
        if args.command in ("status", "stats"):
            return _cmd_status(args)
        if args.command == "repos":
            if not args.repos_action:
                parser.parse_args(["repos", "--help"])
                return 1
            return _cmd_repos(args)
        if args.command == "schedule":
            if not args.schedule_action:
                parser.parse_args(["schedule", "--help"])
                return 1
            return _cmd_schedule(args)
        if args.command == "auth":
            if not args.auth_action:
                parser.parse_args(["auth", "--help"])
                return 1
            return _cmd_auth(args)
        if args.command == "export":
            return _cmd_export(args)
        if args.command == "import":
            return _cmd_import(args)
        if args.command == "server":
            from .server import run_server

            interval_sec = (
                parse_sync_interval(args.sync_interval) if args.sync_interval else None
            )
            run_server(
                port=args.port,
                enable_background_sync=not args.no_sync,
                sync_interval=interval_sec,
                db_path=args.db_path,
                env_file=args.env_file,
            )
            return 0
        parser.print_help()
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted by user")
        return 130
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
