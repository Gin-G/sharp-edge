"""The alt-line parlays: leg rules, the exact build, recording and grading."""

import asyncio
import json
import math

import pytest

from sharp_edge.nfl import altparlay, tracking

FUTURE = "2099-11-01T17:00:00.000Z"
PAST = "2020-11-01T17:00:00.000Z"


def _rung(**kw):
    base = {"market": "receiving_yards", "player": "A Receiver", "key": "a receiver",
            "team": "AAA", "line": 24.5, "threshold": 25.0, "side": "OVER",
            "odds": -200, "last4": [30.0, 40.0, 26.0, 51.0], "hits4": 4,
            "edge_pts": 5.0, "p_cal": 0.68, "model_p": 0.72, "avail": "ACTIVE",
            "role_conflict_verdict": None, "fd_event_id": "g1", "kickoff": FUTURE,
            "fd_market_id": "m", "over_selection_id": 1}
    base.update(kw)
    return base


# --- pricing ---------------------------------------------------------------

def test_a_rung_is_fair_at_its_quote_less_the_main_lines_vig():
    # Main line -114 both ways: implied .533, fair .500, so the vig ratio is .938.
    fair = altparlay.rung_fair(-300, -114, 0.5)
    assert fair == pytest.approx(0.75 * 0.5 / (114 / 214), abs=1e-6)
    assert altparlay.rung_fair(-300, None, 0.5) is None


def test_the_calibrated_chance_keeps_only_a_fraction_of_the_models_view():
    got = altparlay.price_rung(-200, p_shrunk=0.80, fair=0.62)
    assert got["edge_pts"] == 18.0
    assert 0.62 < got["p_cal"] < 0.66          # 15% of the disagreement, in logits


# --- leg rules -------------------------------------------------------------

@pytest.mark.parametrize("change", [
    {"hits4": 2},                                   # not hitting
    {"last4": [30.0, 40.0, 26.0]},                  # not four games of record
    {"market": "rushing_yards"},                    # not a bettable market
    {"edge_pts": 2.9}, {"edge_pts": 12.1},          # outside the props' over bar
    {"role_conflict_verdict": "market"},            # the depth chart sides with the book
    {"avail": "OUT"},
    {"kickoff": PAST},                              # inside its lock
])
def test_a_leg_must_clear_every_rule(change):
    assert len(altparlay.candidates([_rung()])) == 1
    assert altparlay.candidates([_rung(**change)]) == []


# --- the build -------------------------------------------------------------

def test_the_double_up_is_the_likeliest_ticket_that_pays_even_money():
    # Greedy-by-ratio took the long leg first and overshot to +283. The exact
    # build pairs two short legs that just clear 2.0 and are likelier together.
    legs = [
        _rung(key="long", fd_event_id="g1", odds=104, p_cal=0.472),
        _rung(key="s1", fd_event_id="g2", odds=-114, p_cal=0.513),
        _rung(key="s2", fd_event_id="g3", odds=-450, p_cal=0.786),
        _rung(key="s3", fd_event_id="g4", odds=-154, p_cal=0.582),
    ]
    t = altparlay.build(legs, "double_up")
    assert t["decimal_odds"] >= 2.0
    assert {l["key"] for l in t["legs"]} == {"s2", "s3"}
    best = max(a["p_cal"] * b["p_cal"] for a in legs for b in legs
               if a is not b and a["fd_event_id"] != b["fd_event_id"]
               and altparlay._decimal(a["odds"]) * altparlay._decimal(b["odds"]) >= 2.0)
    assert t["model_p"] == pytest.approx(best, abs=1e-6)


def test_a_ticket_takes_one_leg_per_game():
    legs = [_rung(key=f"p{i}", fd_event_id="g1", odds=-110, p_cal=0.55) for i in range(4)]
    assert altparlay.build(legs, "double_up_edge") is None  # all from one game
    legs[1]["fd_event_id"] = "g2"
    t = altparlay.build(legs, "double_up_edge")
    assert len({l["fd_event_id"] for l in t["legs"]}) == t["leg_count"] == 2


def test_the_lotto_is_strict_about_its_target():
    few = [_rung(key=f"p{i}", fd_event_id=f"g{i}", odds=150, p_cal=0.42) for i in range(5)]
    assert altparlay.build(few, "lotto") is None             # 2.5^5 = 98x
    many = [_rung(key=f"p{i}", fd_event_id=f"g{i}", odds=150, p_cal=0.42) for i in range(8)]
    t = altparlay.build(many, "lotto")
    assert t["decimal_odds"] >= 1000 and t["stake"] == 0.1
    assert t["to_win"] == pytest.approx(0.1 * (t["decimal_odds"] - 1), abs=0.01)


# --- grading ---------------------------------------------------------------

