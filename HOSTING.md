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
person gets a recovery code when they sign up, and that code is the only way to reset a password. See "Backup" below.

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
RT_WORKERS=3
RT_ALERT_TOPIC=
```

`RT_WORKERS` is how many web processes run (one per processor core, at most 3 or 4: each needs memory of its own). `RT_ALERT_TOPIC` is your own alarm: make up a
long name that nobody can guess, subscribe to it in the free ntfy app, and the site pushes to it when pages fail, a number on the site is off in the nightly check, Yahoo or the SEC is down for 15 minutes, the disk
gets full, the background work hung or the nightly prices did not come.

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
RestartSec=3
TimeoutStopSec=20
LimitNOFILE=65536
OOMPolicy=continue
MemoryHigh=6G
MemoryMax=7G

[Install]
WantedBy=multi-user.target
```

```
sudo systemctl daemon-reload && sudo systemctl enable --now research-terminal
```

Why these lines: every visitor needs an open file, and the usual limit of 1,024 is too low on a busy day (`LimitNOFILE`). When memory runs out, only the process that
took too much is started again, not the whole site (`OOMPolicy`). The two memory lines keep the site from pushing out everything else on the server: set them to about
two thirds and three quarters of what the machine has. After changing the file: `sudo systemctl daemon-reload && sudo systemctl restart research-terminal`.

The app listens on 127.0.0.1:8765 only. Put the https front door on top of it:

- Caddy: `YOUR-ADDRESS { reverse_proxy 127.0.0.1:8765 }`
- Tailscale Funnel: `tailscale funnel --bg 8765` (check `tailscale funnel --help` for your version)

## Behind Vercel: fetch data straight from the server (DIRECT_URL)

Vercel counts every request it passes on, and an open chart asks about twice a minute. With `DIRECT_URL` set, people still open and sign in at
`PUBLIC_URL`, but the page then fetches its data straight from the server's own address. Vercel only sees the page, sign-in, settings and the first few
requests of each visit.

1. Find the server's own address: `tailscale funnel status` (the `https://...ts.net` line that says "Funnel on"). It is the same one that stands in Vercel's `vercel.json`.
   With Caddy it is the address in your Caddyfile.
2. Add it to `settings.txt`, without a slash at the end, and restart: `DIRECT_URL=https://YOUR-SERVER.YOUR-TAILNET.ts.net`
3. Check it from any computer (put in both addresses):

```
curl -si -H "Origin: https://YOUR-ADDRESS" -H "Content-Type: text/plain" -d "{}" https://YOUR-SERVER.YOUR-TAILNET.ts.net/api/fn/_line
```

Right is `401` together with `access-control-allow-origin: https://YOUR-ADDRESS` and `vary: Origin`. A `403` means the Origin is not the one in `PUBLIC_URL`.
A `401` without the `access-control-allow-origin` line means `DIRECT_URL` is empty or not usable. The server says which when it starts.

How it works: `/api/boot` gives a signed-in page a pass for 12 hours. The page keeps it in memory and sends it in the body of each request, never in an address.
The pass is good for `/api/fn/` only, only by POST and only from `PUBLIC_URL`. It cannot sign anybody in, change a password, delete an account or fetch the data export.
A new password, "Sign out everywhere else" or deleting the account ends it at once. Signing out only makes the browser forget it, like the cookie.
If the direct address does not answer (some work and school networks block it), the page goes through `PUBLIC_URL` as before and tries again a few minutes later.
To switch it off, empty the line and restart.

Good to know: signed-in visitors can see the server's own address in their browser. Sign-in tries are therefore also counted by the address the server itself sees.
If your own computer is in the same Tailscale network, that address leads there over Tailscale's private addresses, and Chrome may ask once whether the site
may reach your local network. Visitors outside your Tailscale network are not asked.

## Updating

```
cd ~/research-terminal && git fetch -q && git show FETCH_HEAD:requirements.txt > /tmp/rt-req.txt && .venv/bin/pip install -r /tmp/rt-req.txt -q \
  && git pull -q && sudo systemctl restart research-terminal
```

The libraries come first: from the moment of `git pull` until the restart, visitors already get the new page with the old server behind it, so that moment should be short.
Everything members own is in `data/` and is never touched by an update.

After an update, `.venv/bin/python tools/pagecheck.py` opens the newest pages once with real data and says what came back. It only reads.

## Backup

`data/users/` alone is not enough: which folder belongs to whom, and every password, stands in `data/accounts.json`. This makes a safe copy of everything, also while the
site is running (a plain copy can catch a journal half saved):

```
.venv/bin/python tools/backup.py ~/backups/research-terminal-data
.venv/bin/python tools/backup.py --check ~/backups/research-terminal-data/2026-12-24
```

It keeps the newest 14 days and ends with an error when something is missing or damaged. Run it once a night from cron or from your own backup script, for example
`30 3 * * * cd ~/research-terminal && .venv/bin/python tools/backup.py ~/backups/research-terminal-data || echo "backup failed"`, and take one copy off the machine.
The copy holds keys and everything members wrote, so encrypt it before it leaves the server. `STATS` shows when it last ran.

