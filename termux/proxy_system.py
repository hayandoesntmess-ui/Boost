#!/usr/bin/env python3
"""
Continuous free-proxy system for the Telegram view simulator.

Loop, forever (until you stop it):
  HARVEST  download fresh proxy candidates from ProxyGenerator (primary,
           rich JSON with tier/latency/telegram/MITM flags) and from the
           plain ProxyScrape / GeoNode lists (fallback diversity).
  FILTER   keep MITM-clean, no-auth HTTP/HTTPS entries, best tiers first,
           dedupe to ONE proxy per IP (Telegram counts viewers, largely
           per exit IP - 4 ports on one IP = 1 viewer).
  VERIFY   live-probe each candidate with the FULL two-step embed flow
           (fetch data-view key + stel_ssid cookie, then GET /v/?views=).
           For cheap reachability probes use the SAME flow against a probe
           catch-all post (TG_PROBE_CHANNEL/TG_PROBE_POST envs, default the
           local test post) - NOTE: verifying spends that IP's one counted
           view on the probe target. Use --probe-embed-only to only check
           "proxy can reach t.me" (embed fetch, NO /v/ call) and keep the
           proxy's one-shot on your real target.
  FIRE     run one view attempt per verified proxy against the target post
           (reuses tg_clean.attempt_view). Reports `[OK]` = the /v/ endpoint
           answered 'true' (NOT a guarantee Telegram counted it - see
           DIAGNOSIS.md). The daemon then re-reads the counter.
  REMEMBER every proxy IP x target combination ever fired at is persisted
           in state.json, so a restart never re-burns the same IP on the
           same post (that adds ~0 views and wastes pool).

State files (all in this directory):
  proxies.txt   latest verified pool (one proxy per IP) - what tg_clean.py reads
  state.json    {"fired": {"<ip>|<channel>|<post>": "<iso8601>"}, "updated": ...}
  system.log    appended log lines (also echoed to stdout)

Usage:
  python3 proxy_system.py --channel qqby8bitsoftworks --post 3
  python3 proxy_system.py --channel mychan --post 12 --rounds 0 --pool-target 60
  python3 proxy_system.py --channel mychan --post 12 --dry-run   # harvest+verify only

Ctrl-C stops cleanly (finishes the current probe/fire batch, saves state).

SAFETY: these are public proxies run by strangers. Never send credentials,
cookies for logged-in accounts, or personal data through them. The https://
scheme (TLS *to the proxy*) requires verify=False in requests - acceptable
only because the view flow sends no secrets. See DIAGNOSIS.md.
"""
import argparse
import json
import os
import random
import re
import signal
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlparse

import requests

# Reuse the proven browser-like flow + helpers from tg_clean.py.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import tg_clean  # noqa: E402

try:
    requests.packages.urllib3.disable_warnings()
except Exception:
    pass

try:
    import socks  # noqa: F401
    HAS_SOCKS = True
except ImportError:
    HAS_SOCKS = False

UA = tg_clean.UA
WORKDIR = Path(__file__).resolve().parent
STATE_PATH = WORKDIR / "state.json"
POOL_PATH = WORKDIR / "proxies.txt"
LOG_PATH = WORKDIR / "system.log"

