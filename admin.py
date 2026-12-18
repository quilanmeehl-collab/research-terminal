"""Owner tools for a hosted Research Terminal. Run on the server, in this folder, with the venv python.

  .venv/bin/python admin.py list                 show accounts
  .venv/bin/python admin.py reset USERNAME       give a locked-out person a new temporary password and recovery code

Safe to run while the site is up. Nothing is printed except what you need to pass on.
"""
import sys, json, secrets, datetime as dt


def main():
    import server as S
    acc = S._accounts()
    if len(sys.argv) >= 2 and sys.argv[1] == "list":
        for name, u in sorted(acc.items()):
            print(f"{name:22} created {u.get('created', '?')}")
        print(f"{len(acc)} accounts")
        return
    if len(sys.argv) >= 3 and sys.argv[1] == "reset":
        name = sys.argv[2].strip().lower()
        if name not in acc:
            print(f"No account named {name}. Run: admin.py list")
            sys.exit(1)
        pw = "temp-" + secrets.token_hex(4)
        code, salt = S._new_code(), secrets.token_hex(16)
        with S.ACC_LOCK:
            acc = S._accounts()
            acc[name].update({"salt": salt, "pw": S._hash(pw, salt), "rc": S._hash(S._norm_code(code), salt), "reset": dt.datetime.now().isoformat(timespec="seconds")})
            S._save_accounts(acc)
        print(f"Account: {name}\nTemporary password: {pw}\nNew recovery code: {code}")
        print("Send both to the person privately. Their portfolio, watchlist and notes are unchanged.")
        print("They can pick their own password with Forgot password on the sign-in page, using the recovery code.")
        return
    print(__doc__)


if __name__ == "__main__":
    main()
