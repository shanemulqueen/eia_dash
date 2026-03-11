"""
fetcher.py — Download EIA Form 860m monthly generator Excel files.

Usage:
    python fetcher.py           # Download most recent file only
    python fetcher.py --list    # Print URL(s) that would be fetched
    python fetcher.py --all     # Download all months from 2016 to most recent
"""

import argparse
import calendar
import datetime
import os
import sys

import requests
from typing import Optional

OUTPUT_DIR = os.path.join(os.path.dirname(__file__), "data")
CHUNK_SIZE = 65536  # 64 KB
MIN_BYTES = 100_000  # 100 KB minimum for a valid file


def _month_url(year: int, month: int, current_year: int) -> str:
    """Build the direct download URL for a given year/month."""
    month_name = calendar.month_name[month].lower()
    filename = f"{month_name}_generator{year}.xlsx"
    if year < current_year:
        return f"https://www.eia.gov/electricity/data/eia860m/archive/xls/{filename}"
    return f"https://www.eia.gov/electricity/data/eia860m/xls/{filename}"


def _try_fetch(url: str, min_bytes: int = MIN_BYTES) -> Optional[bytes]:
    """GET url; return content if HTTP 200 and size >= min_bytes, else None."""
    try:
        resp = requests.get(url, timeout=30, stream=True)
        if resp.status_code != 200:
            return None
        content = resp.content
        if len(content) < min_bytes:
            return None
        return content
    except requests.RequestException:
        return None


def _latest_url() -> Optional[tuple]:
    """Try 2-months-back then 3-months-back, then archive fallback.
    Returns (url, year, month) of first successful hit, or None."""
    today = datetime.date.today()
    current_year = today.year

    for months_back in (2, 3):
        # Subtract months by going back through the calendar
        target = today.replace(day=1)
        for _ in range(months_back):
            target = (target - datetime.timedelta(days=1)).replace(day=1)

        year, month = target.year, target.month
        url = _month_url(year, month, current_year)
        content = _try_fetch(url)
        if content is not None:
            return url, year, month

        # If we tried the non-archive URL and it failed, retry with archive
        archive_url = _month_url(year, month, year - 1)  # force archive path
        if archive_url != url:
            content = _try_fetch(archive_url)
            if content is not None:
                return archive_url, year, month

    return None


def _all_urls(start_year: int = 2016) -> list:
    """Generate all (url, year, month) from start_year up to today-2months."""
    today = datetime.date.today()
    current_year = today.year

    # Determine cutoff: today minus 2 months
    cutoff = today.replace(day=1)
    for _ in range(2):
        cutoff = (cutoff - datetime.timedelta(days=1)).replace(day=1)

    results = []
    for year in range(start_year, cutoff.year + 1):
        start_month = 1
        end_month = 12 if year < cutoff.year else cutoff.month
        for month in range(start_month, end_month + 1):
            url = _month_url(year, month, current_year)
            results.append((url, year, month))
    return results


def _download(url: str, dest_dir: str) -> Optional[str]:
    """Download url to dest_dir/filename. Skip if already exists. Return path."""
    os.makedirs(dest_dir, exist_ok=True)
    fname = url.split("/")[-1]
    dest = os.path.join(dest_dir, fname)

    if os.path.exists(dest):
        print(f"  [skip] {fname} already exists")
        return dest

    print(f"  [download] {fname} ...")
    content = _try_fetch(url)
    if content is None:
        print(f"  [skip] {fname} not available or too small")
        return None

    with open(dest, "wb") as f:
        f.write(content)

    size_kb = os.path.getsize(dest) / 1024
    print(f"  [done] {fname} ({size_kb:.0f} KB)")
    return dest


def main():
    parser = argparse.ArgumentParser(
        description="Download EIA Form 860m monthly generator Excel files."
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--list", action="store_true", help="Print URL(s) that would be fetched"
    )
    group.add_argument(
        "--all", action="store_true", help="Download all months from 2016 to most recent"
    )
    args = parser.parse_args()

    if args.all:
        entries = _all_urls()
        if not entries:
            print("No URLs generated.", file=sys.stderr)
            sys.exit(1)
        print(f"Downloading all {len(entries)} file(s) to {OUTPUT_DIR}/")
        for url, _, _ in entries:
            _download(url, OUTPUT_DIR)

    elif args.list:
        result = _latest_url()
        if result is None:
            print("Could not find a recent available file.", file=sys.stderr)
            sys.exit(1)
        url, year, month = result
        print(f"1 URL (most recent):")
        print(f"  {url}")

    else:
        # Default: download most recent file only
        print("Finding most recent EIA 860m file...")
        result = _latest_url()
        if result is None:
            print("ERROR: Could not find a recent available file.", file=sys.stderr)
            sys.exit(1)
        url, year, month = result
        fname = url.split("/")[-1]
        print(f"Most recent: {fname}")
        _download(url, OUTPUT_DIR)


if __name__ == "__main__":
    main()