PG_ALL_JSON_URL = "https://raw.githubusercontent.com/proxygenerator1/ProxyGenerator/main/ALL/all.json"
PG_FALLBACK_FILES = [
    ("http", "https://raw.githubusercontent.com/proxygenerator1/ProxyGenerator/main/MostStable/https.txt", "https"),
    ("http", "https://raw.githubusercontent.com/proxygenerator1/ProxyGenerator/main/Stable/http.txt", "http"),
    ("socks", "https://raw.githubusercontent.com/proxygenerator1/ProxyGenerator/main/MostStable/socks5.txt", "socks5h"),
    ("socks", "https://raw.githubusercontent.com/proxygenerator1/ProxyGenerator/main/MostStable/socks4.txt", "socks4a"),
    ("socks", "https://raw.githubusercontent.com/proxygenerator1/ProxyGenerator/main/Stable/socks5.txt", "socks5h"),
    ("socks", "https://raw.githubusercontent.com/proxygenerator1/ProxyGenerator/main/Stable/socks4.txt", "socks4a"),
]
PROXYSCRAPE_URLS = [
    ("proxyscrape-http", "https://api.proxyscrape.com/v2/?request=getproxies&protocol=http&timeout=8000&country=all&anonymity=all", "http"),
    ("proxyscrape-socks5", "https://api.proxyscrape.com/v2/?request=getproxies&protocol=socks5&timeout=8000&country=all&anonymity=all", "socks5h"),
    ("proxyscrape-socks4", "https://api.proxyscrape.com/v2/?request=getproxies&protocol=socks4&timeout=8000&country=all&anonymity=all", "socks4a"),
]
GEONODE_URL = "https://proxylist.geonode.com/api/proxy-list"

STOP = threading.Event()


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log(msg):
    line = f"[{now_iso()}] {msg}"
    print(line, flush=True)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------- state --
def load_state():
    if STATE_PATH.exists():
        try:
            st = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(st, dict) and isinstance(st.get("fired"), dict):
                return st
        except Exception as e:
            log(f"WARN could not parse state.json ({e}); starting fresh")
    return {"fired": {}, "updated": None}


def save_state(state):
    state["updated"] = now_iso()
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(STATE_PATH)


def fire_key(ip, channel, post):
    return f"{ip}|{channel}|{post}"


def parse_posts(post_arg, posts_arg=None):
    """Parse --post (single or comma-separated) and/or --posts into unique ordered list."""
    raw = []
    if post_arg:
        raw.append(post_arg)
    if posts_arg:
        raw.extend(posts_arg)
    out, seen = [], set()
    for item in raw:
        for part in re.split(r"[,\s]+", str(item).strip()):
            if part and part not in seen:
                seen.add(part)
                out.append(part)
    return out


# --------------------------------------------------------------- harvest --
def _proxy_lines(text, scheme):
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "://" in line:
            out.append(line)
        else:
            out.append(f"{scheme}://{line}")
    return out


def fetch_text(url, timeout=40):
    r = requests.get(url, timeout=timeout, headers={"User-Agent": UA})
    r.raise_for_status()
    return r.text


def harvest_proxygenerator_json(limit):
    """Primary source: rich records -> filtered, tier-ordered candidates."""
    try:
        rows = json.loads(fetch_text(PG_ALL_JSON_URL, timeout=60))
    except Exception as e:
        log(f"harvest: ProxyGenerator all.json failed ({type(e).__name__}: {e})")
        return []
    log(f"harvest: ProxyGenerator all.json -> {len(rows)} records")
    allowed_protos = ("http", "https", "socks4", "socks5") if HAS_SOCKS else ("http", "https")
    scheme_map = {"http": "http", "https": "https", "socks4": "socks4a", "socks5": "socks5h"}
    cand = []
    for r in rows:
        proto = r.get("protocol")
        if proto not in allowed_protos:
            continue
        if r.get("auth_required"):
            continue
        tls = r.get("tls") or {}
        if tls.get("mitm_suspected") is True:
            continue
        if proto == "https" and tls.get("mitm_suspected") is not False:
            continue  # https rows: require an actual clean verdict (as gen_from_proxygenerator.py)
        cand.append(r)
    rank = {"MostStable": 0, "Stable": 1, "Unstable": 2}
    cand.sort(key=lambda r: (
        0 if r.get("telegram") is True else 1,
        rank.get(r.get("status"), 99),
        0 if r.get("protocol") in ("socks5", "socks4") else 1,
        r.get("rtt_ms") or 99999,
    ))
    seen, out = set(), []
    for r in cand:
        ip = r.get("ip")
        if ip and ip not in seen:
            seen.add(ip)
            scheme = scheme_map[r["protocol"]]
            out.append({"url": f"{scheme}://{r['addr']}", "ip": ip,
                        "source": "proxygenerator", "tier": r.get("status"),
                        "country": r.get("country"), "rtt_ms": r.get("rtt_ms")})
    log(f"harvest: ProxyGenerator filtered -> {len(out)} distinct-IP candidates")
    return out[:limit] if limit else out