def test_a_parlay_grades_like_the_book():
    legs = [_rung(key="a", team="AAA", odds=-200, line=24.5),
            _rung(key="b", team="BBB", odds=150, line=39.5, fd_event_id="g2")]
    rows = {"a": {"receiving_yards": 31.0}, "b": {"receiving_yards": 52.0}}
    assert tracking._grade_alt_parlay(legs, rows, {"AAA", "BBB"})[0] == "WIN"
    assert tracking._grade_alt_parlay(legs, rows, {"AAA", "BBB"})[3] == pytest.approx(1.5 * 2.5)
    # One loss decides it, even with the other game still to play.
    lost = {"a": {"receiving_yards": 10.0}}
    assert tracking._grade_alt_parlay(legs, lost, {"AAA"})[0] == "LOSS"
    # A win waits for every game.
    assert tracking._grade_alt_parlay(legs, {"a": rows["a"]}, {"AAA"})[0] is None
    # A leg that did not play drops out and takes its price with it.
    res, won, graded, dec = tracking._grade_alt_parlay(legs, {"a": rows["a"]}, {"AAA", "BBB"})
    assert (res, won, graded, dec) == ("WIN", 1, 1, 1.5)


# --- recording -------------------------------------------------------------

def test_a_parlay_rebuilds_until_its_first_leg_locks_then_freezes(tmp_path):
    from sharp_edge.db.sqlite import SQLiteDatabase

    async def run():
        db = SQLiteDatabase(str(tmp_path / "t.db"))
        await db.connect()
        tracking.configure(db)
        try:
            first = altparlay.summarise([_rung(key="a", odds=-200, p_cal=0.68),
                                         _rung(key="b", fd_event_id="g2", odds=-110,
                                               p_cal=0.54)], "double_up")
            assert (await tracking.record_alt_parlays(2026, 8, {"double_up": first})
                    )["double_up"] == "written"
            second = altparlay.summarise([_rung(key="c", odds=-150, p_cal=0.62),
                                          _rung(key="d", fd_event_id="g2", odds=-120,
                                                p_cal=0.57)], "double_up")
            await tracking.record_alt_parlays(2026, 8, {"double_up": second})
            (row,) = await db.list_nfl_alt_parlays(2026, 8)
            assert [l["key"] for l in row["legs"]] == ["c", "d"] and not row["frozen"]

            # Its first leg's lock passes: frozen, and a new build cannot replace it.
            from datetime import datetime, timezone
            later = datetime(2099, 11, 1, 16, 0, tzinfo=timezone.utc)
            out = await tracking.record_alt_parlays(2026, 8, {"double_up": first}, now=later)
            assert out["double_up"] == "frozen"
            (row,) = await db.list_nfl_alt_parlays(2026, 8)
            assert row["frozen"] and [l["key"] for l in row["legs"]] == ["c", "d"]
            assert await db.upsert_nfl_alt_parlay({
                "season": 2026, "week": 8, "kind": "double_up", "legs": "[]",
                "leg_count": 0, "stake": 1.0}) is False

            # Settled, it joins the ledger at its own stake.
            await db.settle_nfl_alt_parlay(2026, 8, "double_up", "WIN", 2, 2, 2.1)
            led = await tracking.recommendations(2026)
            e = next(x for x in led["ledger"] if x["type"] == "parlay")
            assert e["units"] == pytest.approx(1.1) and e["stake"] == 1.0
            assert led["current"]["by_type"]["parlay"]["roi"] == pytest.approx(110.0)
        finally:
            tracking.configure(None)
            await db.close()

    asyncio.run(run())


def test_the_ledger_reads_a_lotto_at_its_tenth_of_a_unit():
    p = {"season": 2026, "week": 8, "kind": "lotto", "stake": 0.1, "result": "LOSS",
         "legs": [], "leg_count": 10, "american": 120000, "decimal_odds": 1201.0}
    e = tracking._alt_entry(p)
    assert e["units"] == -0.1
    b = tracking._ledger_bucket([{**e, "current_rules": True}])
    assert b["staked"] == 0.1 and b["roi"] == -100.0


# --- placed bets -------------------------------------------------------------

def _placed(**kw):
    base = {"season": 2026, "week": 8, "label": "Alt double-up", "source": "alt:double_up",
            "american": 101, "stake": 1.0, "legs": [
                {"player": "Bhayshul Tuten", "key": "bhayshul tuten", "team": "JAX",
                 "market": "receiving_yards", "line": 4.5, "threshold": 5.0,
                 "side": "OVER", "odds": -450},
                {"player": "Rhamondre Stevenson", "key": "rhamondre stevenson",
                 "team": "NE", "market": "receiving_yards", "line": 14.5,
                 "threshold": 15.0, "side": "OVER", "odds": -154}]}
    base.update(kw)
    return base


