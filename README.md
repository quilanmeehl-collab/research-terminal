# Research Terminal

A free, Bloomberg-style research terminal that runs on your own computer. Search any company, then flip through its overview, chart, financials, peers, valuation, estimates, news, insiders, holders, options and SEC filings. Also: market overview, idea screens, economy, yield curve, portfolio, phone price alerts.

Everything uses free data (Yahoo Finance, SEC EDGAR, U.S. Treasury, New York Fed, BLS, OpenBB). No accounts, no keys, no cost. Your portfolio, notes and settings stay on your computer.

**For research and education only. Not financial advice. Free data can be delayed or wrong.**

## Install

1. Click the green **Code** button on this page, then **Download ZIP**. Unzip it somewhere you will find again.
2. **Windows:** double-click `install_windows.bat`.
   **Mac:** right-click `install_mac.command`, choose Open, then Open again. (Or in Terminal: `bash install_mac.command`.)
3. Wait 5 to 10 minutes. Your browser opens the terminal by itself.

You need Python 3.10 to 3.13. If it is missing, the installer opens the download page for you.

Next time, double-click `start_terminal.bat` (Windows) or `start_mac.command` (Mac).

## Use it

Type a company name in the search box and press Enter. Type `/help` for the full guide, and `/support` to send a bug report or idea.

## Update

When the terminal shows **Update available**, close its window and double-click `update_windows.bat` or `update_mac.command`.

## Stuck? Let your AI assistant install it

Paste this into Claude Code (or another coding assistant) from an empty folder:

```
Install the Research Terminal from https://github.com/quilanmeehl-collab/research-terminal on this computer.
1. Download or clone the repo into a folder called research-terminal in my home directory.
2. Make sure Python 3.10 to 3.13 is installed (3.12 preferred). If it is missing, tell me how to install it and wait.
3. In that folder create a virtual environment named .venv and run: pip install -r requirements.txt
4. Copy settings.example.txt to settings.txt and portfolio.example.csv to portfolio.csv if they do not exist.
5. Start it with: .venv/bin/python server.py (Mac/Linux) or .venv\Scripts\python.exe server.py (Windows), then open http://127.0.0.1:8765
6. If a package fails to install, show me the error, fix it, and continue. Do not change any files other than in that folder.
When it is running, tell me how to start it again next time.
```

## Host it for a group

Want one copy on a server with sign-in, where every person gets a private portfolio, trade journal, watchlist, notes and alerts? See [HOSTING.md](HOSTING.md).
