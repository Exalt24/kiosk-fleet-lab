"""Seeded random platforms, checked against the rules that must hold for every tablet.

Each world mixes the dimensions that cross in real use: several businesses, tablets in
every state (pending, active, deactivated, in a suspended business), operator and master
slides, reserved slots with different frequencies, slides targeted at a business or one
tablet, blocked slides, and a master changing things between reads."""
import random

import pytest

from kiosk_server import playlist as pl
from conftest import World

SEEDS = range(40)


def build_world(tmp_path, seed):
    rnd = random.Random(seed)
    w = World(tmp_path)
    extra = w.c.post("/api/master/businesses", json={"name": "Gamma Club"}, headers=w.m).json()["id"]
    tok = w.c.post("/api/master/operators", json={"business_id": extra, "name": "g"}, headers=w.m).json()["token"]
    ops = {w.biz["Alpha Grill"]: w.alpha, w.biz["Beta Bar"]: w.beta, extra: {"Authorization": f"Bearer {tok}"}}
    devices = []  # (device_id, headers, business_id)
    for bid, op in ops.items():
        for _ in range(rnd.randint(1, 3)):
            d, h = w.tablet(op)
            devices.append((d, h, bid))
    slides = []  # dicts describing what we created
    for bid, op in ops.items():
        for i in range(rnd.randint(0, 5)):
            sid = w.c.post("/api/operator/slides", json={"kind": "text", "title": f"op{bid}-{i}"}, headers=op).json()["id"]
            slides.append({"id": sid, "owner": bid, "reserved": False, "target_b": None, "target_d": None, "blocked": False})
    for i in range(rnd.randint(0, 5)):
        reserved = rnd.random() < 0.6
        tb = rnd.choice([None, None, rnd.choice(list(ops))])
        td = rnd.choice([None, None, None, rnd.choice(devices)[0]])
        body = {"kind": "text", "title": f"m{i}", "reserved": reserved, "every_n": rnd.randint(1, 4)}
        if tb:
            body["target_business_id"] = tb
        if td:
            body["target_device_id"] = td
        sid = w.c.post("/api/master/slides", json=body, headers=w.m).json()["id"]
        slides.append({"id": sid, "owner": None, "reserved": reserved, "every_n": body["every_n"], "target_b": tb, "target_d": td, "blocked": False})
    for s in slides:
        if rnd.random() < 0.15:
            w.c.patch(f"/api/master/slides/{s['id']}", json={"status": "blocked"}, headers=w.m)
            s["blocked"] = True
    states = {}
    for d, h, bid in devices:
        roll = rnd.random()
        if roll < 0.15:
            w.c.post(f"/api/master/devices/{d}/deactivate", json={}, headers=w.m)
            states[d] = "deactivated"
    for bid in ops:
        if rnd.random() < 0.15:
            w.c.patch(f"/api/master/businesses/{bid}", json={"suspended": True}, headers=w.m)
            for d, h, b in devices:
                if b == bid and d not in states:
                    states[d] = "suspended"
    return w, devices, slides, states


def expected_ids(slides, d, bid):
    ops = [s for s in slides if s["owner"] == bid and not s["blocked"]]
    masters = [s for s in slides if s["owner"] is None and not s["blocked"]
               and s["target_b"] in (None, bid) and s["target_d"] in (None, d)]
    return ops, masters


@pytest.mark.parametrize("seed", SEEDS)
def test_playlist_invariants_hold_in_random_worlds(tmp_path, seed):
    w, devices, slides, states = build_world(tmp_path, seed)
    for d, h, bid in devices:
        cfg = w.config(h)
        ids = [s["id"] for s in cfg["slides"]]
        if d in states:
            assert cfg["state"] == states[d] and ids == []          # no play when stopped, whatever the slides say
            continue
        ops, masters = expected_ids(slides, d, bid)
        assert cfg["state"] == "active"
        op_ids = [s["id"] for s in ops]
        assert [i for i in ids if i in set(op_ids)] == op_ids         # every own slide once, in order
        assert not {s["id"] for s in slides if s["blocked"]} & set(ids)  # blocked never plays
        foreign = {s["id"] for s in slides if s["owner"] not in (None, bid)}
        assert not foreign & set(ids)                                  # nothing from another business
        for m in masters:                                              # master control reaches the tablet
            count = ids.count(m["id"])
            if m["reserved"]:
                want = max(1, len(op_ids) // m["every_n"]) if op_ids else 1
                assert count == want, (seed, m, ids)
            else:
                assert count == 1
        assert len(ids) == len(op_ids) + sum(ids.count(m["id"]) for m in masters)
        again = w.config(h)
        assert again["version"] == cfg["version"]                      # a read changes nothing
    # a change in a slide's text must change the version a tablet compares
    live = [(d, h) for d, h, b in devices if d not in states]
    if live and slides:
        d, h = live[0]
        before = w.config(h)["version"]
        target = next((s for s in w.config(h)["slides"]), None)
        if target:
            w.c.patch(f"/api/master/slides/{target['id']}", json={"title": "changed-by-master"}, headers=w.m)
            assert w.config(h)["version"] != before


@pytest.mark.parametrize("seed", range(15))
def test_event_delivery_is_idempotent_under_random_duplicates_and_reordering(tmp_path, seed):
    rnd = random.Random(seed)
    w = World(tmp_path)
    dev, h = w.tablet(w.alpha)
    sid = w.c.post("/api/operator/slides", json={"kind": "text", "title": "s"}, headers=w.alpha).json()["id"]
    distinct = [{"eid": f"u{i}", "slide_id": sid, "kind": rnd.choice(["impression", "touch"]), "at": 1_800_000_000 + i, "duration_ms": 1000}
                for i in range(rnd.randint(1, 30))]
    delivered = []
    for _ in range(rnd.randint(2, 6)):                                # the tablet retries after a dropped connection
        batch = rnd.sample(distinct, k=rnd.randint(1, len(distinct)))
        delivered += batch
        w.c.post("/api/device/events", json=batch, headers=h)
    w.c.post("/api/device/events", json=distinct, headers=h)          # the final flush sends everything again
    total = w.app.state.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    assert total == len(distinct)
    imp = sum(1 for e in distinct if e["kind"] == "impression")
    st = w.c.get("/api/operator/stats?days=3660", headers=w.alpha).json()["per_slide"]
    assert (st[0]["impressions"] or 0) == imp


def test_interleave_never_loses_or_duplicates_an_operator_slide():
    rnd = random.Random(7)
    for _ in range(300):
        ops = [{"id": i, "every_n": 1, "reserved": 0} for i in range(rnd.randint(0, 8))]
        masters = [{"id": 100 + j, "every_n": rnd.randint(1, 5), "reserved": rnd.randint(0, 1)} for j in range(rnd.randint(0, 4))]
        out = [r["id"] for r in pl.interleave(ops, masters)]
        assert [i for i in out if i < 100] == [o["id"] for o in ops]
        assert set(out) == {o["id"] for o in ops} | {m["id"] for m in masters}
