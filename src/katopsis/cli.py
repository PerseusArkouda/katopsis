from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from katopsis import __version__
from katopsis.budget import DEFAULT_BUDGET_TOKENS, estimate_tokens
from katopsis.engine import ScanConfig, scan_codebase
from katopsis.renderer import render_json, render_markdown


def _add_common_scan_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("path", nargs="?", default=".", help="Target repository directory (default: .)")
    parser.add_argument(
        "--budget",
        type=int,
        default=None,
        help="Target token budget for adaptive compression (default: 10000, or 4500 with --focus)",
    )
    parser.add_argument(
        "--ignore",
        action="append",
        default=[],
        help="Additional glob pattern to ignore (repeatable)",
    )
    parser.add_argument(
        "--no-git",
        action="store_true",
        help="Skip git status, commit history, and churn collection",
    )
    parser.add_argument(
        "--lang",
        default="",
        help="Preferred AI response language code or name (e.g. el, de, es)",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Bypass the incremental extraction cache and re-parse all files",
    )
    parser.add_argument(
        "--focus",
        default="",
        help="Slice map to files/symbols/routes matching query (comma-separated)",
    )
    parser.add_argument(
        "--hops",
        type=int,
        default=1,
        help="Dependency neighborhood depth for --focus (default: 1)",
    )


def _resolve_relative_output(root: Path, output: str) -> str:
    """Return normalized POSIX path relative to root if output falls inside root."""
    if not output:
        return ""
    out_path = Path(output)
    if not out_path.is_absolute():
        out_path = root / out_path
    try:
        return out_path.resolve().relative_to(root.resolve()).as_posix().lstrip("./")
    except ValueError:
        return ""


def _cmd_scan(args: argparse.Namespace) -> int:
    root = Path(args.path).resolve()
    if args.workspaces:
        from katopsis.workspaces import scan_workspaces

        res = scan_workspaces(
            root,
            budget_tokens=args.budget if args.budget is not None else DEFAULT_BUDGET_TOKENS,
            include_git=not args.no_git,
            lang=args.lang,
            extra_ignores=set(args.ignore),
            use_cache=not args.no_cache,
            write_files=not args.stdout,
        )
        if args.stdout:
            sys.stdout.write(res["root_markdown"])
            return 0
        print(
            f"Generated {res['root_map']} + {len(res['workspaces'])} workspace micro-map(s)"
        )
        for ws in res["workspaces"]:
            print(f"  - {ws['map_path']} ({ws['files']} files, {ws['loc']:,} LOC, ~{ws['tokens']:,} tokens)")
        return 0

    out_rel = _resolve_relative_output(root, args.output) if (args.output and not args.stdout) else ""
    config = ScanConfig(
        root=root,
        budget_tokens=args.budget,
        extra_ignores=set(args.ignore),
        include_git=not args.no_git,
        lang=args.lang,
        use_cache=not args.no_cache,
        focus=args.focus,
        focus_hops=args.hops,
        exclude_rel_paths={out_rel} if out_rel else set(),
    )
    cmap = scan_codebase(config)
    content = render_json(cmap) if args.format == "json" else render_markdown(cmap)

    if args.stdout or (args.format == "json" and not args.output):
        sys.stdout.write(content)
        return 0

    out_path = Path(args.output or "AI_CODEBASE_MAP.md")
    if not out_path.is_absolute():
        out_path = root / out_path
    out_path.write_text(content, encoding="utf-8", newline="\n")

    tokens = estimate_tokens(content)
    print(
        f"Generated {out_path} "
        f"({cmap.total_files} files, {cmap.total_loc:,} LOC, tier={cmap.detail_tier}, ~{tokens:,} tokens)"
    )
    if (
        not args.focus
        and (cmap.detail_tier == "hierarchical" or cmap.total_files >= 1000)
        and sys.stderr.isatty()
    ):
        print(
            "Tip: Large repo detected; for targeted agent tasks prefer "
            "'katopsis scan . --focus <term> --stdout' (or '--workspaces' for monorepos).",
            file=sys.stderr,
        )
    return 0


