from __future__ import annotations

import argparse
import shlex
import sys
from pathlib import Path

from vidlint import __version__, deep
from vidlint.fix import REFRAME_MODES, FixError, FixOptions, plan_fix, remaining_findings, run_plan
from vidlint.probe import ProbeError, probe
from vidlint.profile import Profile, ProfileError, bundled_names, load_profile
from vidlint.report import Result, as_github, as_json, as_text, describe
from vidlint.rules import DEEP_KEYS, lint

FORMATS = {"text": as_text, "json": as_json, "github": as_github}


def _needs_deep(profiles: list[Profile]) -> bool:
    return any(DEEP_KEYS & (set(p.require) | set(p.recommend)) for p in profiles)


def cmd_check(args: argparse.Namespace) -> int:
    profiles = [load_profile(name) for name in args.profile]
    results = []
    for path in args.files:
        info = probe(path)
        if args.deep or _needs_deep(profiles):
            info = deep.measure(info)
        results.extend(Result(info, p, lint(info, p.require, p.recommend)) for p in profiles)
    output = FORMATS[args.format](results)
    if output:
        print(output)
    failed = any(r.errors or (args.strict and r.warnings) for r in results)
    return 1 if failed else 0


def cmd_fix(args: argparse.Namespace) -> int:
    profile = load_profile(args.profile)
    info = probe(args.file)
    if DEEP_KEYS & (set(profile.require) | set(profile.recommend)):
        info = deep.measure(info)
    options = FixOptions(strict=args.strict, reframe=args.reframe, trim=args.trim)
    source = Path(args.file)
    placeholder = source.with_name(f"{source.stem}.{profile.name}.mp4")
    plan = plan_fix(info, profile, Path(args.output) if args.output else placeholder, options)
    output = Path(args.output) if args.output else placeholder.with_suffix(plan.output_suffix)
    if output.resolve() == source.resolve():
        print("vidlint: refusing to overwrite the input file; choose another --output", file=sys.stderr)
        return 2
    if not args.output:
        plan = plan_fix(info, profile, output, options)

    for reason in plan.unfixable:
        print(f"cannot fix: {reason}")
    if not plan.needed:
        if not plan.unfixable:
            print(f"{source}: already passes {profile.title}, nothing to do")
        return 1 if plan.unfixable else 0
    for action in plan.actions:
        print(f"  - {action}")
    if args.dry_run:
        for command in plan.commands:
            print(shlex.join(command))
        return 1 if plan.unfixable else 0

    run_plan(plan, output)
    fixed = probe(output)
    left = remaining_findings(fixed, profile, args.strict)
    print(f"{output}\n  {describe(fixed)}")
    for finding in left:
        print(f"  still failing: {finding.message}")
    return 1 if left or plan.unfixable else 0


def cmd_profiles(_args: argparse.Namespace) -> int:
    for name in bundled_names():
        profile = load_profile(name)
        print(f"{name:<14} {profile.title}")
        print(f"{'':<14} {len(profile.require)} required, {len(profile.recommend)} recommended · verified {profile.verified}")
        print(f"{'':<14} {profile.source}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="vidlint", description="Check video files against a platform's upload spec.")
    parser.add_argument("--version", action="version", version=f"vidlint {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    check = commands.add_parser("check", help="report where files break a profile")
    check.add_argument("files", nargs="+")
    check.add_argument("-p", "--profile", action="append", required=True, help="bundled profile name or path to a .toml (repeatable)")
    check.add_argument("--format", choices=sorted(FORMATS), default="text")
    check.add_argument("--strict", action="store_true", help="exit non-zero on warnings too")
    check.add_argument("--deep", action="store_true", help="decode the file to measure loudness")
    check.set_defaults(run=cmd_check)

    fix = commands.add_parser("fix", help="write a copy of a file that passes a profile")
    fix.add_argument("file")
    fix.add_argument("-p", "--profile", required=True)
    fix.add_argument("-o", "--output", help="default: <name>.<profile>.<ext> next to the input")
    fix.add_argument("--strict", action="store_true", help="fix warnings too, not only errors")
    fix.add_argument("--reframe", choices=REFRAME_MODES, help="allow changing the aspect ratio by padding or cropping")
    fix.add_argument("--trim", action="store_true", help="allow cutting the end off a file that is too long")
    fix.add_argument("--dry-run", action="store_true", help="print the ffmpeg commands instead of running them")
    fix.set_defaults(run=cmd_fix)

    profiles = commands.add_parser("profiles", help="list bundled profiles and where their numbers come from")
    profiles.set_defaults(run=cmd_profiles)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.run(args)
    except (ProbeError, ProfileError, FixError) as exc:
        print(f"vidlint: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
