"""What happened next: how a setup worked out in the past, and which stocks show it today."""
import rt_functions as F


@F.fn("setup", "What happened next: pick a setup and see how the following days went, across years of prices", "SETUP", ticker=False)
def setup(t="", a="", **kw):
    return {"title": "SETUP", "sub": "", "blocks": [{"type": "text", "text": "This page is being built."}], "source": ""}
