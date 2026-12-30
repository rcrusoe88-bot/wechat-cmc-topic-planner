#!/usr/bin/env python3
"""Maintain and check the shared cross-report DOI ledger."""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

DOI_RE = re.compile(r"(?i)\b10\.\d{4,9}/[^\s<>\"']+")
TITLE_ROW_RE = re.compile(r"^\|\s*(?:原始标题|候选标题|标题)\s*\|\s*(.*?)\s*\|\s*$", re.I)
SOURCE_ROW_RE = re.compile(r"^\|\s*(?:来源信息|来源|Source)\s*\|\s*(.*?)\s*\|\s*$", re.I)
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
LEDGER_COLUMNS = ("doi", "first_seen_report", "first_seen_date", "original_title")
LEDGER_ENV = "WECHAT_CMC_DOI_LEDGER"
DEFAULT_SHARED_LEDGER = Path(r"D:\agents-workspace\shared\data\wechat-cmc-doi-ledger.tsv")


@dataclass(frozen=True)
class DoiRecord:
    doi: str
    report: str
    date: str
    title: str = ""


def discover_project_root() -> Path:
    candidates = [Path.cwd(), *Path.cwd().parents, *Path(__file__).resolve().parents]
    for candidate in candidates:
        if (candidate / "reports" / "topics").is_dir():
            return candidate
    raise FileNotFoundError("Could not find reports/topics. Pass --project-root explicitly.")


def normalize_doi(value: str) -> str | None:
    text = html.unescape(unquote(value.strip()))
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text, flags=re.I)
    text = re.sub(r"^doi:\s*", "", text, flags=re.I)
    match = DOI_RE.search(text)
    if not match:
        return None
    doi = match.group(0)
    doi = re.split(r"\]\(", doi, maxsplit=1)[0]
    # CJK punctuation is not whitespace, so the regex can swallow "；PMID ..."
    doi = re.split(r"[；，。：、（）　]", doi, maxsplit=1)[0]
    while doi and doi[-1] in ".,;:，。；：]>}":
        doi = doi[:-1]
    if doi.endswith(")") and doi.count("(") < doi.count(")"):
        doi = doi[:-1]
    return doi.lower() or None


def extract_dois(value: str) -> list[str]:
    result: list[str] = []
    for match in DOI_RE.findall(html.unescape(unquote(value))):
        doi = normalize_doi(match)
        if doi and doi not in result:
            result.append(doi)
    return result


def clean_cell(value: str) -> str:
    value = re.sub(r"<[^>]+>", "", value)
    value = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", value)
    value = value.replace("**", "").replace("`", "")
    return " ".join(value.split())


def report_date(path: Path) -> str:
    match = DATE_RE.search(path.name)
    return match.group(1) if match else ""


def parse_report(path: Path, scope: str) -> list[DoiRecord]:
    text = path.read_text(encoding="utf-8-sig")
    if scope == "all":
        return [
            DoiRecord(doi=doi, report=path.name, date=report_date(path))
            for doi in extract_dois(text)
        ]

    records: list[DoiRecord] = []
    current_title = ""
    for line in text.splitlines():
        title_match = TITLE_ROW_RE.match(line)
        if title_match:
            current_title = clean_cell(title_match.group(1))
            continue

        source_match = SOURCE_ROW_RE.match(line)
        if not source_match:
            continue

        for doi in extract_dois(source_match.group(1)):
            records.append(
                DoiRecord(
                    doi=doi,
                    report=path.name,
                    date=report_date(path),
                    title=current_title,
                )
            )
    return records


def choose_record(first: DoiRecord, second: DoiRecord) -> DoiRecord:
    first_date = first.date or "9999-99-99"
    second_date = second.date or "9999-99-99"
    if second_date < first_date:
        chosen, other = second, first
    else:
        chosen, other = first, second
    if not chosen.title and other.title:
        chosen = DoiRecord(chosen.doi, chosen.report, chosen.date, other.title)
    return chosen


def build_ledger(reports_dir: Path, scope: str) -> dict[str, DoiRecord]:
    records: dict[str, DoiRecord] = {}
    reports = sorted(
        reports_dir.glob("*.md"),
        key=lambda path: (report_date(path) or "9999-99-99", path.name),
    )
    for path in reports:
        for record in parse_report(path, scope):
            existing = records.get(record.doi)
            records[record.doi] = choose_record(existing, record) if existing else record
    return records


def read_ledger(path: Path, allow_missing: bool = False) -> dict[str, DoiRecord]:
    if not path.is_file():
        if allow_missing:
            return {}
        raise FileNotFoundError(
            f"DOI ledger not found: {path}. Run sync first or pass --allow-missing-ledger."
        )

    lines = path.read_text(encoding="utf-8-sig").splitlines()
    if not lines:
        raise ValueError(f"DOI ledger is empty: {path}")
    header = tuple(lines[0].split("\t"))
    if header[: len(LEDGER_COLUMNS)] != LEDGER_COLUMNS:
        raise ValueError(
            f"Unexpected ledger header in {path}; expected tab-separated {LEDGER_COLUMNS}"
        )

    records: dict[str, DoiRecord] = {}
    for line_number, line in enumerate(lines[1:], start=2):
        if not line.strip():
            continue
        values = line.split("\t")
        if len(values) < 3:
            raise ValueError(f"Malformed DOI ledger row {line_number}: {line}")
        doi = normalize_doi(values[0])
        if not doi:
            raise ValueError(f"Invalid DOI ledger row {line_number}: {values[0]}")
        title = values[3] if len(values) > 3 else ""
        records[doi] = DoiRecord(doi, values[1], values[2], title)
    return records