def harvest_plain_text():
    """Fallback diversity: ProxyScrape + GeoNode + ProxyGenerator txt tiers (HTTP/HTTPS + SOCKS)."""
    out = []
    jobs = []
    for name, url, scheme in PROXYSCRAPE_URLS:
        if scheme.startswith("socks") and not HAS_SOCKS:
            continue
        try:
            jobs.append((name, _proxy_lines(fetch_text(url, 30), scheme)))
        except Exception as e:
            log(f"harvest: {name} failed ({type(e).__name__})")
    try:
        data = json.loads(fetch_text(GEONODE_URL, 30))
        g = []
        for e in data.get("data", []):
            protos = e.get("protocols") or []
            if not (e.get("ip") and e.get("port")):
                continue
            if HAS_SOCKS and "socks5" in protos:
                g.append(f"socks5h://{e['ip']}:{e['port']}")
            elif HAS_SOCKS and "socks4" in protos:
                g.append(f"socks4a://{e['ip']}:{e['port']}")
            elif "http" in protos or "https" in protos:
                g.append(f"http://{e['ip']}:{e['port']}")
        jobs.append(("geonode", g))
    except Exception as e:
        log(f"harvest: geonode failed ({type(e).__name__})")
    for kind, url, scheme in PG_FALLBACK_FILES:
        if kind == "socks" and not HAS_SOCKS:
            continue
        name = "pg-" + url.rsplit("/", 2)[-2] + "/" + url.rsplit("/", 1)[-1]
        try:
            jobs.append((name, _proxy_lines(fetch_text(url, 30), scheme)))
        except Exception as e:
            log(f"harvest: {name} failed ({type(e).__name__})")
    seen = set()
    for name, urls in jobs:
        kept = 0
        for u in urls:
            ip = urlparse(u).hostname
            if ip and ip not in seen:
                seen.add(ip)
                out.append({"url": u, "ip": ip, "source": name})
                kept += 1
        log(f"harvest: {name} -> {len(urls)} lines, {kept} new distinct-IP")
    return out


def harvest(max_candidates):
    """Merge sources, dedupe by IP, order ProxyGenerator first (best metadata)."""
    pg = harvest_proxygenerator_json(max_candidates)
    plain = harvest_plain_text()
    seen, merged = set(), []
    for c in pg + plain:
        if c["ip"] not in seen:
            seen.add(c["ip"])
            merged.append(c)
    log(f"harvest: total {len(merged)} distinct-IP candidates "
        f"(proxygenerator {len(pg)}, others {len(plain) - (len(merged) - len(pg))})")
    return merged[:max_candidates] if max_candidates else merged