Restore: 1. Stop the site: `sudo systemctl stop research-terminal`. 2. Check the copy with `--check`. 3. Move the old folder away: `mv data data.broken`.
4. `cp -a ~/backups/research-terminal-data/DAY/data . && cp ~/backups/research-terminal-data/DAY/settings.txt .` 5. Start the site and sign in as yourself.
To bring back one member only, copy `data/users/THEIR-NUMBER` (the number stands in `accounts.json`). Try a restore once on another machine before you need it.

## When something is wrong

Open `STATS` first (you have to be in `RT_ADMIN`). The top table says what works, which source is failing since when, and how old the last backup is.

- Yahoo does not answer: nothing to do. Members see the last prices with their date and one line that says so. The background work holds back for half an hour. Do not restart
  again and again, every start asks Yahoo for more. If it lasts for days, the server's address is blocked: wait, or ask your host for another one.
- The site does not open: `sudo systemctl status research-terminal`, then `journalctl -u research-terminal -n 80`. A restart is safe at any time.
- No alerts arrive: look at "Background work" and "ntfy" on `STATS`. A background process that hangs is replaced by itself after ten minutes.
- The disk is full: `du -sh data/* logs ~/backups | sort -h`. `data/cache`, `data/hot` and `data/finra` may be deleted, they come back.
- An update broke something: `git log --oneline -5`, then `git checkout THE-ONE-BEFORE && sudo systemctl restart research-terminal`. Later `git checkout main` to go back to the newest.
- "Accounts cannot be read right now": the file is damaged or a disk error. Copies of the last seven days are in `data/accounts_copies/`. Stop the site, copy the newest one over
  `data/accounts.json`, start it.

## AI reader (optional)

Put `ANTHROPIC_API_KEY` in `settings.txt` and restart: Claude then reads filings and earnings releases in plain words, once per filing for everybody. Only the
background process calls it. `RT_AI_DAY` and `RT_AI_BUDGET` are the most it may spend in a day and a month, in US dollars (6 and 75 if you leave them out).
At first only the accounts in `RT_ADMIN` see it. Their page `AIDESK` shows costs, the queue and every result, and has the switch that opens it to members, who are
asked once to confirm they are 18 or older. Without a key none of it exists.

## Limits to know about

- Prices come from Yahoo Finance through yfinance, which is meant for personal use. A shared server can be
  throttled or blocked by Yahoo without warning. If that happens, people can still use the install-your-own version.
- SEC, Treasury, NY Fed and BLS data are public.
- Each person is limited to 150 requests a minute by default (`RT_RATE_PER_MIN`).
- If Vercel sits in front of the server: the site's page is the same for everyone, so Vercel keeps a copy for a minute and answers from the
  copy nearest the visitor. Prices, accounts and trades are never kept there. `RT_EDGE_CACHE=off` turns this off.
- Vercel's free plan includes 1,000,000 requests and 100 GB a month and pauses the project when either runs out, so watch the Usage page before
  promoting the site to a big group. `DIRECT_URL` (above) takes most requests off Vercel. Tailscale Funnel has a bandwidth limit of its own that cannot be raised.
- Everything a member saves is in `data/users/<their number>/` and shown to nobody else. `data/paper_share.json` lists who put their paper account on the leaderboard; not in it means private.
  Keep the folder to yourself: `chmod 700 data`.
- `data/hot/`, `data/cache/`, `data/finra/` and `data/chains/` hold shared copies of public market data so pages open quickly. They rebuild themselves and are cleaned by themselves.
- `data/keep.sqlite` grows by about 40 MB a year: five-minute prices of the main futures and what options cost near the close. No free source has the past of these, so keep a copy, but do not
  put it into a daily upload.
- `data/push_key.pem` is the key the site signs phone alerts with. If it is lost, everybody has to turn alerts on again on every device.
- Optional Supabase sign-in (email + password with email reset): `RT_LOGIN=supabase`, `SUPABASE_URL`, `SUPABASE_KEY` (the publishable key). In Supabase set Site URL to your address and add `https://YOUR-ADDRESS/login` to Redirect URLs.
- `RT_LOGIN=` (empty) means no sign-in: an account lives in the browser that made it. Clearing cookies loses access unless the person saved their private link.
- Optional Discord sign-in: set `RT_LOGIN=discord`, `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET` (discord.com/developers > OAuth2, redirect URL `https://YOUR-ADDRESS/auth/callback`). `DISCORD_GUILD_ID` limits it to one server.
- Optional Up or down in Discord: the bot posts it with buttons at 8:30 am New York time on trading days. Set `DISCORD_UPDOWN_CHANNEL` to the channel ID, and put that server's ID in `DISCORD_COMMAND_GUILD`. It needs `DISCORD_BOT_TOKEN` and `DISCORD_PUBLIC_KEY`, and the bot must be allowed to write in that channel.
- `RT_DEV_LOGIN=1` adds a test sign-in with no password. Never set it on a public server.