def test_a_placed_bet_is_kept_as_bet_and_settles_at_the_price_taken(tmp_path):
    from sharp_edge.db.sqlite import SQLiteDatabase

    async def run():
        db = SQLiteDatabase(str(tmp_path / "t.db"))
        await db.connect()
        tracking.configure(db)
        try:
            out = await tracking.record_placed("me", _placed())
            assert out["american"] == 101 and out["decimal_odds"] == 2.01
            # The board moving on does not touch it.
            await tracking.record_alt_parlays(2026, 8, {"double_up": altparlay.summarise(
                [_rung(key="other", odds=-186, p_cal=0.6),
                 _rung(key="x", fd_event_id="g2", odds=-320, p_cal=0.7)], "double_up")})
            (b,) = await db.list_nfl_placed_bets(2026, 8)
            assert [l["key"] for l in b["legs"]] == ["bhayshul tuten", "rhamondre stevenson"]

            # Both clear: paid at +101, not at the product of the legs (+102).
            rows = {"bhayshul tuten": {"receiving_yards": 22.0},
                    "rhamondre stevenson": {"receiving_yards": 31.0}}
            assert await tracking._settle_placed(2026, 8, rows, {"JAX", "NE"}) == 1
            rec = await tracking.placed_record("me", 2026)
            assert rec["bets"][0]["result"] == "WIN"
            assert rec["bets"][0]["units"] == pytest.approx(1.01)
            assert rec["summary"]["roi"] == pytest.approx(101.0)
            # Settled: no undo, no stake change.
            assert await db.delete_nfl_placed_bet("me", b["id"]) is False
            assert await db.update_nfl_placed_stake("me", b["id"], 2.0) is False
        finally:
            tracking.configure(None)
            await db.close()

    asyncio.run(run())


def test_a_placement_that_cannot_settle_is_refused():
    with pytest.raises(ValueError):
        tracking._placed_row(_placed(legs=[]))
    with pytest.raises(ValueError):
        tracking._placed_row(_placed(legs=[{"player": "X", "market": "passing_tds", "line": 1.5}]))
    with pytest.raises(ValueError):
        tracking._placed_row(_placed(legs=[{"player": "Over 41.5", "market": "alt_total",
                                            "line": 41.5}]))
    with pytest.raises(ValueError):
        tracking._placed_row(_placed(stake=0))
    # A price can be left off; the legs supply it.
    row = tracking._placed_row(_placed(american=None))
    assert row["american"] == round((1 + 100 / 450) * (1 + 100 / 154) * 100 - 100)


def test_an_under_leg_settles_as_an_under():
    legs = [_rung(key="u", team="AAA", side="UNDER", line=40.5, odds=-110)]
    assert tracking._grade_alt_parlay(legs, {"u": {"receiving_yards": 22.0}}, {"AAA"})[0] == "WIN"


# --- paper strategies ---------------------------------------------------------

def _anchor(**kw):
    base = {"anchor": "td", "market": "anytime_td", "player": "A Scorer",
            "key": "a scorer", "team": "AAA", "line": 0.5, "threshold": 1.0,
            "side": "OVER", "odds": 300, "p_cal": 0.30, "fd_event_id": "g1",
            "kickoff": FUTURE}
    base.update(kw)
    return base


def test_the_short_stack_takes_every_games_likeliest_short_rung():
    legs = [_rung(key=f"p{i}", fd_event_id=f"g{i}", odds=-150, p_cal=0.6) for i in range(5)]
    legs += [_rung(key="better", fd_event_id="g0", odds=-200, p_cal=0.7),
             _rung(key="too_long", fd_event_id="g9", odds=150, p_cal=0.45)]
    t = altparlay.stack(legs)
    assert t["leg_count"] == 5 and "better" in {l["key"] for l in t["legs"]}
    assert "too_long" not in {l["key"] for l in t["legs"]} and t["stake"] == 0.1
    assert altparlay.stack(legs[:3]) is None                # under four games


def test_the_anchored_lotto_is_short_legs_with_at_most_two_capped_anchors():
    short = [_rung(key=f"s{i}", fd_event_id=f"g{i}", odds=-140, p_cal=0.6) for i in range(12)]
    anchors = [_anchor(key=f"a{i}", fd_event_id=f"g{i}", odds=400, p_cal=0.25)
               for i in range(4)]
    anchors.append(_anchor(key="moon", fd_event_id="g5", odds=1600, p_cal=0.2))
    t = altparlay.build(short, "anchored", anchors)
    assert t["decimal_odds"] >= 1000
    used = [l for l in t["legs"] if l.get("anchor")]
    assert len(used) <= 2 and all(100 <= l["odds"] <= 400 for l in used)
    assert len({l["fd_event_id"] for l in t["legs"]}) == t["leg_count"]
    # The official lotto never takes an anchor: on these rungs alone it gets
    # only as close as it can, where the anchors would have carried it past.
    lotto = altparlay.build(short, "lotto", anchors)
    assert lotto["short_of_target"] and not any(l.get("anchor") for l in lotto["legs"])