def _fast_stale_check(root: Path, map_path: Path) -> tuple[bool, str] | None:
    """Fast stale check comparing embedded Git HEAD SHA and working tree status."""
    import subprocess

    from katopsis.git_info import is_excluded_status_line
    from katopsis.renderer import parse_git_header

    out_rel = _resolve_relative_output(root, str(map_path))
    excluded_paths = {out_rel} if out_rel else None

    actual = map_path.read_text(encoding="utf-8", errors="replace")
    parsed = parse_git_header(actual)
    if parsed is None:
        return None
    embedded_sha, embedded_is_dirty = parsed

    try:
        head_proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if head_proc.returncode != 0 or not head_proc.stdout.strip():
            return None
        live_sha = head_proc.stdout.strip()

        status_proc = subprocess.run(
            ["git", "status", "--short", "--untracked-files=normal"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    if live_sha != embedded_sha:
        return (
            False,
            f"STALE: HEAD moved from {embedded_sha} to {live_sha}. Run 'katopsis scan' to update {map_path}.",
        )

    changes = [
        line.rstrip()
        for line in (status_proc.stdout or "").splitlines()
        if line.strip() and not is_excluded_status_line(line.rstrip(), excluded_paths, root=root)
    ]
    if changes:
        return (
            False,
            (
                f"STALE: working tree has {len(changes)} uncommitted change(s) since {embedded_sha}. "
                f"Run 'katopsis scan' to update {map_path}."
            ),
        )

    if embedded_is_dirty:
        return (
            False,
            (
                f"STALE: map was generated from a dirty working tree (base {embedded_sha}), "
                f"but working tree is now clean. Run 'katopsis scan' to update {map_path}."
            ),
        )

    return True, f"OK (fast): {map_path} matches HEAD {live_sha} and working tree is clean."


def _cmd_check(args: argparse.Namespace) -> int:
    root = Path(args.path).resolve()
    out_path = Path(args.output)
    if not out_path.is_absolute():
        out_path = root / out_path

    if not out_path.is_file():
        print(f"DRIFT: {out_path} does not exist. Run 'katopsis scan' to generate it.", file=sys.stderr)
        return 1

    if args.fast and not args.no_git:
        fast_res = _fast_stale_check(root, out_path)
        if fast_res is not None:
            ok, msg = fast_res
            stream = sys.stdout if ok else sys.stderr
            print(msg, file=stream)
            return 0 if ok else 1

    out_rel = _resolve_relative_output(root, args.output)
    config = ScanConfig(
        root=root,
        budget_tokens=args.budget,
        extra_ignores=set(args.ignore),
        include_git=not args.no_git,
        lang=args.lang,
        use_cache=not args.no_cache,
        focus=args.focus,
        focus_hops=args.hops,
        exclude_rel_paths={out_rel} if out_rel else set(),
    )
    cmap = scan_codebase(config)
    expected = render_markdown(cmap)
    actual = out_path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")

    if actual != expected:
        print(f"DRIFT: {out_path} is out of date. Run 'katopsis scan' to update it.", file=sys.stderr)
        return 1

    print(f"OK: {out_path} is up to date.")
    return 0


def _cmd_ui(args: argparse.Namespace) -> int:
    try:
        from katopsis.ui.server import run_ui
    except ImportError:
        print("UI module is not installed yet.", file=sys.stderr)
        return 1

    host = "0.0.0.0" if (args.network_access and args.host == "127.0.0.1") else args.host
    network_access = bool(args.network_access or host in {"0.0.0.0", "::"})
    open_browser = not args.no_browser and not (network_access and not args.browser and not args.desktop)
    run_ui(
        initial_path=Path(args.path).resolve() if args.path else None,
        host=host,
        port=args.port,
        open_browser=open_browser,
        desktop=args.desktop,
        app_window=not args.browser,
        network_access=network_access,
    )
    return 0


def _cmd_update(args: argparse.Namespace) -> int:
    import urllib.error

    from katopsis.updater import DEFAULT_REPO, apply_pip_update, check_for_update

    repo = args.repo or DEFAULT_REPO
    try:
        info = check_for_update(repo=repo)
    except (urllib.error.URLError, TimeoutError, ValueError, TypeError, OSError) as exc:
        print(f"Update check failed: {exc}", file=sys.stderr)
        return 1

    if not info.update_available:
        print(f"katopsis v{info.current_version} is up to date.")
        return 0

    print(f"Update available: v{info.current_version} -> v{info.latest_version}")
    print(f"Release notes: {info.release_url}")

    if not args.apply:
        if info.is_frozen:
            print("Download the latest standalone binary from the release URL above.")
        else:
            print("Run 'katopsis update --apply' to upgrade automatically.")
        return 0

    try:
        rc = apply_pip_update(repo=repo)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if rc == 0:
        print(f"Successfully updated katopsis to v{info.latest_version}.")
    return rc


_CLI_EPILOG = """Examples:
  katopsis init .                  One-step setup: map + Git hook + agent rule
  katopsis scan .                  Generate AI_CODEBASE_MAP.md in current folder
  katopsis scan . --focus auth     Slice map to 'auth' subsystem + neighbors
  katopsis scan . --workspaces     Generate root index + per-workspace micro-maps
  katopsis scan . --lang el        Include AI response language directive (Greek)
  katopsis scan . --budget 6000    Use a custom token budget
  katopsis diff . --base main      Generate PR/diff map with blast radius
  katopsis check .                 Verify map is up to date (CI / pre-commit)
  katopsis check . --fast          Instant stale check via Git HEAD & status
  katopsis hook install .          Install pre-commit hook to keep map updated
  katopsis ui .                    Launch standalone Katopsis UI window
  katopsis ui . --browser          Launch UI in a regular browser tab
  katopsis ui --network-access     Serve UI on your local network (headless)
  katopsis update                  Opt-in check for newer GitHub releases
  katopsis help scan               Show detailed help for a specific command
"""


def _cmd_diff(args: argparse.Namespace) -> int:
    import json

    from katopsis.diff_mode import build_diff_map, render_diff_markdown

    root = Path(args.path).resolve()
    try:
        diff_cmap, meta = build_diff_map(
            root,
            base=args.base,
            hops=args.hops,
            budget_tokens=args.budget,
            lang=args.lang,
            extra_ignores=set(args.ignore),
            use_cache=not args.no_cache,
        )
    except (FileNotFoundError, RuntimeError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.format == "json":
        content = json.dumps({"diff": meta, "map": diff_cmap.to_dict()}, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    else:
        content = render_diff_markdown(diff_cmap, meta)

    if args.output:
        out_path = Path(args.output)
        if not out_path.is_absolute():
            out_path = root / out_path
        out_path.write_text(content, encoding="utf-8", newline="\n")
        print(
            f"Generated {out_path} "
            f"({len(meta['changed_files'])} changed, {len(meta['upstream_blast_radius'])} impacted callers)"
        )
        return 0

    sys.stdout.write(content)
    return 0


def _cmd_init(args: argparse.Namespace) -> int:
    from katopsis.onboarding import init_project

    root = Path(args.path).resolve()
    try:
        res = init_project(
            root,
            budget_tokens=args.budget if args.budget is not None else DEFAULT_BUDGET_TOKENS,
            lang=args.lang,
            include_git=not args.no_git,
            extra_ignores=set(args.ignore),
            install_hook=not args.no_hook,
            add_agent_rule=not args.no_rule,
            executable=args.binary or None,
            use_cache=not args.no_cache,
            refresh_on_move=args.refresh_on_move,
        )
    except (FileNotFoundError, PermissionError, RuntimeError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(
        f"Map:  {res['map_path']} "
        f"({res['total_files']} files, {res['total_loc']:,} LOC, ~{res['estimated_tokens']:,} tokens)"
    )
    if res["hook_path"]:
        print(f"Hook: {res['hook_status']} ({res['hook_path']})")
    else:
        print(f"Hook: {res['hook_status']}")
    if res["rule_file"]:
        print(f"Rule: {res['rule_status']} ({res['rule_file']})")
    else:
        print(f"Rule: {res['rule_status']}")
    return 0


def _cmd_hook(args: argparse.Namespace) -> int:
    from katopsis.hooks import (
        MOVE_HOOKS,
        SUPPORTED_HOOKS,
        find_git_hooks_dir,
        get_hooks_status,
        install_hooks,
        is_map_tracked,
        uninstall_hooks,
    )

    action = args.hook_action
    target = Path(args.path).resolve()
    try:
        if action == "install":
            hook_names = SUPPORTED_HOOKS if args.refresh_on_move else ("pre-commit",)
            results = install_hooks(
                target,
                hook_names=hook_names,
                executable=args.binary or None,
                budget=args.budget,
                lang=args.lang,
                extra_ignores=list(args.ignore or []),
            )
            for name, (hook_path, status) in results.items():
                print(f"{status.capitalize()} Katopsis {name} hook at {hook_path}")
            if args.refresh_on_move and is_map_tracked(target):
                print(
                    "Note: AI_CODEBASE_MAP.md is tracked in Git, so post-checkout/post-merge "
                    "hooks will auto-skip to avoid dirtying the working tree."
                )
            return 0
        if action == "uninstall":
            hook_names = MOVE_HOOKS if args.move_only else SUPPORTED_HOOKS
            results = uninstall_hooks(target, hook_names=hook_names)
            removed_any = False
            for name, (hook_path, removed) in results.items():
                if removed:
                    removed_any = True
                    print(f"Removed Katopsis {name} hook from {hook_path}")
            if not removed_any:
                hooks_dir = find_git_hooks_dir(target)
                if args.move_only:
                    print(f"No Katopsis post-checkout/post-merge hooks found in {hooks_dir}")
                else:
                    print(f"No Katopsis pre-commit hook found at {hooks_dir / 'pre-commit'}")
            return 0
        if action == "status":
            st = get_hooks_status(target)
            for name in SUPPORTED_HOOKS:
                info = st["hooks"][name]
                state = "installed" if info["installed"] else "not installed"
                print(f"Katopsis {name} hook is {state} ({info['path']})")
            if (st["post_checkout"] or st["post_merge"]) and st["map_tracked"]:
                print(
                    "Note: AI_CODEBASE_MAP.md is tracked in Git; move hooks auto-skip "
                    "until it is untracked/gitignored."
                )
            return 0
    except (RuntimeError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    args._hook_parser.print_help()
    return 0


def _cmd_help(args: argparse.Namespace) -> int:
    parser = build_parser()
    topic = (args.topic or "").strip()
    if topic:
        try:
            parser.parse_args([topic, "--help"])
        except SystemExit as exc:
            return int(exc.code or 0)
    parser.print_help()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="katopsis",
        description="Universal, deterministic, adaptive codebase context mapper for AI coding agents.",
        epilog=_CLI_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command")

    init_p = sub.add_parser(
        "init",
        help="One-step project setup: generate map, install Git hook, and add AI agent rule",
    )
    _add_common_scan_args(init_p)
    init_p.add_argument("--no-hook", action="store_true", help="Skip Git pre-commit hook installation")
    init_p.add_argument("--no-rule", action="store_true", help="Skip adding instruction to AGENTS.md / CLAUDE.md")
    init_p.add_argument(
        "--binary",
        default="",
        help="Explicit path to katopsis binary for the installed Git hook",
    )
    init_p.add_argument(
        "--refresh-on-move",
        action="store_true",
        help="Also install post-checkout and post-merge Git hooks",
    )
    init_p.set_defaults(func=_cmd_init)

    scan_p = sub.add_parser("scan", help="Scan a codebase and generate AI_CODEBASE_MAP.md")
    _add_common_scan_args(scan_p)
    scan_p.add_argument(
        "-o",
        "--output",
        default="",
        help="Output file path (default: AI_CODEBASE_MAP.md for md, stdout for json)",
    )
    scan_p.add_argument("--format", choices=("md", "json"), default="md", help="Output format")
    scan_p.add_argument("--stdout", action="store_true", help="Print output to stdout instead of writing a file")
    scan_p.add_argument(
        "--workspaces",
        action="store_true",
        help="Generate root workspace index + per-workspace AI_CODEBASE_MAP.md micro-maps",
    )
    scan_p.set_defaults(func=_cmd_scan)

    check_p = sub.add_parser("check", help="Exit non-zero if AI_CODEBASE_MAP.md is out of date")
    _add_common_scan_args(check_p)
    check_p.add_argument("-o", "--output", default="AI_CODEBASE_MAP.md", help="Map file to verify")
    check_p.add_argument(
        "--fast",
        action="store_true",
        help="Fast stale check comparing embedded Git HEAD SHA and working tree status",
    )
    check_p.set_defaults(func=_cmd_check)

    diff_p = sub.add_parser(
        "diff",
        help="Generate a compact PR/diff map with upstream blast radius",
    )
    diff_p.add_argument("path", nargs="?", default=".", help="Target Git repository directory (default: .)")
    diff_p.add_argument("--base", default="", help="Base Git ref to diff against (e.g. main, HEAD~1)")
    diff_p.add_argument("--hops", type=int, default=1, help="Blast-radius neighborhood depth (default: 1)")
    diff_p.add_argument("--budget", type=int, default=6_000, help="Target token budget (default: 6000)")
    diff_p.add_argument("--lang", default="", help="Preferred AI response language code or name")
    diff_p.add_argument("--ignore", action="append", default=[], help="Additional glob pattern to ignore")
    diff_p.add_argument("--no-cache", action="store_true", help="Bypass incremental extraction cache")
    diff_p.add_argument("--format", choices=("md", "json"), default="md", help="Output format")
    diff_p.add_argument("-o", "--output", default="", help="Optional output file path (default: stdout)")
    diff_p.set_defaults(func=_cmd_diff)

    hook_p = sub.add_parser(
        "hook",
        help="Install, inspect, or remove Katopsis Git hooks",
    )
    hook_sub = hook_p.add_subparsers(dest="hook_action")

    hook_install_p = hook_sub.add_parser(
        "install",
        help="Install or update Git hooks to keep AI_CODEBASE_MAP.md fresh",
    )
    hook_install_p.add_argument("path", nargs="?", default=".", help="Target Git repository directory (default: .)")
    hook_install_p.add_argument(
        "--binary",
        default="",
        help="Explicit path to katopsis binary (e.g. C:/Users/You/Desktop/katopsis.exe)",
    )
    hook_install_p.add_argument(
        "--budget",
        type=int,
        default=None,
        help="Optional token budget passed to 'katopsis scan'",
    )
    hook_install_p.add_argument(
        "--lang",
        default="",
        help="Optional AI response language code passed to 'katopsis scan'",
    )
    hook_install_p.add_argument(
        "--ignore",
        action="append",
        default=[],
        help="Additional glob pattern to ignore (repeatable)",
    )
    hook_install_p.add_argument(
        "--refresh-on-move",
        action="store_true",
        help="Also install post-checkout and post-merge hooks (auto-skips tracked AI_CODEBASE_MAP.md)",
    )

    hook_uninstall_p = hook_sub.add_parser(
        "uninstall",
        help="Remove Katopsis blocks from Git hooks",
    )
    hook_uninstall_p.add_argument("path", nargs="?", default=".", help="Target Git repository directory (default: .)")
    hook_uninstall_p.add_argument(
        "--move-only",
        action="store_true",
        help="Remove only post-checkout and post-merge hooks, keeping pre-commit",
    )

    hook_status_p = hook_sub.add_parser(
        "status",
        help="Check which Katopsis Git hooks are installed",
    )
    hook_status_p.add_argument("path", nargs="?", default=".", help="Target Git repository directory (default: .)")

    hook_p.set_defaults(func=_cmd_hook, _hook_parser=hook_p)

    ui_p = sub.add_parser("ui", help="Launch the cross-platform Katopsis local UI")
    ui_p.add_argument("path", nargs="?", default=None, help="Initial project directory (optional)")
    ui_p.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    ui_p.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    ui_p.add_argument("--no-browser", action="store_true", help="Do not auto-open browser")
    ui_p.add_argument(
        "--browser",
        action="store_true",
        help="Open in a regular browser tab instead of a standalone app window",
    )
    ui_p.add_argument("--desktop", action="store_true", help="Launch in native desktop window (requires pywebview)")
    ui_p.add_argument(
        "--network-access",
        action="store_true",
        help="Expose the UI on your local network (binds to 0.0.0.0 without auto-opening a browser; use only on a trusted LAN/VPN)",
    )
    ui_p.set_defaults(func=_cmd_ui)

    upd_p = sub.add_parser(
        "update",
        help="Opt-in check for a newer Katopsis release on GitHub (never runs during scans)",
    )
    upd_p.add_argument(
        "--apply",
        action="store_true",
        help="Automatically run pip upgrade when a newer release is available",
    )
    upd_p.add_argument(
        "--repo",
        default="",
        help="Override GitHub repository (owner/name)",
    )
    upd_p.set_defaults(func=_cmd_update)

    help_p = sub.add_parser("help", help="Show help for Katopsis or a specific command")
    help_p.add_argument("topic", nargs="?", default="", help="Command name (e.g. scan, ui)")
    help_p.set_defaults(func=_cmd_help)

    return parser


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _hide_console_window_if_owned() -> bool:
    """Hide the Windows console window when double-clicked (only if no shell owns it)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        hwnd = kernel32.GetConsoleWindow()
        if not hwnd:
            return False

        buf = (ctypes.c_uint * 16)()
        count = kernel32.GetConsoleProcessList(buf, 16)
        if count <= 0 or count > 16:
            return False

        attached = {int(buf[i]) for i in range(count)}
        if attached.issubset({os.getpid(), os.getppid()}):
            user32.ShowWindow(hwnd, 0)  # SW_HIDE
            return True
    except (AttributeError, OSError, ValueError):
        return False
    return False


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    effective_argv = sys.argv[1:] if argv is None else argv
    if not effective_argv and getattr(sys, "frozen", False):
        _hide_console_window_if_owned()
        effective_argv = ["ui"]
    parser = build_parser()
    args = parser.parse_args(effective_argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 0
    try:
        return int(args.func(args))
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))