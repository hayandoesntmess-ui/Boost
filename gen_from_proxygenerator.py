#!/usr/bin/env python3
"""
Build a ready-to-use proxies.txt from the local ProxyGenerator snapshot
(ProxyGenerator-main/ALL/all.json), verified LIVE against t.me.

Why this exists: ProxyGenerator's own "telegram: true" flag means "can reach
telegram.org / MTProto endpoints", NOT "will be counted as a view". And its
https.txt entries need TLS-to-the-proxy (verify=False in requests).
So we: filter -> dedupe by proxy IP -> live-probe the FULL two-step embed
flow (fetch data-view + cookie, then GET /v/?views=<key>) -> keep only
proxies that complete both steps -> write proxies.txt (scheme included,
one distinct proxy IP each).

Safety note: we only keep records with tls.mitm_suspected is not True and
auth_required falsy. Even so these are public proxies run by strangers:
never send credentials through them. verify=False below disables ONLY the
proxy-hop certificate check (requests has one switch); we send no secrets.
"""
import argparse, json, re, sys, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import requests

try:
    requests.packages.urllib3.disable_warnings()
except Exception:
    pass

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/124.0 Safari/537.36')
TARGET_CHANNEL = "qqby8bitsoftworks"
TARGET_POST = "3"
EMBED = f"https://t.me/{TARGET_CHANNEL}/{TARGET_POST}?embed=1"

def load_candidates(all_json: str, tier_order=("MostStable", "Stable", "Unstable"),
                    protocols=("http", "https"), require_telegram=True,
                    require_mitm_clean=True, limit=None):
    # Accept either a local file path or a remote URL
    if str(all_json).startswith(("http://", "https://")):
        resp = requests.get(all_json, headers={"User-Agent": UA}, timeout=60)
        resp.raise_for_status()
        rows = json.loads(resp.text)
    else:
        rows = json.loads(Path(all_json).read_text())
    cand = []
    for r in rows:
        if r.get("protocol") not in protocols:
            continue
        if r.get("auth_required"):
            continue
        tls = r.get("tls") or {}
        if tls.get("mitm_suspected") is True:
            continue
        if require_mitm_clean and tls.get("mitm_suspected") is not False and r.get("protocol") == "https":
            # https rows: require an actual clean verdict; http rows may be null (unmeasured)
            continue
        if require_telegram and r.get("telegram") is not True:
            continue
        cand.append(r)
    rank = {t: i for i, t in enumerate(tier_order)}
    cand.sort(key=lambda r: (rank.get(r.get("status"), 99), r.get("rtt_ms") or 99999))
    # dedupe by IP: one port per IP (Telegram dedupes by viewer IP anyway;
    # same-IP-different-port gave us 4x of one exit last run)
    seen_ip = {}
    for r in cand:
        ip = r.get("ip")
        if ip and ip not in seen_ip:
            seen_ip[ip] = r
    out = list(seen_ip.values())
    return out[:limit] if limit else out

def proxy_url(r) -> str:
    scheme = r.get("protocol")  # 'http' or 'https' (TLS to proxy for https)
    return f"{scheme}://{r['addr']}"

def probe_full_flow(r, channel=TARGET_CHANNEL, post=TARGET_POST, timeout=12):
    """Return (ok, detail). ok=True only if embed fetch gave data-view+cookie
    AND /v/?views=<key> returned 'true'."""
    url = proxy_url(r)
    s = requests.Session()
    s.headers.update({'User-Agent': UA,
                      'Accept': 'text/html,application/xhtml+xml,*/*;q=0.8',
                      'Accept-Language': 'en-US,en;q=0.9'})
    px = {'https': url}
    verify = False if r.get("protocol") == "https" else True
    embed = f"https://t.me/{channel}/{post}?embed=1"
    try:
        resp = s.get(embed, proxies=px, verify=verify, timeout=timeout)
        if resp.status_code != 200:
            return False, f"embed status {resp.status_code}"
        m = re.search(r'data-view="([^"]+)"', resp.text)
        if not m:
            return False, "no data-view"
        if 'stel_ssid' not in s.cookies.get_dict():
            return False, "no stel_ssid cookie"
        key = m.group(1)
        r2 = s.get(f"https://t.me/v/?views={requests.utils.quote(key, safe='')}",
                   headers={'X-Requested-With': 'XMLHttpRequest',
                            'Referer': embed, 'Accept': '*/*'},
                   proxies=px, verify=verify, timeout=timeout)
        if r2.status_code == 200 and r2.text.strip() == 'true':
            return True, "full flow ok"
        return False, f"/v/ -> {r2.status_code} {r2.text[:30]!r}"
    except Exception as e:
        return False, f"{type(e).__name__}: {str(e)[:80]}"

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--all-json", default="https://raw.githubusercontent.com/proxygenerator1/ProxyGenerator/main/ALL/all.json")
    ap.add_argument("--out", default="proxies.txt")
    ap.add_argument("--limit-candidates", type=int, default=220,
                    help="max candidates to live-probe (best tiers first)")
    ap.add_argument("--want", type=int, default=60, help="stop after this many verified")
    ap.add_argument("--workers", type=int, default=25)
    ap.add_argument("--timeout", type=int, default=12)
    ap.add_argument("--channel", default=TARGET_CHANNEL)
    ap.add_argument("--post", default=TARGET_POST)
    ap.add_argument("--no-telegram-filter", action="store_true")
    args = ap.parse_args()

    cands = load_candidates(args.all_json, require_telegram=not args.no_telegram_filter,
                            limit=args.limit_candidates)
    print(f"Candidates after filter+dedupe-by-IP: {len(cands)} "
          f"(probing up to {args.limit_candidates}, want {args.want} verified)")
    from collections import Counter
    print("by protocol:", Counter(r['protocol'] for r in cands),
          "by tier:", Counter(r['status'] for r in cands))

    working = []  # (url, record)
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(probe_full_flow, r, args.channel, args.post, args.timeout): r for r in cands}
        done = 0
        for fut in as_completed(futs):
            r = futs[fut]; done += 1
            try:
                ok, detail = fut.result()
            except Exception as e:
                ok, detail = False, str(e)[:80]
            if ok:
                working.append(r)
                print(f"  [OK {len(working)}] {proxy_url(r)} ({r.get('status')}, {r.get('country')})")
            if done % 40 == 0:
                print(f"  probed {done}/{len(cands)} verified={len(working)} elapsed={time.time()-t0:.0f}s")
            if len(working) >= args.want:
                # Cancel queued probes not yet started; in-flight probes finish bounded by timeout
                print(f"  reached want={args.want}, stopping early")
                for f in futs:
                    f.cancel()
                break
    # sort verified: MostStable first, http before https (full verification), then latency
    rank = {"MostStable": 0, "Stable": 1, "Unstable": 2}
    working.sort(key=lambda r: (rank.get(r.get('status'), 9),
                                0 if r.get('protocol') == 'http' else 1,
                                r.get('rtt_ms') or 99999))
    urls = [proxy_url(r) for r in working]
    Path(args.out).write_text("\n".join(urls) + ("\n" if urls else ""))
    print(f"\nWrote {len(urls)} verified proxies to {args.out} in {time.time()-t0:.0f}s")
    print("by protocol:", Counter(r['protocol'] for r in working),
          "by tier:", Counter(r['status'] for r in working),
          "distinct IPs:", len({r['ip'] for r in working}))
    for u in urls[:10]:
        print(" ", u)

if __name__ == '__main__':
    main()