def test_a_moneyline_anchor_finds_its_game_through_either_team():
    gm = [{"home_team": "BBB", "away_team": "AAA", "event": "AAA @ BBB", "kickoff": FUTURE,
           "sim": {"picks": [{"market": "moneyline", "side": "away", "team": "AAA",
                              "odds": 172, "p": 0.39, "edge_pts": 2.3}]}},
          {"home_team": "CCC", "away_team": "DDD", "kickoff": FUTURE,
           "sim": {"picks": [{"market": "moneyline", "side": "home", "team": "CCC",
                              "odds": -126, "p": 0.58}]}}]          # short: not an anchor
    (leg,) = altparlay.anchor_legs([], gm, {"BBB": "g7"})
    assert leg["fd_event_id"] == "g7" and leg["anchor"] == "ml" and leg["p_cal"] == 0.39


def test_paper_tickets_are_one_per_strategy_per_day_and_settle_leg_by_leg(tmp_path):
    from datetime import datetime, timezone

    from sharp_edge.db.sqlite import SQLiteDatabase

    async def run():
        db = SQLiteDatabase(str(tmp_path / "t.db"))
        await db.connect()
        tracking.configure(db)
        try:
            ml = {**_anchor(anchor="ml", market="moneyline", player="BBB", key="ml:BBB",
                            team="BBB", side="home", odds=150, p_cal=0.45,
                            fd_event_id="g2"), "line": 0.0}
            first = altparlay.summarise([_rung(key="a", odds=-200, p_cal=0.68), ml],
                                        "anchored")
            second = altparlay.summarise([_rung(key="c", odds=-150, p_cal=0.62), ml],
                                         "anchored")
            fri = datetime(2026, 10, 30, 18, 0, tzinfo=timezone.utc)
            sat = datetime(2026, 10, 31, 18, 0, tzinfo=timezone.utc)
            out = await tracking.record_paper(2026, 8, {"anchored": first}, now=fri)
            assert out["anchored"] == "written" and out["short_stack"] == "none"
            # Later the same day the board moves: that day's ticket follows it.
            await tracking.record_paper(2026, 8, {"anchored": second}, now=fri)
            # A new day is a new ticket; Friday's stands as it was last shown.
            await tracking.record_paper(2026, 8, {"anchored": first}, now=sat)
            rows = await db.list_nfl_paper_tickets(2026, 8)
            assert [(r["day"], r["legs"][0]["key"]) for r in rows] == [
                ("2026-10-31", "a"), ("2026-10-30", "c")]

            # Player legs are graded; the moneyline waits for the final score.
            actuals = {"a": {"receiving_yards": 10.0}, "c": {"receiving_yards": 30.0}}
            assert await tracking._settle_paper(2026, 8, actuals, {"AAA", "BBB"}) == 0
            await db.upsert_nfl_game_predictions([{
                "season": 2026, "week": 8, "home_team": "BBB", "away_team": "ZZZ"}])
            await db.settle_nfl_game(2026, 8, "BBB", "ZZZ", 27, 20)
            assert await tracking._settle_paper(2026, 8, actuals, {"AAA", "BBB"}) == 2

            rec = await tracking.paper_record(2026)
            s = next(x for x in rec["strategies"] if x["strategy"] == "anchored")
            assert (s["summary"]["wins"], s["summary"]["losses"]) == (1, 1)
            fri_t = next(t for t in s["tickets"] if t["day"] == "2026-10-30")
            assert fri_t["result"] == "WIN"
            assert fri_t["units"] == pytest.approx(0.1 * (1.6667 * 2.5 - 1), abs=0.01)
            assert [l["result"] for l in fri_t["legs"]] == ["WIN", "WIN"]
            assert s["legs"]["ml"]["won"] == 2 and s["legs"]["rung"]["hit_rate"] == 50.0
        finally:
            tracking.configure(None)
            await db.close()

    asyncio.run(run())


def test_a_days_ticket_stands_once_a_leg_has_locked(tmp_path):
    from datetime import datetime, timezone

    from sharp_edge.db.sqlite import SQLiteDatabase

    async def run():
        db = SQLiteDatabase(str(tmp_path / "t.db"))
        await db.connect()
        tracking.configure(db)
        try:
            early = "2026-11-01T18:00:00.000Z"
            first = altparlay.summarise([_rung(key="a", kickoff=early, p_cal=0.6),
                                         _rung(key="b", fd_event_id="g2", p_cal=0.6)],
                                        "short_stack")
            morning = datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc)
            await tracking.record_paper(2026, 8, {"short_stack": first}, now=morning)
            later = datetime(2026, 11, 1, 18, 30, tzinfo=timezone.utc)
            out = await tracking.record_paper(2026, 8, {"short_stack": altparlay.summarise(
                [_rung(key="z", p_cal=0.6)], "short_stack")}, now=later)
            assert out["short_stack"] == "kept"
            (row,) = await db.list_nfl_paper_tickets(2026, 8)
            assert [l["key"] for l in row["legs"]] == ["a", "b"]
        finally:
            tracking.configure(None)
            await db.close()

    asyncio.run(run())


