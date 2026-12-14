#!/usr/bin/env python3
"""
Interactive Telegram View Increaser Panel
Run: python3 tg_panel.py
"""
import sys
import os
import subprocess
import time
from pathlib import Path

# Add current dir to path for imports
sys.path.insert(0, str(Path(__file__).parent))

from tg_clean import attempt_view, read_counter
from proxy_system import load_state, parse_posts, read_pool

BASE_DIR = Path(__file__).resolve().parent
POOL_FILE = BASE_DIR / "proxies.txt"

# ─── ANSI Colors ───
class C:
    R = '\033[91m'   # red
    G = '\033[92m'   # green
    Y = '\033[93m'   # yellow
    B = '\033[94m'   # blue
    M = '\033[95m'   # magenta
    C = '\033[96m'   # cyan
    W = '\033[97m'   # white
    D = '\033[90m'   # dim
    X = '\033[0m'    # reset
    BOLD = '\033[1m'

def clear():
    os.system('clear' if os.name == 'posix' else 'cls')

def banner():
    print(f"""
{C.C}{C.BOLD}╔══════════════════════════════════════════════════════════╗
║     Telegram Post View Increaser — Interactive Panel    ║
╚══════════════════════════════════════════════════════════╝{C.X}
    """)

def input_with_default(prompt, default="", required=False):
    while True:
        if default:
            s = input(f"{C.C}{prompt} {C.D}[{default}]{C.X}: ").strip()
            val = s if s else default
        else:
            val = input(f"{C.C}{prompt}{C.X}: ").strip()
        if val or not required:
            return val
        print(f"{C.R}Value cannot be empty.{C.X}")

def input_int(prompt, default, minimum=0):
    while True:
        raw = input_with_default(prompt, str(default))
        try:
            val = int(raw)
            if val < minimum:
                print(f"{C.R}Please enter a number >= {minimum}.{C.X}")
                continue
            return val
        except ValueError:
            print(f"{C.R}Please enter a valid integer.{C.X}")

def confirm(prompt, default=True):
    suffix = "Y/n" if default else "y/N"
    s = input(f"{C.Y}{prompt} {C.D}[{suffix}]{C.X}: ").strip().lower()
    if not s:
        return default
    return s[0] == 'y'

def mode_read_counter():
    clear(); banner()
    print(f"{C.BOLD}📊  Check Current View Count{C.X}\n")
    channel = input_with_default("Channel username (e.g., qqby8bitsoftworks)", required=True)
    post = input_with_default("Post number", "1", required=True)
    print()
    url = f"https://t.me/{channel}/{post}"
    print(f"{C.C}Checking {url}...{C.X}\n")
    try:
        count = read_counter(channel, post)
        print(f"\n{C.G}✅ Current view count: {C.BOLD}{count}{C.X}")
    except Exception as e:
        print(f"\n{C.R}❌ Error: {e}{C.X}")
    input(f"\n{C.D}Press Enter to continue...{C.X}")

def mode_single_shot():
    clear(); banner()
    print(f"{C.BOLD}🎯  Single Shot — One attempt per proxy{C.X}\n")
    channel = input_with_default("Channel username", required=True)
    posts_raw = input_with_default("Post number(s) (e.g., 1 or 1,2,3)", "1", required=True)
    posts = parse_posts(posts_raw)
    limit = input_with_default("Max proxies to use (blank = all)", "")
    limit = int(limit) if limit.isdigit() else None
    print()
    print(f"{C.C}Loading proxies...{C.X}")
    proxies = read_pool(POOL_FILE)
    if limit:
        proxies = proxies[:limit]
    
    if not proxies:
        print(f"{C.R}No proxies available. Run 'Refresh Proxy Pool' first.{C.X}")
        input(f"\n{C.D}Press Enter...{C.X}")
        return
    
    print(f"{C.C}Running single-shot on {channel}/{','.join(posts)} with {len(proxies)} proxies...{C.X}\n")
    
    ok = fail = 0
    for post in posts:
        if len(posts) > 1:
            print(f"{C.BOLD}--- Post {channel}/{post} ---{C.X}")
        for i, proxy in enumerate(proxies, 1):
            print(f"{C.D}[{i}/{len(proxies)}] {proxy}{C.X}", end=" ")
            try:
                status, detail = attempt_view(channel, post, proxy)
                if status == "ok":
                    print(f"{C.G}✅ OK ({detail}){C.X}")
                    ok += 1
                else:
                    print(f"{C.R}❌ FAIL ({detail}){C.X}")
                    fail += 1
            except Exception as e:
                print(f"{C.R}❌ ERROR: {e}{C.X}")
                fail += 1
    
    print(f"\n{C.BOLD}Done: {C.G}{ok} OK{C.X} / {C.R}{fail} FAIL{C.X}")
    input(f"\n{C.D}Press Enter to continue...{C.X}")