def write_ledger(path: Path, records: dict[str, DoiRecord]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["\t".join(LEDGER_COLUMNS)]
    for doi in sorted(
        records,
        key=lambda value: (
            records[value].date or "9999-99-99",
            records[value].report,
            value,
        ),
    ):
        record = records[doi]
        title = record.title.replace("\t", " ").replace("\n", " ")
        lines.append("\t".join((record.doi, record.report, record.date, title)))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def merge_records(
    previous: dict[str, DoiRecord],
    current: dict[str, DoiRecord],
) -> tuple[dict[str, DoiRecord], list[str], list[str], list[str]]:
    merged = dict(previous)
    added: list[str] = []
    updated: list[str] = []
    for doi, record in current.items():
        existing = merged.get(doi)
        if existing is None:
            merged[doi] = record
            added.append(doi)
            continue
        chosen = choose_record(existing, record)
        if chosen.report == record.report and chosen.date and (
            not existing.date or chosen.date < existing.date
        ):
            updated.append(doi)
        merged[doi] = chosen
    preserved = [doi for doi in previous if doi not in current]
    return merged, sorted(added), sorted(updated), sorted(preserved)


def default_ledger_path() -> Path:
    configured = os.environ.get(LEDGER_ENV)
    if configured:
        return Path(configured).expanduser()
    return DEFAULT_SHARED_LEDGER


def load_input_dois(args: argparse.Namespace) -> tuple[list[str], list[str], list[str]]:
    values = list(args.doi or [])
    if args.input_file:
        values.extend(args.input_file.read_text(encoding="utf-8-sig").splitlines())
    if not values and not sys.stdin.isatty():
        values.extend(sys.stdin.read().splitlines())

    normalized: list[str] = []
    duplicates: list[str] = []
    invalid: list[str] = []
    for value in values:
        if not value.strip():
            continue
        doi = normalize_doi(value)
        if not doi:
            invalid.append(value)
        elif doi in normalized:
            duplicates.append(doi)
        else:
            normalized.append(doi)
    return normalized, sorted(set(duplicates)), invalid


def command_sync(args: argparse.Namespace) -> int:
    reports_dir = args.reports_dir or args.project_root / "reports" / "topics"
    ledger_path = args.ledger or default_ledger_path()
    if not reports_dir.is_dir():
        raise FileNotFoundError(f"Reports directory not found: {reports_dir}")

    current = build_ledger(reports_dir, args.scope)
    previous = read_ledger(ledger_path, allow_missing=True)
    merged, added, updated, preserved = merge_records(previous, current)
    if not args.dry_run:
        write_ledger(ledger_path, merged)

    print(
        json.dumps(
            {
                "ledger": str(ledger_path),
                "reports_dir": str(reports_dir),
                "scope": args.scope,
                "reports_scanned": len(list(reports_dir.glob("*.md"))),
                "total_dois": len(merged),
                "added_since_last_sync": added,
                "updated_earlier_first_seen": updated,
                "preserved_from_ledger": preserved,
                "dry_run": args.dry_run,
                "warning": (
                    "scope=all may include ordinary references; audit before using as a formal ledger."
                    if args.scope == "all"
                    else None
                ),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def command_check(args: argparse.Namespace) -> int:
    reports_dir = args.reports_dir or args.project_root / "reports" / "topics"
    ledger_path = args.ledger or default_ledger_path()
    ledger_missing = not ledger_path.is_file()
    ledger = read_ledger(ledger_path, allow_missing=args.allow_missing_ledger)
    dois, batch_duplicates, invalid = load_input_dois(args)

    allowed: list[str] = []
    blocked: list[dict[str, str]] = []
    for doi in dois:
        record = ledger.get(doi)
        if record:
            blocked.append(
                {
                    "doi": doi,
                    "status": "historical_duplicate",
                    "first_seen_report": record.report,
                    "first_seen_date": record.date,
                    "original_title": record.title,
                }
            )
        else:
            allowed.append(doi)
    for doi in batch_duplicates:
        blocked.append({"doi": doi, "status": "batch_duplicate"})

    result = {
        "ledger": str(ledger_path),
        "ledger_missing_allowed": args.allow_missing_ledger and ledger_missing,
        "checked": len(dois),
        "allowed": allowed,
        "blocked": blocked,
        "invalid": invalid,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.fail_on_duplicate and (
        blocked
        or invalid
        or (args.allow_missing_ledger and ledger_missing)
    ):
        return 1
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Maintain and check the cross-report DOI ledger.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in ("sync", "check"):
        command = subparsers.add_parser(name)
        command.add_argument("--project-root", type=Path, default=None)
        command.add_argument("--reports-dir", type=Path, default=None)
        command.add_argument("--ledger", type=Path, default=None)

    sync = subparsers.choices["sync"]
    sync.add_argument("--scope", choices=("source-rows", "all"), default="source-rows")
    sync.add_argument("--dry-run", action="store_true")

    check = subparsers.choices["check"]
    check.add_argument("--doi", action="append", default=[])
    check.add_argument("--input-file", type=Path)
    check.add_argument("--fail-on-duplicate", action="store_true")
    check.add_argument("--allow-missing-ledger", action="store_true")

    args = parser.parse_args()
    if args.project_root is None:
        args.project_root = discover_project_root()
    args.project_root = args.project_root.resolve()
    for attr in ("reports_dir", "ledger", "input_file"):
        value = getattr(args, attr, None)
        if value:
            setattr(args, attr, value.resolve())
    return args


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except AttributeError:
            pass
    try:
        args = parse_args()
        return command_sync(args) if args.command == "sync" else command_check(args)
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
