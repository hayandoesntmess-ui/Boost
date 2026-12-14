# Telegram Post View Simulator - Cleaned Version

[![GitHub License](https://img.shields.io/github/license/djxda/telegram-views-increaser?style=flat-square)](https://github.com/djxda/telegram-views-increaser/blob/main/LICENSE)
[![Python Version](https://img.shields.io/badge/python-3.8+-blue.svg?style=flat-square)](https://img.shields.io/badge/python-3.8+-blue.svg?style=flat-square)

A lightweight Python utility demonstrating HTTP requests, session handling, and proxy routing interaction with public Telegram channel post endpoints. **This script is for educational purposes only.**

> **Disclaimer:** This project is intended strictly for educational purposes, network request analysis, and learning how proxy rotation works in Python. Do not use this tool to violate Telegram's Terms of Service or artificially inflate engagement metrics.

## Features

- **Proxy Routing:** Routes HTTP requests through a user-supplied list of HTTP proxies (`proxies.txt`).
- **Lightweight Execution:** Minimal resource footprint, designed to run smoothly with Python 3.8+.
- **Simple CLI Interface:** Run directly from the command line with target channel and post arguments.
- **Fixed & Cleaned:** Removed broken runtime pip installs, non-existent imports, and variable shadowing bugs.

## Prerequisites

- **Python 3.8** or higher
- The `requests` module (pre-installed in most environments)
- A valid list of HTTP proxies in `proxies.txt`

## How It Works (Educational)

1. Reads proxies from `proxies.txt`
2. Fetches initial data from `https://t.me/{channel}/{post}?embed=1` through each proxy
3. Extracts a view key and session cookie from the response
4. Sends a second request with the extracted key to register a "view"
5. Runs multi-threaded (configurable) to process proxies concurrently

## Usage

```bash
python3 tg_clean.py <channel> <post_number>
```

Example: `python3 tg_clean.py mychannel 42` (targets `https://t.me/mychannel/42?embed=1`)

`proxies.txt` should contain one HTTP/HTTPS proxy per line:
```
http://1.2.3.4:8080
http://user:pass@5.6.7.8:3128
https://9.10.11.12:8080
```

## Cleaned Bug Fixes (vs Original)

| Original Issue | Fix |
|---|---|
| `subprocess.call(["pip", "install", ...])` at runtime | Removed - `requests` should be pre-installed |
| `package_url` undefined variable | Removed - not needed |
| `import pyboost` (non-existent module) | Removed |
| `list` variable shadows built-in | Renamed to avoid conflict |

## Ethical Use

This script demonstrates Python networking concepts including:
- HTTP request handling with `requests`
- Proxy configuration and rotation
- Threading and concurrent execution
- Cookie and header management

**Do not use this to artificially inflate view counts on real channels.** Artificially inflating engagement metrics violates platform Terms of Service and can be considered fraud.