def test_a_player_who_played_and_caught_nothing_loses_rather_than_voids(monkeypatch):
    # Week 8: Isaac TeSlaa, 26 snaps, no target, so no stats row. The book
    # grades his 5+ yards a loss; only a player who did not play is void.
    import pandas as pd

    stats = pd.DataFrame([{"player_display_name": "Some Receiver", "team": "DET",
                           "week": 8, "season_type": "REG", "receiving_yards": 40.0}])
    snaps = pd.DataFrame([
        {"player": "Isaac TeSlaa", "team": "DET", "week": 8, "game_type": "REG",
         "offense_snaps": 26.0, "st_snaps": 0.0},
        {"player": "Healthy Scratch", "team": "DET", "week": 8, "game_type": "REG",
         "offense_snaps": 0.0, "st_snaps": 0.0}])
    monkeypatch.setattr(pd, "read_parquet",
                        lambda url: snaps if "snap_counts" in url else stats)
    actuals, played = tracking._load_actuals(2026, 8)
    leg = {"key": "isaac teslaa", "team": "DET", "market": "receiving_yards",
           "line": 4.5, "side": "OVER", "odds": -450}
    assert tracking._grade_leg(leg, actuals, played) == ("LOSS", 0.0)
    assert tracking._grade_leg({**leg, "key": "healthy scratch"}, actuals, played)[0] == "VOID"


# --- the role lotto -----------------------------------------------------------

def _role_rung(**kw):
    base = _rung(last5=[30.0, 40.0, 26.0, 51.0, 35.0], hits5=5, threshold=25.0,
                 line=24.5, odds=-140, fair=0.55, edge_pts=2.0,
                 snap_min=0.78, ts_mean=0.21, tgt_mean=7.0, tgt_cv=0.3)
    base.update(kw)
    return base


def test_the_role_lotto_takes_steady_roles_and_leaves_backups():
    assert len(altparlay.role_candidates([_role_rung()])) == 1
    # Week 8's kind of leg: a streak at a small rung, on 26 snaps.
    assert altparlay.role_candidates([_role_rung(snap_min=0.36, ts_mean=0.08)]) == []
    assert altparlay.role_candidates([_role_rung(ts_mean=0.10)]) == []
    assert altparlay.role_candidates([_role_rung(hits5=3)]) == []
    assert altparlay.role_candidates([_role_rung(edge_pts=-1.0)]) == []   # props model against
    assert altparlay.role_candidates([_role_rung(snap_min=None)]) == []   # no five games
    # Priced at the book: the confidence model has to clear the fair price.
    assert altparlay.role_candidates([_role_rung(fair=0.95)]) == []


def test_a_role_legs_chance_is_read_halfway_toward_the_book():
    (c,) = altparlay.role_candidates([_role_rung()])
    assert c["p_props"] == 0.68 and c["p_conf"] > 0.58
    assert 0.55 < c["p_cal"] < c["p_conf"]


def test_the_confidence_model_rewards_cushion_and_role():
    lo = altparlay.confidence_p(_role_rung(last5=[26.0, 27.0, 25.0, 28.0, 26.0]))
    hi = altparlay.confidence_p(_role_rung(last5=[50.0, 61.0, 45.0, 58.0, 52.0]))
    assert hi > lo
    assert altparlay.confidence_p(_role_rung(snap_min=0.9, ts_mean=0.28)) > \
        altparlay.confidence_p(_role_rung(snap_min=0.5, ts_mean=0.12))


def test_the_role_lotto_gets_as_close_as_the_slate_allows():
    # Ten -110 legs pay ~617x: short of 1000x, over the 250x floor.
    legs = [_rung(key=f"p{i}", fd_event_id=f"g{i}", odds=-110, p_cal=0.55) for i in range(10)]
    t = altparlay.build(legs, "lotto")
    assert t["short_of_target"] and 250 <= t["decimal_odds"] < 1000
    assert altparlay.build(legs[:5], "lotto") is None             # ~25x: under the floor
    assert altparlay.build(legs, "lotto_streak") is None          # the control has no floor


def test_several_per_game_takes_different_players_and_marks_the_price():
    legs = [_rung(key=f"p{g}{i}", fd_event_id=f"g{g}", odds=-110, p_cal=0.55)
            for g in range(6) for i in range(3)]
    legs.append(_rung(key="p00", fd_event_id="g0", odds=-120, p_cal=0.56, line=34.5))
    t = altparlay.build(legs, "lotto_conf")
    # 1000x at -110 takes eleven legs, more once the bundles are shaded; six
    # games give them three apiece.
    assert t["decimal_odds"] >= 1000 and not t["short_of_target"] and t["price_estimated"]
    assert 11 <= t["leg_count"] <= 18
    assert len({l["key"] for l in t["legs"]}) == t["leg_count"]   # one rung per player
    assert t["decimal_odds"] == round(altparlay.ticket_decimal(t["legs"]), 2)
    assert not altparlay.build(legs, "double_up_edge")["price_estimated"]
    assert altparlay.build(legs, "lotto_one") is None             # six legs, ~50x


