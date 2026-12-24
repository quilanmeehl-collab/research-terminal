"""Owner tools for a hosted Research Terminal. Run on the server, in this folder, with the venv python.

  .venv/bin/python admin.py list                 show accounts
  .venv/bin/python admin.py reset USERNAME       give a locked-out person a new temporary password and recovery code
  .venv/bin/python admin.py delete USERNAME      delete an account and its data (asks to confirm)
  .venv/bin/python admin.py cleanup-loadtest     delete the lt_ accounts made by tools/loadtest.py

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
    if len(sys.argv) >= 2 and sys.argv[1] in ("delete", "cleanup-loadtest"):
        import shutil
        names = [n for n in acc if n.startswith("lt_")] if sys.argv[1] == "cleanup-loadtest" else [sys.argv[2].strip().lower()] if len(sys.argv) >= 3 else []
        names = [n for n in names if n in acc]
        if not names:
            print("Nothing to delete.")
            return
        if sys.argv[1] == "delete" and input(f"Delete {names[0]} and all their data? Type yes: ").strip().lower() != "yes":
            print("Cancelled.")
            return
        with S.ACC_LOCK:
            acc, gone = S._accounts(), []
            for n in names:
                u = acc.pop(n, None)
                if u:
                    gone.append(u["uid"])
                    shutil.rmtree(S.ROOT / "data" / "users" / u["uid"], ignore_errors=True)
                    try:
                        S.F.forget_user(u["uid"])
                    except Exception:
                        pass
            S._save_accounts(acc, fewer=len(gone))
            for u in gone:
                S.forget_in_copies(u)
        print(f"Deleted {len(names)} account(s).")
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
            acc[name].update({"salt": salt, "pw": S._hash(pw, salt), "rc": S._hash(S._norm_code(code), salt), "reset": dt.datetime.now().isoformat(timespec="seconds"),
                              "sv": int(acc[name].get("sv", 0)) + 1})
            S._save_accounts(acc)
        print(f"Account: {name}\nTemporary password: {pw}\nNew recovery code: {code}")
        print("Send both to the person privately. Their portfolio, watchlist and notes are unchanged.")
        print("They can pick their own password with Forgot password on the sign-in page, using the recovery code.")
        return
    print(__doc__)


if __name__ == "__main__":
    main()