# ---------------------------------------------------------------- verify --
def verify_proxy(cand, probe_channel, probe_post, embed_only, timeout=12):
    """Full-flow probe (default) or embed-only reachability probe.

    Returns (ok, detail). Full-flow 'ok' means embed fetch gave data-view +
    stel_ssid AND /v/?views=<key> answered 'true' (see DIAGNOSIS.md:
    'true' != counted)."""
    url = cand["url"]
    s = requests.Session()
    s.headers.update({"User-Agent": random.choice(tg_clean.USER_AGENTS),
                      "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
                      "Accept-Language": "en-US,en;q=0.9"})
    px = {"https": url}
    verify = urlparse(url).scheme != "https"
    embed = f"https://t.me/{probe_channel}/{probe_post}?embed=1"
    try:
        r = s.get(embed, proxies=px, verify=verify, timeout=timeout,
                  headers={"Sec-Fetch-Dest": "document",
                           "Sec-Fetch-Mode": "navigate",
                           "Sec-Fetch-Site": "none"})
        if r.status_code != 200:
            return False, f"embed status {r.status_code}"
        m = re.search(r'data-view="([^"]+)"', r.text)
        if not m:
            return False, "no data-view"
        if "stel_ssid" not in s.cookies.get_dict():
            return False, "no stel_ssid cookie"
        if embed_only:
            return True, "embed ok (reachability only)"
        s.cookies.set("stel_dt", random.choice(tg_clean.TIMEZONE_OFFSETS), domain="t.me", path="/")
        key = m.group(1)
        # Small randomized delay to look more like a real browser
        lo, hi = tg_clean.GAP
        if hi > lo:
            time.sleep(random.uniform(lo, hi))
        r2 = s.get(f"https://t.me/v/?views={quote(key, safe='')}",
                   headers={"X-Requested-With": "XMLHttpRequest",
                            "Referer": embed, "Accept": "*/*",
                            "Sec-Fetch-Dest": "empty",
                            "Sec-Fetch-Mode": "cors",
                            "Sec-Fetch-Site": "same-origin"},
                   proxies=px, verify=verify, timeout=timeout)
        if r2.status_code == 200 and r2.text.strip() == "true":
            return True, "full flow ok"
        return False, f"/v/ -> {r2.status_code} {r2.text[:30]!r}"
    except Exception as e:
        return False, f"{type(e).__name__}: {str(e)[:80]}"


def verify_pool_impl(candidates, probe_channel, probe_post, embed_only,
                     want, workers, timeout):
    verified, done = [], 0
    t0 = time.time()
    log(f"verify: probing {len(candidates)} candidates "
        f"({'embed-only' if embed_only else 'full-flow'} vs {probe_channel}/{probe_post}), "
        f"want={want or 'all'}")
    with ThreadPoolExecutor(max_workers=workers) as ex:
        fut2cand = {ex.submit(verify_proxy, c, probe_channel, probe_post,
                               embed_only, timeout): c for c in candidates}
        for fut in as_completed(fut2cand):
            cand = fut2cand[fut]
            done += 1
            try:
                ok, detail = fut.result()
            except Exception as e:
                ok, detail = False, str(e)[:80]
            if ok:
                verified.append(cand)
                log(f"verify: [OK {len(verified)}] {cand['url']} "
                    f"({cand.get('source')}, {cand.get('tier') or '-'}, {cand.get('country') or '-'})")
            if done % 50 == 0:
                log(f"verify: probed {done}/{len(candidates)} verified={len(verified)} "
                    f"elapsed={time.time() - t0:.0f}s")
            if want and len(verified) >= want:
                log(f"verify: reached want={want}, stopping early ({done}/{len(candidates)} probed)")
                for f in fut2cand:
                    f.cancel()
                break
            if STOP.is_set():
                for f in fut2cand:
                    f.cancel()
                break
    log(f"verify: done {len(verified)} verified from {done} probed in {time.time() - t0:.0f}s")
    return verified


# ------------------------------------------------------------------- pool --
def write_pool(verified, pool_path):
    urls = [c["url"] for c in verified]
    pool_path = Path(pool_path) if isinstance(pool_path, str) else pool_path
    tmp = pool_path.with_suffix(".tmp")
    tmp.write_text(("\n".join(urls) + "\n") if urls else "", encoding="utf-8")
    tmp.replace(pool_path)
    return urls


def read_pool(pool_path):
    pool_path = Path(pool_path) if isinstance(pool_path, str) else pool_path
    if not pool_path.exists():
        return []
    out = [tg_clean.normalize_proxy(l) for l in pool_path.read_text(encoding="utf-8").splitlines()]
    return [p for p in out if p]


