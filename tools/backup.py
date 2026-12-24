"""A safe copy of everything the site cannot make again: accounts, members' folders, journals, ideas, names, settings and keys.

  .venv/bin/python tools/backup.py [FOLDER]           make today's copy in FOLDER/2026-12-24 (default ~/backups/research-terminal-data), keep the newest 14
  .venv/bin/python tools/backup.py --check COPY       open a copy (FOLDER/2026-12-24) and say whether everything is there and readable

Safe while the site is running. Databases are copied with SQLite's own backup, which never catches one half saved (a plain cp does, now and then).
Copies of market data (data/hot, data/cache, data/finra, data/chains) are left out, they rebuild themselves. The three big databases of public data are only kept
in the newest copy.
Prints what it saved, never what is in it. Ends with 0 when all is well and 1 when something is missing or damaged, so a script can act on it.
The copy holds passwords (as hashes), keys and everything members wrote: keep it as private as the server.
"""
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import shutil
import sqlite3
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
LEAVE = {"hot", "cache", "finra", "next", "chains"}  # folders in data/ that rebuild themselves
BIG = {"data/prices.sqlite", "data/insiders.sqlite", "data/keep.sqlite"}  # public data, only in the newest copy. keep.sqlite cannot be fetched again
MUST = ("data/accounts.json", "data/session.key", "settings.txt")  # accounts only when people sign in with a name and password (RT_LOGIN=local)
KEEP = 14


def is_db(p):
    return p.suffix in (".db", ".sqlite")


def wanted(root):
    for name in ("settings.txt", ".env", "portfolio.csv"):
        if (root / name).is_file():
            yield root / name
    for folder, dirs, files in os.walk(root / "data"):
        f = pathlib.Path(folder)
        if f == root / "data":
            dirs[:] = [d for d in dirs if d not in LEAVE]
        for n in files:
            if not re.search(r"(\.lock|\.tmp|\.busy|\.beat|-journal|-wal|-shm)$", n):
                yield f / n


def copy_db(a, b):
    src = sqlite3.connect(a, timeout=60)
    try:
        out = sqlite3.connect(b)
        try:
            src.backup(out)
        finally:
            out.close()
    finally:
        src.close()


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for part in iter(lambda: f.read(1 << 20), b""):
            h.update(part)
    return h.hexdigest()


def readable(p):
    """"" when the file opens as what it is, else what is wrong with it."""
    try:
        if is_db(p):
            c = sqlite3.connect(p.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
            try:
                r = c.execute("PRAGMA quick_check(1)").fetchone()[0]
            finally:
                c.close()
            return "" if r == "ok" else "damaged database"
        if p.suffix == ".json":
            json.loads(p.read_text(encoding="utf-8"))
    except (sqlite3.Error, ValueError, OSError) as e:
        return f"cannot be read ({type(e).__name__})"
    return ""


def make(dest, root=ROOT):
    os.umask(0o077)
    day, t0, files, bad = dt.date.today().isoformat(), time.time(), {}, []
    part = dest / f".{day}.part"
    shutil.rmtree(part, ignore_errors=True)
    part.mkdir(parents=True)
    for a in wanted(root):
        rel = a.relative_to(root).as_posix()
        b = part / rel
        try:
            b.parent.mkdir(parents=True, exist_ok=True)
            copy_db(a, b) if is_db(a) else shutil.copy2(a, b)
        except FileNotFoundError:
            continue  # deleted a moment ago
        except (OSError, sqlite3.Error) as e:
            bad.append(f"{rel}: not copied ({type(e).__name__})")
            continue
        wrong = readable(b)
        if wrong:
            bad.append(f"{rel}: {wrong}")
        files[rel] = {"size": b.stat().st_size, "sha": sha(b)}
    try:
        local = bool(re.search(r"(?m)^\s*RT_LOGIN\s*=\s*local\s*$", (root / "settings.txt").read_text(encoding="utf-8")))
    except OSError:
        local = False
    bad += [f"{x}: not there" for x in MUST if x not in files and (local or "accounts" not in x)]
    (part / "backup.json").write_text(json.dumps({"made": int(t0), "from": str(root), "bad": bad, "files": files}), encoding="utf-8")
    shutil.rmtree(dest / day, ignore_errors=True)
    os.replace(part, dest / day)
    days = sorted(p for p in dest.iterdir() if re.fullmatch(r"\d{4}-\d\d-\d\d", p.name) and (p / "backup.json").is_file())
    if not bad:  # never throw an older copy away for one with something missing
        for p in days[:-KEEP]:
            shutil.rmtree(p, ignore_errors=True)
        for p in days[:-1]:
            for x in BIG:
                (p / x).unlink(missing_ok=True)
    members = len({x.split("/")[2] for x in files if x.startswith("data/users/") and x.count("/") > 2})
    print(f"{dest / day}: {len(files)} files, {sum(x['size'] for x in files.values()) / 1e6:,.1f} MB, {members} members, "
          f"{sum(1 for x in files if is_db(pathlib.Path(x)))} databases, {time.time() - t0:.0f} s. {len(days)} copies kept." if not bad else f"{dest / day}: {len(files)} files, but not complete")
    try:  # for the owner's STATS page
        tmp = root / "data" / f"backup.json.{os.getpid()}.tmp"
        tmp.write_text(json.dumps({"at": int(time.time()), "files": len(files), "bad": bad[:20]}), encoding="utf-8")
        os.replace(tmp, root / "data" / "backup.json")
    except OSError:
        pass
    return bad


def check(copy):
    try:
        m = json.loads((copy / "backup.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ["backup.json: this folder is not a copy made by this program, or it stopped halfway"]
    bad = list(m["bad"])
    newer = any(re.fullmatch(r"\d{4}-\d\d-\d\d", p.name) and p.name > copy.name for p in copy.parent.iterdir())
    for rel, x in m["files"].items():
        p = copy / rel
        if not p.is_file():
            if not (rel in BIG and newer):
                bad.append(f"{rel}: missing")
        elif p.stat().st_size != x["size"] or sha(p) != x["sha"]:
            bad.append(f"{rel}: changed since it was made")
        elif readable(p):
            bad.append(f"{rel}: {readable(p)}")
    if "data/accounts.json" not in m["files"]:
        return bad
    try:
        acc = json.loads((copy / "data/accounts.json").read_text(encoding="utf-8"))
        ids = {v["uid"] for v in acc.values()}
        have = {p.name for p in (copy / "data/users").iterdir()} if (copy / "data/users").is_dir() else set()
        print(f"{len(acc)} accounts, {len(have & ids)} with a folder, {len(have - ids)} folders without an account, "
              f"{sum(1 for x in m['files'] if x.endswith('/journal.db'))} journals, made {dt.datetime.fromtimestamp(m['made']):%Y-%m-%d %H:%M}")
    except (OSError, ValueError, KeyError, TypeError):
        bad.append("data/accounts.json: not a list of accounts")
    return bad


def main(a):
    if a[:1] == ["--check"] and len(a) == 2:
        bad = check(pathlib.Path(a[1]).expanduser().resolve())
    elif len(a) <= 1 and not (a and a[0].startswith("-")):
        dest = pathlib.Path(a[0] if a else "~/backups/research-terminal-data").expanduser().resolve()
        if ROOT == dest or ROOT in dest.parents:
            sys.exit("Choose a folder outside of the site's own folder.")
        bad = make(dest)
    else:
        sys.exit(__doc__)
    for x in dict.fromkeys(bad):
        print("PROBLEM  " + x)
    print("Everything is there and readable." if not bad else f"{len(set(bad))} problem(s).")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