def test_four_games_can_carry_a_long_ticket():
    legs = [_rung(key=f"p{g}{i}", fd_event_id=f"g{g}", odds=-110, p_cal=0.55)
            for g in range(4) for i in range(5)]
    t = altparlay.build(legs, "lotto_conf")
    assert t["decimal_odds"] >= 1000 and not t["short_of_target"]
    assert 3 <= len({l["fd_event_id"] for l in t["legs"]}) <= 4
    assert max(sum(l["fd_event_id"] == g for l in t["legs"]) for g in "g0 g1 g2 g3".split()) <= 4


def test_same_game_bundles_are_shaded():
    a = _rung(key="a", fd_event_id="g1", odds=100)
    b = _rung(key="b", fd_event_id="g1", odds=100)
    c = _rung(key="c", fd_event_id="g2", odds=100)
    assert altparlay.ticket_decimal([a, c]) == 4.0
    assert altparlay.ticket_decimal([a, b, c]) == 8 * altparlay.SGP_SHADE


# --- rushing, touchdowns and game lines in the lotto -----------------------

def _game_runner(name, odds, side, sel):
    return {"runnerName": name, "runnerStatus": "ACTIVE", "selectionId": sel,
            "handicap": 0, "result": {"type": side},
            "winRunnerOdds": {"americanDisplayOdds": {"americanOddsInt": odds}}}


def _alt_games(eid="g1"):
    from sharp_edge.nfl import odds

    board = odds.Board()
    ev = {"event_id": eid, "name": "Denver Broncos @ Las Vegas Raiders", "kickoff": FUTURE}
    odds._absorb(board, ev, {"marketId": "m1", "marketType": "ALTERNATE_HANDICAP",
                             "marketStatus": "OPEN", "runners": [
        _game_runner("Denver Broncos (+2.5)", -188, "AWAY", 1),
        _game_runner("Las Vegas Raiders (-2.5)", 150, "HOME", 2),
        _game_runner("Las Vegas Raiders (+6.5)", -400, "HOME", 3),
    ]})
    odds._absorb(board, ev, {"marketId": "m2", "marketType": "ALTERNATE_TOTAL",
                             "marketStatus": "OPEN", "runners": [
        _game_runner("Over (41.5)", -172, "OVER", 4),
        _game_runner("Under (41.5)", 136, "UNDER", 5),
        _game_runner("Over (47.5)", 120, "OVER", 6),
        _game_runner("Under (47.5)", -150, "UNDER", 7),
    ]})
    return board.alt_games


def test_alt_game_lines_are_priced_against_their_own_opposite():
    legs = altparlay.game_legs(_alt_games())
    by = {l["player"]: l for l in legs}
    # +6.5 has no -6.5 posted against it: no fair price, no leg.
    # The underdog sides (LV -2.5, Under 41.5) fall short of an even chance.
    assert set(by) == {"DEN +2.5", "Over 41.5", "Under 47.5"}
    assert by["Under 47.5"]["side"] == "UNDER" and by["Under 47.5"]["under_selection_id"] == 7
    a, b = 188 / 288, 100 / 250
    assert by["DEN +2.5"]["p_cal"] == pytest.approx(a / (a + b), abs=1e-4)
    assert {l["key"] for l in legs} == {"game:g1"}            # one game line per game


def test_a_ticket_takes_one_game_line_per_game():
    legs = altparlay.game_legs(_alt_games()) + [
        _rung(key=f"p{i}", fd_event_id="g1", odds=-110, p_cal=0.6) for i in range(3)]
    t = altparlay.build(legs, "lotto_receiving")
    assert t is None or sum(l["market"].startswith("alt_") for l in t["legs"]) <= 1
    combos = altparlay._game_options(legs, 4, 0.01)
    assert all(sum(l["market"].startswith("alt_") for l in c) <= 1 for *_, c in combos)


def test_td_legs_are_the_likely_scorers_at_the_book_price():
    tds = [{"player": "Jahmyr Gibbs", "key": "jahmyr gibbs", "team": "DET", "odds": -230,
            "implied_p": 0.697, "p_cal": 0.62, "avail": "ACTIVE", "fd_event_id": "g1",
            "kickoff": FUTURE, "fd_market_id": "t", "fd_selection_id": 9},
           {"player": "Backup", "key": "backup", "team": "DET", "odds": 400,
            "implied_p": 0.2, "p_cal": 0.3, "avail": "ACTIVE", "fd_event_id": "g1",
            "kickoff": FUTURE},
           {"player": "Hurt", "key": "hurt", "team": "DET", "odds": -150,
            "avail": "OUT", "fd_event_id": "g1", "kickoff": FUTURE}]
    legs = altparlay.td_legs(tds)
    assert [l["key"] for l in legs] == ["jahmyr gibbs"]
    assert legs[0]["p_cal"] == pytest.approx(0.697 * altparlay.TD_FAIR_SHADE, abs=1e-3)
    assert legs[0]["p_model"] == 0.62 and legs[0]["over_selection_id"] == 9


