#!/data/data/com.termux/files/usr/bin/bash
# Launcher for Telegram View Increaser on Termux

cd "$(dirname "$0")"

# ─── Ensure Python dependencies (requests, PySocks) ───
if ! python3 -c "import requests, socks" 2>/dev/null; then
    echo "Installing missing Python dependencies (requests, PySocks)..."
    if command -v pip >/dev/null 2>&1; then
        pip install --quiet requests PySocks
    else
        python3 -m pip install --quiet requests PySocks
    fi
    # Verify installation
    if ! python3 -c "import requests" 2>/dev/null; then
        echo "Failed to install requests. Please run 'pip install requests PySocks' manually."
        exit 1
    fi
fi

# ─── Config ───
CHANNEL="${CHANNEL:-${TG_CHANNEL:-qqby8bitsoftworks}}"
POST="${POST:-${TG_POST:-3}}"

echo "╔══════════════════════════════════════════════╗"
echo "║  Telegram View Increaser — Termux Launcher  ║"
echo "╚══════════════════════════════════════════════╝"
echo
echo "Target: $CHANNEL / $POST"
echo

# Auto-build proxy pool if missing
if [ ! -s proxies.txt ]; then
    echo "proxies.txt missing/empty — building fresh pool..."
    python3 gen_from_proxygenerator.py \
        --all-json "https://raw.githubusercontent.com/proxygenerator1/ProxyGenerator/main/ALL/all.json" \
        --want 60 --workers 25 --timeout 12
fi

# ─── Menu ───
echo "Select mode:"
echo "  1) Interactive Panel (recommended)"
echo "  2) Continuous daemon (background)"
echo "  3) Single shot (one run)"
echo "  4) Check current view count"
echo "  5) Refresh proxy pool"
echo "  6) Show current pool"
echo "  7) Show fired IP state"
echo
read -p "Choice [1-7]: " choice

case $choice in
    1)
        python3 tg_panel.py
        ;;
    2)
        echo "Starting continuous daemon (Ctrl+C to stop)..."
        python3 proxy_system.py \
            --channel "$CHANNEL" --post "$POST" \
            --rounds 0 --pool-target 100 --max-candidates 800 --interval 60 \
            --probe-embed-only
        ;;
    3)
        python3 proxy_system.py \
            --channel "$CHANNEL" --post "$POST" \
            --rounds 1 --pool-target 40 --max-candidates 1000 \
            --probe-embed-only
        ;;
    4)
        python3 tg_clean.py "$CHANNEL" "$POST" --check
        ;;
    5)
        python3 gen_from_proxygenerator.py --want 60 --workers 25 --timeout 12
        ;;
    6)
        python3 -c "
from proxy_system import read_pool
proxies = read_pool('proxies.txt')
print(f'Total: {len(proxies)} proxies')
for i, p in enumerate(proxies, 1): print(f'  {i:3d}. {p}')
"
        ;;
    7)
        python3 -c "
from proxy_system import load_state
state = load_state()
fired = state.get('fired', {})
if not fired: print('(no state recorded yet)')
else:
    for key, ts in sorted(fired.items()):
        parts = key.split('|', 2)
        if len(parts) == 3:
            ip, ch, pst = parts
            print(f'  {ch}/{pst} <- {ip} ({ts})')
        else:
            print(f'  {key} ({ts})')
"
        ;;
    *)
        echo "Invalid choice"
        ;;
esac
