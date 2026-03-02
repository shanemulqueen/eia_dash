"""
fetcher.py — Download EIA Form 860m monthly generator Excel files.

Usage:
    python fetcher.py           # Download latest file only
    python fetcher.py --list    # Print all available file URLs
    python fetcher.py --all     # Download all available files
"""

import argparse
import os
import re
import sys

import requests
from bs4 import BeautifulSoup

EIA_PAGE = "https://www.eia.gov/electricity/data/eia860m/"
BASE_URL = "https://www.eia.gov"
OUTPUT_DIR = os.path.join(os.path.dirname(__file__), "data")
CHUNK_SIZE = 65536  # 64 KB


def get_file_links() -> list[str]:
    """Scrape EIA 860m page and return list of .xlsx generator file URLs."""
    resp = requests.get(EIA_PAGE, timeout=30)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    links = []
    for a in soup.find_all("a", href=True):
        href = a["href"]
        # Match links like: /electricity/data/eia860m/xls/january_generator2026.xlsx
        if re.search(r"generator\d{4}\.xlsx$", href, re.IGNORECASE):
            full_url = href if href.startswith("http") else BASE_URL + href
            if full_url not in links:
                links.append(full_url)

    return links


def filename_from_url(url: str) -> str:
    """Extract filename from URL, e.g. 'january_generator2026.xlsx'."""
    return url.split("/")[-1]


def download_file(url: str, output_dir: str) -> str | None:
    """
    Download a file to output_dir. Skips if already present.
    Returns the local path, or None if skipped.
    """
    os.makedirs(output_dir, exist_ok=True)
    fname = filename_from_url(url)
    dest = os.path.join(output_dir, fname)

    if os.path.exists(dest):
        print(f"  [skip] {fname} already exists")
        return None

    print(f"  [download] {fname} ...")
    resp = requests.get(url, stream=True, timeout=60)
    resp.raise_for_status()

    with open(dest, "wb") as f:
        for chunk in resp.iter_content(chunk_size=CHUNK_SIZE):
            f.write(chunk)

    size_kb = os.path.getsize(dest) / 1024
    print(f"  [done] {fname} ({size_kb:.0f} KB)")
    return dest


def main():
    parser = argparse.ArgumentParser(
        description="Download EIA Form 860m monthly generator Excel files."
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--list", action="store_true", help="Print all available file URLs"
    )
    group.add_argument(
        "--all", action="store_true", help="Download all available files"
    )
    args = parser.parse_args()

    print(f"Fetching file list from {EIA_PAGE} ...")
    try:
        links = get_file_links()
    except requests.RequestException as exc:
        print(f"ERROR: Could not fetch EIA page: {exc}", file=sys.stderr)
        sys.exit(1)

    if not links:
        print("No generator files found on EIA page.", file=sys.stderr)
        sys.exit(1)

    if args.list:
        print(f"\nFound {len(links)} file(s):")
        for url in links:
            print(f"  {url}")
        return

    if args.all:
        print(f"\nDownloading all {len(links)} file(s) to {OUTPUT_DIR}/")
        for url in links:
            download_file(url, OUTPUT_DIR)
    else:
        # Default: download only the latest (first link on the page)
        latest = links[0]
        print(f"\nLatest file: {filename_from_url(latest)}")
        download_file(latest, OUTPUT_DIR)


if __name__ == "__main__":
    main()
