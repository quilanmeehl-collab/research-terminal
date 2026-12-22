"""Claude reads filings and earnings in plain words. Off until the owner sets a key."""
import rt_functions as F


@F.fn("read", "Filing reader: the latest earnings, 10-Q and 10-K in plain words, every point linked to its sentence", "NVDA READ")
def read(t="", a="", **kw):
    return {"title": "READ", "sub": "", "blocks": [{"type": "text", "text": "This page is being built."}], "source": ""}
