#!/usr/bin/env python3
"""
Telegram Post View Simulator - patched version (v2).

WHAT WAS WRONG (found by auditing Telegram's own widget JS, Dec 2026):
  The original script registered "views" against
      https://t.me/<channel>/<post>?embed=1&view=<key>
  That URL just returns the embed HTML page again. It NEVER calls Telegram's
  counting endpoint. The real widget (telegram.org/js/widget-frame.js,
  TPost.view) does:
      GET https://t.me/v/?views=<encodeURIComponent(data-view key)>
      with header  X-Requested-With: XMLHttpRequest
  and the /s/ web preview (telegram-web.js, TWeb.sendViewsMaybe) does:
      POST https://t.me/v/   data: views=<key>[;<key>...]

Other fixes vs the original:
  - One requests.Session per proxy: step 1 and step 2 now share the SAME
    session cookies (stel_ssid / stel_on / stel_dt), like a real browser.
    (Original sent only a hand-copied first cookie, and sent NO browser
    User-Agent on step 1 at all - python-requests default.)
  - Consistent browser User-Agent + Accept-Language on BOTH steps.
  - https:// proxies (ProxyGenerator https.txt = TLS *to the proxy*) now
    work: verify=False is used for https-scheme proxies. NOTE requests has a
    single verify switch, so this also skips target-cert verification -
    acceptable only because we send no credentials/secrets through public
    proxies. Never reuse this pattern for logged-in traffic.
  - http:// proxies keep full verification; bare ip:port defaults to http://
    (original wrongly assumed https:// for bare addresses).
  - Dedupes proxies by IP before running (Telegram counts viewers, largely
    per IP/cookie - 4 ports on one IP = 1 viewer, as seen in testing).
  - The /v/ reply 'true' is reported as "endpoint accepted", NOT as
    "view counted": Telegram replies 'true' even to garbage keys (verified
    with negative controls), and counting is decided server-side
    (IP reputation, rate, dedupe). Use `check` mode / the app to verify.

Usage:
  python3 tg_clean.py <channel> <post> [--proxy-file proxies.txt] [--limit N]
                                  [--delay SECONDS] [--check-only]
  python3 tg_clean.py <channel> <post> --check        # just read the counter
"""
import argparse
import random
import re
import sys
import threading
import time
from urllib.parse import quote, urlparse

import requests

try:
    requests.packages.urllib3.disable_warnings()
except Exception:
    pass

USER_AGENTS = [
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36',
    'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:127.0) Gecko/20100101 Firefox/127.0',
    'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.6422.165 Mobile Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36 Edg/125.0.0.0',
]
UA = USER_AGENTS[0]
TIMEZONE_OFFSETS = ['-480', '-420', '-360', '-300', '-240', '-180', '0', '60', '120', '180', '330']
GAP = (0.5, 1.5)  # randomized seconds between embed fetch and /v/ call (bot fix)
MAX_CONCURRENT = 50
semaphore = threading.Semaphore(value=MAX_CONCURRENT)
_results = []
_results_lock = threading.Lock()


def normalize_proxy(raw):
    raw = raw.strip()
    if not raw or raw.startswith('#'):
        return None
    if '://' not in raw:
        raw = 'http://' + raw          # bare ip:port = plain HTTP proxy
    return raw


def proxy_verify(proxy_url):
    """https-scheme proxy = TLS to the proxy itself, whose cert is untrusted."""
    return urlparse(proxy_url).scheme != 'https'


def proxy_ip(proxy_url):
    return urlparse(proxy_url).hostname or proxy_url


def load_proxies(filepath):
    try:
        with open(filepath) as f:
            raw = [normalize_proxy(l) for l in f]
    except FileNotFoundError:
        print(f"Error: {filepath} not found. Run gen_from_proxygenerator.py first.")
        sys.exit(1)
    proxies = [p for p in raw if p]
    # one entry per IP: extra ports on the same IP are not extra viewers
    seen, out = set(), []
    for p in proxies:
        ip = proxy_ip(p)
        if ip not in seen:
            seen.add(ip)
            out.append(p)
    if len(out) < len(proxies):
        print(f"(deduped {len(proxies)} -> {len(out)} proxies by IP)")
    return out


def read_counter(channel, post, proxy=None):
    """Read the displayed view count from the embed page. '?' if unreadable."""
    s = requests.Session()
    s.headers.update({'User-Agent': UA})
    kw = {'timeout': 20}
    if proxy:
        kw.update(proxies={'https': proxy}, verify=proxy_verify(proxy))
    try:
        r = s.get(f'https://t.me/{channel}/{post}?embed=1', **kw)
        m = re.search(r'tgme_widget_message_views">([^<]+)<', r.text)
        return m.group(1).strip() if m else '?'
    except Exception:
        return '?'


