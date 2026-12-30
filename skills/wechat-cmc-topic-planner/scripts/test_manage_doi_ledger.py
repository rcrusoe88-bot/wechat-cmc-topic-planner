#!/usr/bin/env python3
"""Minimal checks for the DOI ledger merge behavior."""

from __future__ import annotations

import tempfile
from pathlib import Path

from manage_doi_ledger import DoiRecord, choose_record, merge_records, read_ledger, write_ledger


def main() -> None:
    older = DoiRecord("10.9999/older", "Codex|old.md", "2026-01-01", "Older")
    later = DoiRecord("10.9999/older", "Claude|new.md", "2026-02-01", "Later")
    assert choose_record(later, older) == older

    merged, added, updated, preserved = merge_records(
        {"10.9999/older": older},
        {"10.9999/older": later, "10.9999/new": DoiRecord("10.9999/new", "Antigravity|new.md", "2026-03-01", "New")},
    )
    assert merged["10.9999/older"] == older
    assert "10.9999/new" in merged
    assert added == ["10.9999/new"]
    assert updated == []
    assert preserved == []

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "doi-ledger.tsv"
        write_ledger(path, merged)
        roundtrip = read_ledger(path)
        assert roundtrip == merged

    print("manage_doi_ledger selftest: ok")


if __name__ == "__main__":
    main()