# ------------------------------------------------------------------ rounds --
def run_round(args, state, round_no):
    posts = args.parsed_posts
    probe_channel = os.environ.get("TG_PROBE_CHANNEL", args.channel)
    probe_post = os.environ.get("TG_PROBE_POST", posts[0])
    if not args.probe_embed_only and probe_channel == args.channel and probe_post in posts:
        log("verify: probe target == fire target (full-flow). NOTE: verifying spends "
            "each IP's one counted view on the probe post - that IS the fire. "
            "Use --probe-embed-only to verify cheaply and fire separately.")

    candidates = harvest(args.max_candidates)
    if STOP.is_set():
        return
    if not candidates:
        log("round: no candidates harvested; sleeping before retry")
        sleep_interruptible(args.interval)
        return
    # Keep IPs that are still fresh for at least one target post.
    fired_set = state.get("fired", {})
    candidates = [
        c for c in candidates
        if any(fire_key(c["ip"], args.channel, p) not in fired_set for p in posts)
    ]
    if not candidates:
        log("round: no fresh candidates - all IPs already used on all target posts; sleeping before retry")
        sleep_interruptible(args.interval)
        return

    verified = verify_pool_impl(candidates, probe_channel, probe_post,
                                args.probe_embed_only, args.pool_target,
                                args.workers, args.timeout)
    if verified:
        write_pool(verified, Path(args.pool_file))
        log(f"pool: wrote {len(verified)} verified proxies to {args.pool_file}")
    if STOP.is_set() or args.dry_run:
        log("round: dry-run or stopping - not firing views")
        return

    fired = state["fired"]
    for post in posts:
        if STOP.is_set():
            break
        # Fresh = this IP has never been fired at this exact channel/post.
        fresh = [c for c in verified
                 if fire_key(c["ip"], args.channel, post) not in fired]
        spent = len(verified) - len(fresh)
        log(f"fire: {len(fresh)} fresh IPs for {args.channel}/{post} "
            f"({spent} already-used IPs skipped via state.json)")
        if not fresh:
            continue

        before = tg_clean.read_counter(args.channel, post)
        log(f"fire: [{args.channel}/{post}] counter before = {before}  -> firing {len(fresh)} proxies (max {args.workers} concurrent)")
        ok = fail = 0
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            fut2cand = {ex.submit(tg_clean.attempt_view, args.channel, post, c["url"]): c
                        for c in fresh}
            for fut in as_completed(fut2cand):
                cand = fut2cand[fut]
                try:
                    status, detail = fut.result()
                except Exception as e:
                    status, detail = "fail", f"{type(e).__name__}: {str(e)[:80]}"
                # Record EVERY attempt (ok or fail): a fail may still have reached
                # /v/, and re-burning the same IP adds ~0 anyway. Persist eagerly.
                fired[fire_key(cand["ip"], args.channel, post)] = now_iso()
                save_state(state)
                if status == "ok":
                    ok += 1
                    log(f"fire: [{args.channel}/{post}] [OK] {cand['url']} - {detail}")
                else:
                    fail += 1
                    log(f"fire: [{args.channel}/{post}] [FAIL] {cand['url']} - {detail}")
                if STOP.is_set():
                    break
        log(f"fire: round {round_no} ({args.channel}/{post}) accepted {ok}/{len(fresh)} (fail {fail})")
        for wait in (5, 15, 30):
            if STOP.is_set():
                break
            sleep_interruptible(wait)
            if STOP.is_set():
                break
            now = tg_clean.read_counter(args.channel, post)
            log(f"counter: [{args.channel}/{post}] +{wait}s readback = {now} (before {before})")
            if now != before:
                break


def sleep_interruptible(seconds):
    STOP.wait(timeout=max(0, seconds))


