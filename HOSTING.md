# Hosting one copy for many people

A personal install needs none of this. Hosted mode puts one copy on a server. People create an account with
a username and password, and each account has its own private portfolio, watchlist, notes and price alerts that
follow them to any device. Market data is cached and shared, so 100 people looking at the same ticker cause
one outside request.

## What you need (all free)

1. A Linux server that stays on (any small VPS). It runs the terminal and stores accounts and each account's data in `data/`.
2. A public https address. The server needs one of its own (Tailscale Funnel, or a domain with Caddy).
   If you want a `something.vercel.app` address on top, deploy the `deploy/vercel` folder to Vercel after putting
   the server's address in its `vercel.json`. Vercel then forwards everything to the server.

Accounts: passwords are stored only as salted scrypt hashes in `data/accounts.json`. There is no email, so each
person gets a recovery code when they sign up, and that code is the only way to reset a password. Back up `data/`.

## Install

```
git clone https://github.com/quilanmeehl-collab/research-terminal ~/research-terminal
cd ~/research-terminal
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp settings.example.txt settings.txt
```

Edit `settings.txt` yourself (never paste secrets into a chat):

```
EDGAR_IDENTITY=Your Name your@email
RT_MODE=hosted
PUBLIC_URL=https://YOUR-ADDRESS
RT_LOGIN=local
```

Run it as a service (`/etc/systemd/system/research-terminal.service`, replace USER):

```
[Unit]
Description=Research Terminal
After=network-online.target

[Service]
User=USER
WorkingDirectory=/home/USER/research-terminal
ExecStart=/home/USER/research-terminal/.venv/bin/python server.py
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

```
sudo systemctl daemon-reload && sudo systemctl enable --now research-terminal
```

The app listens on 127.0.0.1:8765 only. Put the https front door on top of it:

- Caddy: `YOUR-ADDRESS { reverse_proxy 127.0.0.1:8765 }`
- Tailscale Funnel: `tailscale funnel --bg 8765` (check `tailscale funnel --help` for your version)

## Updating

```
cd ~/research-terminal && git pull && .venv/bin/pip install -r requirements.txt -q && sudo systemctl restart research-terminal
```

User data lives in `data/users/` and is never touched by an update. Back that folder up.

## Limits to know about

- Prices come from Yahoo Finance through yfinance, which is meant for personal use. A shared server can be
  throttled or blocked by Yahoo without warning. If that happens, people can still use the install-your-own version.
- SEC, Treasury, NY Fed and BLS data are public.
- Each person is limited to 150 requests a minute by default (`RT_RATE_PER_MIN`).
- If Vercel sits in front of the server: the site's page is the same for everyone, so Vercel keeps a copy for a minute and answers from the
  copy nearest the visitor. Prices, accounts and trades are never kept there. `RT_EDGE_CACHE=off` turns this off.
- Vercel's free plan includes 1,000,000 requests and 100 GB a month and pauses the project when either runs out, so watch the Usage page before
  promoting the site to a big group. Tailscale Funnel has a bandwidth limit of its own that cannot be raised.
- `data/hot/` and `data/cache/` hold shared copies of public market data so pages open quickly. They rebuild themselves: leave them out of backups.
- Optional Supabase sign-in (email + password with email reset): `RT_LOGIN=supabase`, `SUPABASE_URL`, `SUPABASE_KEY` (the publishable key). In Supabase set Site URL to your address and add `https://YOUR-ADDRESS/login` to Redirect URLs.
- `RT_LOGIN=` (empty) means no sign-in: an account lives in the browser that made it. Clearing cookies loses access unless the person saved their private link.
- Optional Discord sign-in: set `RT_LOGIN=discord`, `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET` (discord.com/developers > OAuth2, redirect URL `https://YOUR-ADDRESS/auth/callback`). `DISCORD_GUILD_ID` limits it to one server.
- `RT_DEV_LOGIN=1` adds a test sign-in with no password. Never set it on a public server.