def attempt_view(channel, post, proxy, timeout=25):
    """One full browser-like view attempt through one proxy.
    Returns (status, detail): status in {'ok','fail'}.
    'ok' = /v/ endpoint answered 'true' (accepted for processing - NOT a
    guarantee Telegram counted it; see module docstring)."""
    s = requests.Session()   # shared cookies across both steps, like a browser
    ua = random.choice(USER_AGENTS)
    s.headers.update({
        'User-Agent': ua,
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.9',
    })
    px = {'https': proxy}
    verify = proxy_verify(proxy)
    embed = f'https://t.me/{channel}/{post}?embed=1'
    # --- step 1: fetch embed page, get data-view key + session cookies ---
    try:
        r = s.get(embed, proxies=px, verify=verify, timeout=timeout,
                  headers={'Sec-Fetch-Dest': 'document',
                           'Sec-Fetch-Mode': 'navigate',
                           'Sec-Fetch-Site': 'none'})
        r.raise_for_status()
    except Exception as e:
        return 'fail', f'embed fetch: {type(e).__name__}'
    m = re.search(r'data-view="([^"]+)"', r.text)
    if not m:
        return 'fail', 'no data-view key in embed page'
    if 'stel_ssid' not in s.cookies.get_dict():
        return 'fail', 'no stel_ssid cookie'
    # widget-frame.js sets stel_dt (timezone offset) in JS before calling /v/
    s.cookies.set('stel_dt', random.choice(TIMEZONE_OFFSETS), domain='t.me', path='/')
    key = m.group(1)
    # Small randomized delay to look more like a real browser (bot fingerprint fix)
    lo, hi = GAP
    if hi > lo:
        time.sleep(random.uniform(lo, hi))
    # --- step 2: the REAL counting endpoint (widget-frame.js TPost.view) ---
    try:
        r2 = s.get(f'https://t.me/v/?views={quote(key, safe="")}',
                   headers={'X-Requested-With': 'XMLHttpRequest',
                            'Referer': embed, 'Accept': '*/*',
                            'Sec-Fetch-Dest': 'empty',
                            'Sec-Fetch-Mode': 'cors',
                            'Sec-Fetch-Site': 'same-origin'},
                   proxies=px, verify=verify, timeout=timeout)
    except Exception as e:
        return 'fail', f'/v/ request: {type(e).__name__}'
    if r2.status_code == 200 and r2.text.strip() == 'true':
        return 'ok', "endpoint replied 'true'"
    return 'fail', f'/v/ -> {r2.status_code} {r2.text[:40]!r}'


def run(channel, post, proxy, delay=0.0):
    with semaphore:
        if delay:
            time.sleep(delay)
        status, detail = attempt_view(channel, post, proxy)
        tag = '[OK ]' if status == 'ok' else '[FAIL]'
        print(f'{tag} {proxy} - {detail}', flush=True)
        with _results_lock:
            _results.append((proxy, status, detail))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('channel')
    ap.add_argument('post')
    ap.add_argument('--proxy-file', default='proxies.txt')
    ap.add_argument('--limit', type=int, default=0, help='only use first N proxies')
    ap.add_argument('--delay', type=float, default=0.0,
                    help='delay seconds between embed fetch and /v/ call (per thread)')
    ap.add_argument('--check', action='store_true',
                    help='only read and print the current view counter, then exit')
    args = ap.parse_args()

    if args.check:
        print(f'Current views: {read_counter(args.channel, args.post)}')
        print(f'({args.channel}/{args.post})')
        return

    proxies = load_proxies(args.proxy_file)
    if args.limit:
        proxies = proxies[:args.limit]
    if not proxies:
        print('No valid proxies found. Run: python3 gen_from_proxygenerator.py')
        sys.exit(1)

    before = read_counter(args.channel, args.post)
    print(f'Target: https://t.me/{args.channel}/{args.post}?embed=1')
    print(f'View counter before run: {before}')
    print(f'Using {len(proxies)} proxies (1 attempt each, max {MAX_CONCURRENT} concurrent)\n')

    threads = [threading.Thread(target=run, args=(args.channel, args.post, p, args.delay))
               for p in proxies]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    ok = sum(1 for _, s, _ in _results if s == 'ok')
    print(f'\nDone: {ok}/{len(_results)} attempts accepted by the /v/ endpoint.')
    print("Reminder: 'true' != counted. Telegram decides server-side; re-check below.")
    for wait in (5, 15):
        time.sleep(wait)
        now = read_counter(args.channel, args.post)
        print(f'View counter after +{wait}s: {now}  (before: {before})')
        if now != before:
            break


if __name__ == '__main__':
    main()