def mode_continuous():
    clear(); banner()
    print(f"{C.BOLD}🔄  Continuous Mode — Runs until stopped{C.X}\n")
    channel = input_with_default("Channel username", required=True)
    posts_raw = input_with_default("Post number(s) (e.g., 1 or 1,2,3)", "1", required=True)
    posts_arg = ",".join(parse_posts(posts_raw))
    pool_target = input_int("Proxies per round", 40, minimum=1)
    max_candidates = input_int("Max candidates to probe per round (0 = all)", 0, minimum=0)
    delay = input_int("Delay between rounds (seconds)", 120, minimum=0)
    probe_only = confirm("Use embed-only probe (doesn't burn views during verify)?", True)
    print()
    print(f"{C.Y}Starting continuous mode... Press Ctrl+C to stop.{C.X}\n")
    print(f"{C.D}Channel: {channel} | Posts: {posts_arg} | Pool/round: {pool_target} | Delay: {delay}s{C.X}\n")
    
    cmd = [
        sys.executable, "proxy_system.py",
        "--channel", channel,
        "--post", posts_arg,
        "--rounds", "0",
        "--pool-target", str(pool_target),
        "--max-candidates", str(max_candidates),
        "--interval", str(delay),
    ]
    if probe_only:
        cmd.append("--probe-embed-only")
    
    try:
        subprocess.run(cmd, cwd=Path(__file__).parent)
    except KeyboardInterrupt:
        print(f"\n{C.Y}Stopped by user.{C.X}")
    except Exception as e:
        print(f"\n{C.R}Error: {e}{C.X}")
    input(f"\n{C.D}Press Enter to continue...{C.X}")

def mode_refresh_pool():
    clear(); banner()
    print(f"{C.BOLD}🔄  Refresh Proxy Pool{C.X}\n")
    want = input_int("How many working proxies to find", 60, minimum=1)
    workers = input_int("Parallel workers", 25, minimum=1)
    timeout = input_int("Timeout per proxy (seconds)", 12, minimum=1)
    print()
    print(f"{C.C}Fetching and verifying {want} proxies...{C.X}\n")
    
    cmd = [
        sys.executable, "gen_from_proxygenerator.py",
        "--all-json", "https://raw.githubusercontent.com/proxygenerator1/ProxyGenerator/main/ALL/all.json",
        "--want", str(want),
        "--workers", str(workers),
        "--timeout", str(timeout),
    ]
    try:
        proc = subprocess.run(cmd, cwd=BASE_DIR)
        if proc.returncode == 0:
            print(f"\n{C.G}✅ Pool refreshed.{C.X}")
        else:
            print(f"\n{C.R}❌ Pool refresh failed (exit code {proc.returncode}).{C.X}")
    except Exception as e:
        print(f"\n{C.R}Error: {e}{C.X}")
    input(f"\n{C.D}Press Enter to continue...{C.X}")

def mode_show_pool():
    clear(); banner()
    print(f"{C.BOLD}📋  Current Proxy Pool{C.X}\n")
    proxies = read_pool(POOL_FILE)
    if not proxies:
        print(f"{C.Y}(empty — run 'Refresh Proxy Pool'){C.X}")
    else:
        print(f"{C.C}Total: {len(proxies)} proxies{C.X}\n")
        for i, p in enumerate(proxies, 1):
            print(f"  {i:3d}. {p}")
    input(f"\n{C.D}Press Enter to continue...{C.X}")

def mode_show_state():
    clear(); banner()
    print(f"{C.BOLD}🗃️  Fired IP State (which IPs already used on which post){C.X}\n")
    state = load_state()
    if not state.get("fired", {}):
        print(f"{C.Y}(no state recorded yet){C.X}")
    else:
        for key, ts in sorted(state["fired"].items()):
            parts = key.split("|", 2)
            if len(parts) == 3:
                ip, ch, pst = parts
                print(f"  {ch}/{pst}  ←  {ip}  ({ts})")
            else:
                print(f"  {key}  ({ts})")
    input(f"\n{C.D}Press Enter to continue...{C.X}")

def main():
    modes = [
        ("1", "🔍  Check current view count", mode_read_counter),
        ("2", "🎯  Single shot (one run, all proxies)", mode_single_shot),
        ("3", "🔄  Continuous mode (runs forever)", mode_continuous),
        ("4", "🔄  Refresh proxy pool", mode_refresh_pool),
        ("5", "📋  Show current proxy pool", mode_show_pool),
        ("6", "🗃️  Show fired IP state", mode_show_state),
        ("q", "❌  Quit", None),
    ]
    
    while True:
        clear(); banner()
        print(f"{C.BOLD}Select a mode:{C.X}\n")
        for key, desc, _ in modes:
            print(f"  {C.C}{key}{C.X}) {desc}")
        print()
        choice = input(f"{C.Y}Choice: {C.X}").strip().lower()
        
        if choice == 'q':
            print(f"\n{C.G}Bye!{C.X}")
            break
        
        for key, desc, fn in modes:
            if choice == key and fn:
                fn()
                break
        else:
            print(f"{C.R}Invalid choice.{C.X}")
            time.sleep(0.5)

if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print(f"\n{C.Y}Interrupted.{C.X}")
    except Exception as e:
        print(f"\n{C.R}Fatal error: {e}{C.X}")
        import traceback
        traceback.print_exc()