def test_a_runner_qualifies_on_carry_share_and_not_on_the_props_model():
    base = dict(market="rushing_yards", threshold=40.0, line=39.5, odds=-120,
                last5=[55.0, 62.0, 48.0, 71.0, 44.0], hits5=5, snap_min=0.45,
                car_mean=17.0, car_cv=0.2, fair=0.52, edge_pts=-4.0, position="RB")
    lead = _rung(key="lead", cs_mean=0.55, **base)
    split = _rung(key="split", cs_mean=0.30, **base)
    out = altparlay.role_candidates([lead, split])
    assert [r["key"] for r in out] == ["lead"]               # a negative props edge is fine
    assert out[0]["p_conf"] > 0.55 and 0.52 < out[0]["p_cal"] < out[0]["p_conf"]


def test_game_legs_grade_off_the_final_score():
    scores = {"LV": (20, 17), "DEN": (17, 20)}
    spread = {"market": "alt_spread", "team": "DEN", "line": 2.5}
    assert tracking._grade_leg(spread, {}, set(), scores)[0] == "LOSS"   # lost by 3
    assert tracking._grade_leg({**spread, "line": 3.0}, {}, set(), scores)[0] == "PUSH"
    over = {"market": "alt_total", "team": "LV", "line": 36.5, "side": "OVER"}
    assert tracking._grade_leg(over, {}, set(), scores) == ("WIN", 37.0)
    assert tracking._grade_leg({**over, "side": "UNDER"}, {}, set(), scores)[0] == "LOSS"
    assert tracking._grade_leg(over, {}, set(), {})[0] is None           # not final yet


def test_the_price_archive_reads_back_its_opening_and_latest_quote(tmp_path):
    from sharp_edge.db.sqlite import SQLiteDatabase

    async def run():
        db = SQLiteDatabase(str(tmp_path / "t.db"))
        await db.connect()
        try:
            row = {"season": 2026, "week": 9, "player_key": "malachi fields",
                   "market": "receiving_yards", "line": 15.0, "player": "Malachi Fields",
                   "team": "NYG", "event": "x", "kickoff": "2026-11-08T18:00:00Z",
                   "odds": -300, "model_p": 0.8, "p_cal": 0.78, "edge_pts": 3.0, "hits4": 4}
            await db.upsert_nfl_alt_prices([row])
            await db.upsert_nfl_alt_prices([{**row, "odds": -350}])
            await db.upsert_nfl_alt_prices([{**row, "week": 10}])
            (r,) = await db.list_nfl_alt_prices(2026, 9)
            assert (r["open_odds"], r["odds"]) == (-300, -350)
            assert r["player"] == "Malachi Fields" and r["line"] == 15.0
            assert len(await db.list_nfl_alt_prices(2026)) == 2
            assert await db.list_nfl_alt_prices(2025) == []
        finally:
            await db.close()

    asyncio.run(run())


# --- measured margin (Finding 16) --------------------------------------------

def _steady(**kw):
    base = dict(snap_min=0.8, ts_mean=0.2, cs_mean=0.0, hits5=5,
                last5=[30.0, 28.0, 35.0, 31.0, 40.0], threshold=15.0, line=14.5,
                odds=-300)
    base.update(kw)
    return _rung(**base)


def test_a_rung_is_priced_at_its_quote_less_its_kinds_measured_margin():
    p = altparlay.measured_p(_rung(odds=-300))
    assert 0.6 < p < 0.75                        # implied 0.75, measured ~0.89 of it
    # Long receptions rungs paid the most margin of anything on the archive.
    assert (altparlay.measured_ratio("receptions", 250)
            < altparlay.measured_ratio("receiving_yards", 250) < 1)
    assert altparlay.measured_ratio("receiving_yards", 120) is not None
    assert altparlay.measured_ratio("receiving_yards", -100) is None   # no -100..+99 band


def test_double_up_legs_are_steady_players_at_a_deep_cushion():
    ok = _steady()
    assert len(altparlay.double_up_legs([ok])) == 1
    leg = altparlay.double_up_legs([ok])[0]
    assert leg["priced"] == "measured" and leg["cushion"] == pytest.approx(31 / 15, abs=.01)
    assert leg["p_model"] == ok["p_cal"] and leg["p_cal"] < 0.75
    assert altparlay.double_up_legs([_steady(threshold=25.0, line=24.5)]) == []   # 1.24x
    assert altparlay.double_up_legs([_steady(snap_min=0.3)]) == []                # no role
    assert len(altparlay.double_up_legs([_steady(market="receptions", threshold=2.0,
                                                 last5=[4.0, 5.0, 3.0, 4.0, 6.0])])) == 1
    assert altparlay.double_up_legs([_steady(hits5=3)]) == []                     # 3 of 5
    assert altparlay.double_up_legs([_steady(last5=[30.0, 31.0])]) == []          # no five


