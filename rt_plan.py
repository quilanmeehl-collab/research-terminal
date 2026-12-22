"""Game plan: one page per stock with the levels and the expected move for today or this week."""
import rt_functions as F


@F.fn("plan", "Game plan: key levels, the move options are pricing and what is coming up, for today or this week", "NVDA PLAN [DAY WEEK]")
def plan(t="", a="", **kw):
    return {"title": "PLAN", "sub": "", "blocks": [{"type": "text", "text": "This page is being built."}], "source": ""}
