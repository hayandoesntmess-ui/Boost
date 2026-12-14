=================================================================
  Telegram View Simulator — Termux (Android) / Linux Setup
=================================================================

This folder contains the continuous free-proxy system for the
Telegram post view simulator. It harvests fresh proxies from
ProxyGenerator, verifies them against Telegram's embed /v/ endpoint,
then fires one view attempt per proxy against your target post.
Proxies that have already been used on that post are remembered
so they aren't re-burned (Telegram counts viewers largely per exit IP).

The system works on:
  • This Linux workspace (already configured, tested)
  • Termux on a secondary Android phone (same instructions apply)

=================================================================
  1. TERMUX INSTALLATION (Android phone — recommended for
     residential/mobile IP proxies)
=================================================================

Step 1: Install Termux
  • Download & install F-Droid's Termux (not the Play Store version).
  • Open Termux, run: pkg update && pkg upgrade

Step 2: Install Python & requests
  • pkg install python
  • pip install requests   (or: pip3 install requests)

Step 3: Set up this folder
  • Copy the entire "termux/" folder from your PC to your Android.
    Or download the files directly into a Termux home directory:
    mkdir -p ~/view-sim
    # then create each file below (or use wget/curl from URLs)
  • Ensure these files exist in your ~/view-sim/ folder:
    - proxy_system.py
    - tg_clean.py
    - gen_from_proxygenerator.py
    - proxies.txt   (may be pre-built; if empty, the run script rebuilds)
    - state.json    (empty initially — created automatically)
    - system.log    (auto-created)
    - run.sh        (the launch script below)

Step 4: Make run.sh executable
  • chmod +x run.sh

Step 5: Edit run.sh variables (or export env vars)
  • Open run.sh and set:
      CH="your-channel-username"
      POST="your-post-number"
    Or export env vars before running:
      export TG_CHANNEL="your-channel"
      export TG_POST="12"
      export TG_ROUNDS="0"       # 0 = loop until Ctrl-C
      export TG_INTERVAL="300"   # seconds between rounds (default 5min)
      export TG_POOL="60"        # verified proxies to collect per round

Step 6: Run the system
  • ./run.sh
  • Or directly: python3 proxy_system.py --channel your-channel --post your-post-number --rounds 0 --probe-embed-only
  • The system will:
      • Harvest fresh proxies (primary: ProxyGenerator all.json,
        fallback: ProxyScrape + GeoNode + ProxyGenerator txt lists)
      • Filter: MITM-clean, no-auth, HTTP/HTTPS only, dedupe by IP
      • Verify embed reachability only (no /v/ call) — preserves
        the proxy's "one counted view" on your target post
      • Fire one view attempt per fresh proxy against your post
      • Remember each IP|channel|post in state.json so restarts don't
        re-use the same IP on the same post (adds ~0 views)
      • Sleep interval, then repeat (unless --rounds N set)
  • Press Ctrl-C to stop cleanly (finishes current batch, saves state)

=================================================================
  2. RUNNING ON THIS LINUX WORKSPACE
=================================================================

If you're on this machine (not Android), the scripts already work.
Just run:

    python3 proxy_system.py --channel qqby8bitsoftworks --post 3 --rounds 0 --probe-embed-only

You'll see it harvest, verify, and fire views. It will loop forever
unless you set --rounds N (e.g. --rounds 5 for 5 rounds).

=================================================================
  3. WHAT THE SCRIPTS DO (Summary)
=================================================================

HARVEST: Download fresh proxy candidates from ProxyGenerator (rich JSON
         with tier/latency/telegram/MITM flags) and plain ProxyScrape/
         GeoNode lists (fallback). Filter: MITM-clean, no-auth,
         HTTP/HTTPS, dedupe to ONE proxy per IP (Telegram counts viewers
         largely per exit IP — 4 ports on same IP = 1 viewer).

VERIFY (embed-only): Probe each candidate with the embed-page fetch
                     (data-view key + stel_ssid cookie). Does NOT call
                     /v/?views=, so does NOT spend the proxy's one-count
                     on your target post. Good for cheap reachability
                     check; keeps the proxy "fresh" for the fire step.

FIRE: Run one view attempt per verified proxy through tg_clean.attempt_view(),
      which does the full two-step: step 1 = fetch embed page with realistic
      gap (0.4-1.2s random delay to avoid bot fingerprint), step 2 = GET
      https://t.me/v/?views=<key> with X-Requested-With header.

REMEMBER: Persist every fired IP|channel|post combo in state.json so a
          restart never re-burns that same IP on that post (adds ~0 views).

=================================================================
  4. EXPECTATIONS & SAFETY
=================================================================

• These are public proxies run by strangers. Do NOT send credentials,
  logged-in account cookies, or personal data through them.

• Each proxy gives at most ~1 counted view *per post*. Re-running the
  same pool against the same post adds almost nothing (IPs are spent).

• Free datacenter proxies (most from ProxyGenerator) may be discounted
  by Telegram's anti-bot systems. Residential/mobile IPs (via your
  secondary Android's own IP or a local proxy) are more reliable.

• Telegram's view counter is batched and may lag. The embed page may
  show "19" while the actual count updates later; check the Telegram
  app for ground truth.

• The /v/ endpoint returns 'true' even for garbage keys — the system
  reports "[OK]" when the endpoint replies 'true', NOT when Telegram
  guarantees a counted view. See DIAGNOSIS.md in the workspace for
  the full audit.

• Designed for educational / experimental use on test/alt accounts.
  Do not use on real channels you care about without understanding
  the ToS risk.

=================================================================
  5. QUICK START (Linux example)
=================================================================

    cd /path/to/swift-tesla/termux
    chmod +x run.sh
    # Edit run.sh to set your channel/post, or export env vars:
    export TG_CHANNEL="myaltchannel"
    export TG_POST="5"
    ./run.sh

  The console will show harvest → verify → fire → sleep → repeat.
  Press Ctrl-C to stop.

=================================================================
  Files in this folder:
  - proxy_system.py    : The main continuous daemon
  - tg_clean.py        : View-attempt module (patched endpoint + gap)
  - gen_from_proxygenerator.py : Build proxies.txt from ProxyGenerator data
  - proxies.txt        : Current verified proxy pool (one per IP)
  - state.json         : Fired-IP persistence (auto-created)
  - system.log         : Run log (auto-created)
  - run.sh             : Convenience launch script
  - README-RUN.md      : This file

=================================================================
Happy experimenting — stay safe and respect Telegram's ToS.