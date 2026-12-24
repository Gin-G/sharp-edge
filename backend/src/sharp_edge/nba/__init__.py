"""NBA player props: a daily board of projections against FanDuel's lines.

    data.py      ESPN box scores, schedule and injury report
    model.py     per-player stat projections and P(over)
    odds.py      FanDuel's public NBA prop board
    screen.py    joins the two, picks, and caches the day's board
    tracking.py  records every priced line and settles it
    backtest.py  replays past dates through the model (python -m sharp_edge.nba.backtest)
"""
