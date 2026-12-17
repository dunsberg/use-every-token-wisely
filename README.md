# ⚡Use Every Token Wisely⚡

A small desktop widget that shows your AI usage quotas for Claude, ChatGPT, ZCode, Kimi, and Antigravity — so you have a rough idea of how much you have left before the next reset.

It's a personal project, fairly rough around the edges, but it works for my daily use. Feel free to try it or adapt it.

![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue)
![PySide6](https://img.shields.io/badge/GUI-PySide6-green)
![License: MIT](https://img.shields.io/badge/License-MIT-yellow)
![Windows](https://img.shields.io/badge/platform-Windows-blue)
![macOS](https://img.shields.io/badge/platform-macOS-silver)

![Screenshot](docs/widget-2026-12-16.png)

## Privacy

The widget runs locally. It reads credentials from each tool's own config files (the same files already on your disk) and connects only to the official provider endpoints to check quotas. No third-party servers, no telemetry, no tracking. Your keys don't leave your machine.

## Getting Started

```bash
git clone https://github.com/dunsberg/use-every-token-wisely.git
cd use-every-token-wisely
pip install -r requirements.txt
python main.py                     # python3 on Mac
```

For step-by-step instructions, desktop shortcuts, and boot auto-launch, see **[INSTALL.md](INSTALL.md)**.

## What It Does

- Shows usage windows for each service with reset countdowns (e.g. "resets in 3h 24m")
- Refreshes automatically every 5 minutes (manual refresh via right-click)
- System tray icon — find the widget after minimizing all windows
- Translucent, frameless, stays on top (toggleable) — drag it wherever you want
- Collapsible cards — hide services you don't use
- Percentage text turns red when you're below 10% remaining
- Credits balance shown for Claude, ChatGPT, and Antigravity when available

## Supported Services

| Service | Status | How It Reads Quotas |
|---------|--------|---------------------|
| **Claude** | Working | claude.ai OAuth usage API using credentials from local files |
| **ChatGPT** | Working | ChatGPT codex/usage API using the OAuth token from `~/.codex/auth.json` |
| **ZCode** | Working | BigModel quota API using the API key from `~/.zcode/v2/config.json` |
| **Kimi** | Working | Kimi membership API using the access token from `~/.kimi-desktop/` |
| **Antigravity** | Working | Antigravity's local language server (localhost) — the same data its usage popover shows |

No API keys to configure — credentials are read from each tool's existing local install.

## Usage

- **Drag** to move the widget (position is saved)
- **Right-click** for menu: refresh, collapse/expand services, launch on startup, always on top, about, quit
- **System tray icon** (lightning bolt) — double-click to show the widget if it's hidden

## Requirements

- Python 3.12+ and PySide6
- Windows or macOS
- At least one of the supported tools installed and logged in

## Known Limitations

- Claude's API is behind Cloudflare; occasional failures can happen, but the widget retries automatically
- Antigravity quota needs the Antigravity app to be running (the widget reads its local language server)
- Codex's rate limit structure has changed over time; the widget adapts but may miss windows if the API changes again
- macOS support is implemented but not as thoroughly tested as Windows

Contributions and bug reports are welcome at the [issues page](https://github.com/dunsberg/use-every-token-wisely/issues).

## Recent Update

**Dec 2026** — A slimmer widget and Google support. The title and countdown lines are gone and the layout is tighter (~19% shorter); Trae is out and Antigravity (Gemini) takes its place, reading quota straight from its local language server — including third-party Claude/GPT windows (CG rows), plan, and prompt/flow credits; plan names now sit right beside each service name (Kimi's new Omni tier included); and an always-on-top toggle was added to the right-click menu, with a follow-up fix so the widget reliably returns to the front even when other topmost windows cover it. All progress bars now share one uniform label slot and line up pixel-perfectly across cards (Kimi "Total" → "30d", Antigravity "CG 5h" → "CG5"), and the window corners are now properly rounded via the Windows 11 DWM API (Windows 10 keeps square corners). On Windows the widget now runs under a renamed interpreter copy (`UseEveryTokenWisely.exe`), so Task Manager shows it by its own name instead of just another "Python".

## License

MIT — see [LICENSE](LICENSE)
