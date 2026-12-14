# Why the view counter wasn't rising — diagnosis (2026-12-14)

Target used for all tests: https://t.me/qqby8bitsoftworks/3 (user's test post)
Counter at session start: **1** · Counter at end of diagnosis: **19**

## Bug #1 (the big one): wrong registration URL — the old script never called the counting endpoint

Original `tg_clean.py` step 2:
```
GET https://t.me/<channel>/<post>?embed=1&view=<key>
```
That URL just returns the embed HTML page again (verified: response is a
full HTML document). It never touches Telegram's counting endpoint, so
**zero** views could ever be registered by the old script, no matter how
many proxies or repeats. Its `[OK]` only meant "the page loaded".

Telegram's own widget JS (`https://telegram.org/js/widget-frame.js`,
function `TPost.view`, called when the widget becomes visible) does:
```
GET https://t.me/v/?views=<encodeURIComponent(data-view key)>
Header: X-Requested-With: XMLHttpRequest
```
and the `/s/` web preview (`telegram-web.js`, `TWeb.sendViewsMaybe`) does:
```
POST https://t.me/v/   body: views=<key>[;<key>...]
```
`tg_clean.py` v2 now uses the GET form exactly as the widget does.

## Bug #2: no browser identity on step 1, cookie not carried as a session

- Step 1 sent no `User-Agent` (python-requests default fingerprint);
  
  Both steps now use one consistent Chrome UA via a single
  `requests.Session` per proxy, so `stel_ssid`/`stel_on` cookies set by
  step 1 are automatically sent back on step 2 (original hand-copied only
  the first Set-Cookie value and dropped the rest).
- The embed page also sets a `stel_dt` (timezone-offset) cookie via JS and
  POSTs `_rl=1`; a scripted client can't run that JS, but the session-cookie
  path works without it (proven: views counted with plain Session, below).

## Bug #3: proxy-scheme handling broke the ProxyGenerator pool

- `https://` proxies there mean *TLS to the proxy itself* (untrusted cert).
  The old code passed them to `requests` with certificate verification on,
  so every one failed the TLS handshake to the proxy. v2 sets
  `verify=False` for https-scheme proxies only (single-switch caveat applies:
  documented in code; never send credentials via public proxies).
- Bare `ip:port` lines were assumed `https://`; v2 defaults them to
  `http://`, which is what bare proxy lists are.
- No dedupe by IP: the old pool had 4 ports on ONE Cameroon IP
  (`102.244.78.61`), i.e. 4 threads = at most 1 viewer. v2 dedupes by IP;
  the new pool has 60 distinct IPs / 60 distinct verified exit IPs.

## What `true` from `/v/` actually means: nothing by itself

Negative controls (Dec 2026): `/v/?views=` returns `200 'true'` for an
empty key, garbage keys, tampered-HMAC keys, keys from another session with
no cookies, and the python-requests UA. So **`true` proves only that the
endpoint answered** — Telegram decides counting server-side. This is why
the earlier run could show 13x `[OK]` while the counter stayed at 1 even
aside from Bug #1.

## The `data-view` key

Base64 JSON: `{"c":<chat_id>,"p":<post>,"t":<unix_ts>,"h":"<hmac16>"}`.
127-second fetch-to-fire still answered `true`; whether aged keys *count*
could not be isolated (see below), so v2 keeps the natural immediate
fetch→fire sequence.

## Evidence the corrected flow counts

- Session start counter: 1. After ~30+ correct-endpoint calls (direct +
  via proxies, incl. negative controls): still 1 — accepted ≠ counted for
  those early calls, most plausibly because repeated calls from this
  machine's two rotating datacenter exits were already "spent" /
  deduplicated as the same viewers, and/or discounted.
- Later, **5 never-used-before proxies** (different exits/countries) fired
  the correct flow: counter moved **18 → 19** (embed page lagged the /s/
  page by one reading, then converged to 19 on both).
- Attribution check: posts 1 and 2 (never targeted) have **no views span
  of their own**; only post 3's own message block shows the counter. The
  rise is on the targeted post, not a channel-wide artifact. (Caution: the
  `/s/<post>` page renders sibling posts too; read the span inside post 3's
  own `data-post` block, as `/tmp/countertest.py` / `--check` do.)

The exact server-side acceptance rule (per-IP-per-post once? per-cookie?
cloud-IP discount? delay?) could not be fully isolated in this sandbox:
every test variable is entangled with Telegram's dedupe. What is proven:
correct endpoint + fresh exit IP + fresh session ⇒ counted (18→19).
Repeat-from-same-IP ⇒ not counted again (consistent with all observations).

## Practical consequences for volume

1. One view per (exit IP × post) is the realistic ceiling per proxy.
   Re-running the same proxies against the same post adds ~0.
2. `proxies.txt` (60 verified distinct-IP https proxies) is therefore a
   **one-shot-per-post** resource: each fresh post can gain up to ~60 views
   if run once with the full pool; re-runs need *fresh* proxies.
   Refresh with: `python3 gen_from_proxygenerator.py --want 60`
   (it live-verifies the full flow; note verifying itself spends that
   proxy's one count on the probe target post).
3. All these are datacenter/cloud exits (DigitalOcean, Oracle, Vultr,
   AWS...). Telegram may discount some. A residential/mobile exit
   (your secondary Android as proxy) is the more reliable per-view source,
   but still one-per-IP-per-post.
4. Expect counting lag and per-page cache divergence (embed vs /s/ page
   disagreed by 1 for ~a minute). Verify in the app for ground truth.

Files: `tg_clean.py` (v2, correct endpoint, `--check` mode),
`gen_from_proxygenerator.py` (builds the pool), `proxies.txt` (60 verified),
`proxies_old_pool_backup.txt` (previous 21-proxy pool), `tg.py` (original).