def main():
    global STATE_PATH

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--channel", required=True, help="target channel username")
    ap.add_argument("--post", default=None,
                    help="target post number/id (or comma-separated list, e.g. 1,2,3)")
    ap.add_argument("--posts", nargs="+", default=None,
                    help="multiple target post numbers/ids in the same channel (e.g. --posts 1 2 3)")
    ap.add_argument("--rounds", type=int, default=0,
                    help="number of harvest->verify->fire rounds (0 = forever)")
    ap.add_argument("--interval", type=float, default=300,
                    help="seconds to sleep between rounds (default 300)")
    ap.add_argument("--pool-target", type=int, default=60,
                    help="verified proxies to collect per round (0 = verify all candidates)")
    ap.add_argument("--max-candidates", type=int, default=400,
                    help="max harvested candidates to probe per round (0 = all)")
    ap.add_argument("--workers", type=int, default=25)
    ap.add_argument("--timeout", type=int, default=12)
    ap.add_argument("--pool-file", default=str(POOL_PATH))
    ap.add_argument("--state-file", default=str(STATE_PATH),
                    help="override state.json path (used in tests)")
    ap.add_argument("--probe-embed-only", action="store_true",
                    help="verify = embed fetch only (no /v/ call). Cheap; does not "
                         "spend the IP's one-shot on the probe target.")
    ap.add_argument("--dry-run", action="store_true",
                    help="harvest + verify only; never fire views (also skips state writes for fires)")
    ap.add_argument("--max-runtime-minutes", type=float, default=0,
                    help="stop cleanly after N minutes (0 = no limit; useful for CI 6h cap)")
    ap.add_argument("--max-round-seconds", type=float, default=None,
                    help="test hook: cap wall time per round for smoke tests")
    args = ap.parse_args()

    args.parsed_posts = parse_posts(args.post, args.posts)
    if not args.parsed_posts:
        ap.error("provide --post or --posts with at least one post id")

    STATE_PATH = Path(args.state_file)
    state = load_state()
    posts_label = ",".join(args.parsed_posts)
    log(f"start: target {args.channel}/[{posts_label}] rounds={args.rounds or 'forever'} "
        f"interval={args.interval}s pool_target={args.pool_target} "
        f"probe={'embed-only' if args.probe_embed_only else 'full-flow'} dry_run={args.dry_run}"
        + (f" max_runtime={args.max_runtime_minutes}m" if args.max_runtime_minutes else ""))
    log(f"state: {len(state['fired'])} (ip|channel|post) entries already recorded in {STATE_PATH}")

    def _stop(sig, frame):
        log("signal received - finishing in-flight batch, then exiting")
        STOP.set()
    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    start_ts = time.time()
    max_runtime_sec = args.max_runtime_minutes * 60.0 if args.max_runtime_minutes > 0 else 0.0
    round_no = 0
    try:
        while not STOP.is_set():
            if max_runtime_sec and (time.time() - start_ts) >= max_runtime_sec:
                log(f"done: reached max-runtime-minutes ({args.max_runtime_minutes}m), exiting cleanly")
                break
            round_no += 1
            r0 = time.time()
            log(f"=== round {round_no} ===")
            try:
                run_round(args, state, round_no)
            except Exception as e:
                log(f"round {round_no} error (continuing): {type(e).__name__}: {e}")
            finally:
                save_state(state)
            if args.max_round_seconds:
                # smoke-test hook: behave as if the round took this long
                time.sleep(min(0.1, args.max_round_seconds))
            if args.rounds and round_no >= args.rounds:
                log(f"done: completed {round_no} round(s)")
                break
            if max_runtime_sec and (time.time() - start_ts + args.interval) >= max_runtime_sec:
                log(f"done: approaching max-runtime-minutes ({args.max_runtime_minutes}m), exiting cleanly")
                break
            if not STOP.is_set():
                log(f"sleeping {args.interval}s until next round (Ctrl-C to stop)")
                sleep_interruptible(args.interval)
    finally:
        save_state(state)
        log(f"exit: state saved ({len(state['fired'])} fired entries), rounds={round_no}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