def test_the_double_up_is_two_or_three_short_legs_to_even_money():
    legs = [_steady(key=f"p{g}", fd_event_id=f"g{g}", odds=o)
            for g, o in enumerate((-300, -250, -400, -450, -200, -110, 130))]
    t = altparlay.build(altparlay.double_up_legs(legs), "double_up_price")
    assert 2 <= t["leg_count"] <= 3 and t["decimal_odds"] >= 2.0
    assert all(-500 <= l["odds"] <= -150 for l in t["legs"])
    # Four -450s would get there; three cannot, and three is the cap.
    longs = [_steady(key=f"q{g}", fd_event_id=f"g{g}", odds=-450) for g in range(5)]
    assert altparlay.build(altparlay.double_up_legs(longs), "double_up_price") is None


def test_the_lotto_takes_one_leg_per_game():
    legs = [_steady(key=f"p{g}{i}", fd_event_id=f"g{g}", odds=150, threshold=40.0 + i,
                    line=39.5 + i) for g in range(9) for i in range(2)]
    t = altparlay.build(altparlay.lotto_legs(legs), "lotto_price")
    assert t["decimal_odds"] >= 1000 and not t["price_estimated"]
    assert len({l["fd_event_id"] for l in t["legs"]}) == t["leg_count"]


# --- projection-picked legs (from week 12) ---------------------------------

def _proj(**kw):
    base = dict(model_p=0.75, fair=0.62, odds=-180)
    base.update(kw)
    return _steady(**base)


def test_a_projection_leg_needs_our_chance_high_and_clear_of_the_book():
    (leg,) = altparlay.double_up_proj_legs([_proj()])
    assert leg["priced"] == "projection" and leg["p_proj"] == 0.75
    assert 0.62 < leg["p_cal"] < 0.75             # read halfway toward the book
    assert altparlay.double_up_proj_legs([_proj(model_p=0.66, fair=0.5)]) == []   # not 70%
    assert altparlay.double_up_proj_legs([_proj(model_p=0.75, fair=0.72)]) == []  # no gap
    assert altparlay.double_up_proj_legs([_proj(snap_min=0.3)]) == []             # no role
    assert altparlay.double_up_proj_legs([_proj(hits5=3)]) == []                  # 3 of 5
    assert len(altparlay.lotto_proj_legs([_proj(hits5=3, model_p=0.6, fair=0.5)])) == 1


def test_a_passing_leg_needs_the_starter_not_a_receivers_role():
    qb = _proj(market="passing_yards", snap_min=None, hits5=0, depth_rank=1)
    assert len(altparlay.lotto_proj_legs([qb])) == 1
    assert altparlay.lotto_proj_legs([{**qb, "depth_rank": 2}]) == []


def test_a_passing_leg_needs_twice_the_gap():
    thin = dict(model_p=0.75, fair=0.67)          # 8 points: enough for a receiver
    qb = dict(market="passing_yards", snap_min=None, hits5=0, depth_rank=1)
    for legs in (altparlay.double_up_proj_legs, altparlay.lotto_proj_legs):
        assert len(legs([_proj(**thin)])) == 1
        assert legs([_proj(**qb, **thin)]) == []
        assert len(legs([_proj(**qb, model_p=0.75, fair=0.64)])) == 1


def test_a_projection_td_leg_needs_our_td_model_over_the_book():
    td = {"player": "A Back", "key": "a back", "team": "AAA", "odds": 120,
          "implied_p": 0.4545, "p_cal": 0.52, "avail": "ACTIVE", "fd_event_id": "g1",
          "kickoff": FUTURE, "fd_selection_id": 9}
    (leg,) = altparlay.lotto_proj_legs([], [td])
    assert leg["market"] == "anytime_td" and leg["p_proj"] == 0.52
    assert altparlay.lotto_proj_legs([], [{**td, "p_cal": 0.43}]) == []


def test_the_builder_takes_one_rung_of_a_players_ladder():
    # The knapsack picks the rung -- the likeliest ticket that reaches the
    # payout -- and never two rungs of one player.
    ladder = [_proj(threshold=t, line=t - 0.5, odds=o, model_p=p, fair=f)
              for t, o, p, f in ((15.0, -400, 0.92, 0.76), (20.0, -250, 0.88, 0.67),
                                 (25.0, -160, 0.82, 0.58))]
    other = [_proj(key=f"p{g}", fd_event_id=f"g{g}", odds=-180) for g in range(2, 4)]
    t = altparlay.build(altparlay.double_up_proj_legs(ladder + other), "double_up")
    mine = [l for l in t["legs"] if l["key"] == "a receiver"]
    assert len(mine) <= 1 and t["decimal_odds"] >= 2.0


def test_the_projection_lotto_may_take_two_legs_from_one_game():
    assert altparlay.KINDS["lotto"]["per_game"] == 2
    assert altparlay.PAPER["lotto_price"]["per_game"] == 1
