"""Trade journal: bring in trades, see what works."""
import rt_functions as F


@F.fn("journal", "Trade journal: import your trades and see what makes and loses you money", "JOURNAL", ticker=False)
def journal(t="", a="", **kw):
    return {"title": "JOURNAL", "sub": "", "blocks": [{"type": "text", "text": "This page is being built."}], "source": ""}
