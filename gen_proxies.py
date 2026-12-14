#!/usr/bin/env python3
"""
Proxy generator / verifier for Telegram views-increaser script.
- Fetches HTTP/HTTPS proxies from public sources
- Probes each against https://t.me (parallel, short timeout)
- Outputs only working proxies to proxies.txt (and all-proxies.txt)
"""

import sys
import re
import time
import json
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse

# ── Configuration ──────────────────────────────────────────────────────
PROXY_SOURCES = [
    # (name, fetch_fn, filter_fn)
    ("proxyscrape", None, None),  # plain text IP:PORT lines
    ("geonode", None, None),       # JSON API
]

MAX_PER_SOURCE = 500           # cap per source to avoid huge lists
PROBE_WORKERS = 30             # concurrent probe threads
PROBE_TIMEOUT = 5              # seconds per probe request
TEST_URL = "https://t.me"      # target to test proxy against
PROXIES_TXT = "proxies.txt"    # output: only those that passed probe (read by tg_clean.py)
ALL_TXT = "all_proxies.txt"    # output: all collected

# ────────────────────────────────────────────────────────────────────────
def normalize_proxy(raw: str) -> str:
    """Strip whitespace, ensure http:// or https:// prefix."""
    raw = raw.strip()
    if not raw or raw.startswith('#'):
        return None
    if '://' not in raw:
        raw = 'http://' + raw
    else:
        scheme, rest = raw.split('://', 1)
        raw = scheme.lower() + '://' + rest
    raw = raw.rstrip()
    return raw if raw else None


# ── Source-specific fetching ───────────────────────────────────────────
def fetch_proxyscrape():
    """Fetch plain-text HTTP proxy list from proxyscrape API."""
    url = ("https://api.proxyscrape.com/v2/"
           "?request=getproxies&protocol=http&timeout=8000&country=all&anonymity=all")
    print(f"  Fetching proxyscrape...")
    try:
        r = requests.get(url, timeout=30)
        r.raise_for_status()
        lines = r.text.splitlines()
        proxies = []
        for line in lines:
            norm = normalize_proxy(line)
            if norm:
                proxies.append(norm)
        print(f"    Got {len(proxies)} proxies from proxyscrape")
        return proxies
    except Exception as e:
        print(f"    proxyscrape error: {e}")
        return []


def fetch_geonode():
    """Fetch from Geonode API, filter for HTTP (not SOCKS5-only)."""
    url = "https://proxylist.geonode.com/api/proxy-list"
    print(f"  Fetching geonode...")
    proxies = []
    try:
        r = requests.get(url, timeout=30)
        r.raise_for_status()
        data = r.json()
        entries = data.get('data', [])
        filtered = 0
        for entry in entries:
            # Only keep if supports http protocol (protocols list may include http)
            protocols = entry.get('protocols', [])
            if not protocols:
                continue
            # Normalize: if 'http' in protocols or 'https' in protocols, keep
            # Also accept if no filter needed; but we need HTTP proxies for requests
            has_http = 'http' in protocols or 'https' in protocols
            if not has_http:
                continue
            ip = entry.get('ip', '')
            port = entry.get('port', '')
            country = entry.get('country', '')
            if ip and port:
                proxy_url = f"http://{ip}:{port}"
                norm = normalize_proxy(proxy_url)
                if norm and norm not in proxies:
                    proxies.append(norm)
                    filtered += 1
        print(f"    Got {len(proxies)} HTTP-capable proxies from geonode (filtered {filtered})")
        return proxies
    except Exception as e:
        print(f"    geonode error: {e}")
        return []


# ── Proxy probing ──────────────────────────────────────────────────────
def probe_proxy(proxy: str) -> bool:
    """Test if a proxy can reach TEST_URL.
    Returns True if status < 500 (proxy reachable)."""
    try:
        proxies = {'https': proxy}
        resp = requests.get(TEST_URL, timeout=PROBE_TIMEOUT, proxies=proxies)
        # 200, 403, 429 all mean proxy is reachable;
        # 500+ means proxy failed or target blocked it
        return resp.status_code < 500
    except Exception:
        return False


# ── Main ───────────────────────────────────────────────────────────────
def main():
    all_proxies = set()

    # ---- 1. Collect from sources ----
    sources = [
        ("proxyscrape", fetch_proxyscrape),
        ("geonode", fetch_geonode),
    ]

    for name, fetch_fn in sources:
        try:
            proxies = fetch_fn()
            for p in proxies:
                all_proxies.add(p)
        except Exception as e:
            print(f"  {name} fetch failed: {e}")

        time.sleep(1)  # be polite between API calls

    print(f"\nCollected total {len(all_proxies)} unique proxies.")
    if not all_proxies:
        print("No proxies collected. Exiting.")
        sys.exit(1)

    # ---- 2. Probe in parallel ----
    working = set()
    probe_count = 0
    print(f"Probing {len(all_proxies)} proxies with {PROBE_WORKERS} workers (timeout {PROBE_TIMEOUT}s each)...")

    with ThreadPoolExecutor(max_workers=PROBE_WORKERS) as executor:
        future_to_proxy = {executor.submit(probe_proxy, p): p for p in all_proxies}
        for future in as_completed(future_to_proxy):
            proxy = future_to_proxy[future]
            try:
                ok = future.result()
                if ok:
                    working.add(proxy)
            except Exception as e:
                # already caught inside probe_proxy, but just in case
                pass
            probe_count += 1
            if probe_count % 50 == 0:
                print(f"  Probed {probe_count}/{len(all_proxies)} ... working: {len(working)}")

    print(f"\nProbing complete: {len(working)} working proxies out of {len(all_proxies)}.")

    # ---- 3. Write outputs ----
    # Write ONLY working proxies (these are the ones tg_clean.py can use)
    with open(PROXIES_TXT, 'w') as f:
        for p in sorted(working):
            f.write(p + '\n')
    print(f"Wrote {len(working)} working proxies to {PROXIES_TXT}")

    # Write ALL collected proxies
    with open(ALL_TXT, 'w') as f:
        for p in sorted(all_proxies):
            f.write(p + '\n')
    print(f"Wrote {len(all_proxies)} collected proxies to {ALL_TXT}")

    # Summary
    print(f"\n=== Summary ===")
    print(f"Collected:     {len(all_proxies)}")
    print(f"Working:       {len(working)}")
    if working:
        print(f"\nFirst 5 working proxies:")
        for p in list(working)[:5]:
            print(f"  {p}")
    else:
        print("\n⚠️  No working proxies found. Try again later or use a different source.")


if __name__ == '__main__':
    main()