"""Paying for a game from a phone: a purchase belongs to one tablet, paying opens a timed pass, money is counted per business."""
from __future__ import annotations

import random

import pytest

from kiosk_server import app as app_mod
from kiosk_server import db as dbm


def games_on(world, price=199, name="Alpha Grill"):
    world.c.patch(f"/api/master/businesses/{world.biz[name]}", json={"features": {"games": True}}, headers=world.m)
    world.c.patch("/api/master/games/memory", json={"price_cents": price}, headers=world.m)


def buy(world, h, game="memory"):
    return world.c.post("/api/device/purchases", json={"game": game}, headers=h)


def pay(world, pid):
    return world.c.post(f"/pay/{pid}/confirm", follow_redirects=False)


class Clock:
    def __init__(self, monkeypatch, start=1_800_000_000):
        self.t = start
        monkeypatch.setattr(dbm, "now", lambda: self.t)


@pytest.fixture
def clock(monkeypatch):
    return Clock(monkeypatch)


def test_a_purchase_is_pending_then_paid_then_runs_out(world, clock, monkeypatch):
    monkeypatch.setenv("KIOSK_PASS_S", "600")
    _, h = world.tablet(world.alpha)
    games_on(world)
    p = buy(world, h)
    assert p.status_code == 201 and p.json()["status"] == "pending" and p.json()["pay_url"].endswith("/pay/" + p.json()["id"])
    pid = p.json()["id"]
    assert world.c.get(f"/api/device/purchases/{pid}", headers=h).json()["status"] == "pending"
    assert pay(world, pid).status_code == 303
    got = world.c.get(f"/api/device/purchases/{pid}", headers=h).json()
    assert got["status"] == "paid" and got["seconds_left"] == 600
    clock.t += 599
    assert world.c.get(f"/api/device/purchases/{pid}", headers=h).json()["seconds_left"] == 1
    clock.t += 1
    got = world.c.get(f"/api/device/purchases/{pid}", headers=h).json()
    assert got["status"] == "expired" and got["seconds_left"] == 0


def test_paying_twice_does_not_extend_the_pass_or_count_twice(world, clock, monkeypatch):
    monkeypatch.setenv("KIOSK_PASS_S", "600")
    _, h = world.tablet(world.alpha)
    games_on(world)
    pid = buy(world, h).json()["id"]
    pay(world, pid)
    clock.t += 300
    pay(world, pid)
    assert world.c.get(f"/api/device/purchases/{pid}", headers=h).json()["seconds_left"] == 300
    assert world.c.get("/api/operator/stats", headers=world.alpha).json()["revenue"] == [{"game": "memory", "passes": 1, "cents": 199}]


def test_an_unpaid_link_expires(world, clock):
    _, h = world.tablet(world.alpha)
    games_on(world)
    pid = buy(world, h).json()["id"]
    clock.t += app_mod.PURCHASE_TTL_S + 1
    assert world.c.get(f"/api/device/purchases/{pid}", headers=h).json()["status"] == "expired"
    assert pay(world, pid).status_code == 410
    assert "expired" in world.c.get(f"/pay/{pid}").text


def test_only_a_priced_enabled_offered_game_can_be_bought(world):
    _, h = world.tablet(world.alpha)
    assert buy(world, h).status_code == 404                      # the business has games switched off
    games_on(world)
    assert buy(world, h, "tictactoe").status_code == 422         # free
    assert buy(world, h, "chess").status_code == 404            # not a game
    world.c.patch("/api/master/games/memory", json={"enabled": False}, headers=world.m)
    assert buy(world, h).status_code == 404                      # the master switched it off


def test_a_purchase_belongs_to_one_tablet(world):
    _, h1 = world.tablet(world.alpha)
    _, h2 = world.tablet(world.alpha, label="second")
    games_on(world)
    pid = buy(world, h1).json()["id"]
    assert world.c.get(f"/api/device/purchases/{pid}", headers=h2).status_code == 404
    assert world.c.get(f"/api/device/purchases/{pid}/qr.png", headers=h2).status_code == 404
    qr = world.c.get(f"/api/device/purchases/{pid}/qr.png", headers=h1)
    assert qr.status_code == 200 and qr.content.startswith(b"\x89PNG")


def test_a_deactivated_tablet_cannot_start_a_purchase(world):
    dev, h = world.tablet(world.alpha)
    games_on(world)
    world.c.post(f"/api/master/devices/{dev}/deactivate", json={}, headers=world.m)
    assert buy(world, h).status_code == 403


def test_the_pay_page_shows_the_price_and_unknown_links_are_404(world):
    _, h = world.tablet(world.alpha)
    games_on(world, price=250)
    pid = buy(world, h).json()["id"]
    page = world.c.get(f"/pay/{pid}")
    assert page.status_code == 200 and "$2.50" in page.text and "Memory match" in page.text
    assert world.c.get("/pay/nope").status_code == 404
    assert world.c.post("/pay/nope/confirm", follow_redirects=False).status_code == 404


def test_revenue_is_counted_for_the_business_that_took_it(world):
    _, ha = world.tablet(world.alpha)
    _, hb = world.tablet(world.beta)
    games_on(world)
    games_on(world, price=300, name="Beta Bar")
    pay(world, buy(world, ha).json()["id"])
    pay(world, buy(world, hb).json()["id"])
    buy(world, hb)  # never paid
    assert world.c.get("/api/operator/stats", headers=world.alpha).json()["revenue"] == [{"game": "memory", "passes": 1, "cents": 300}]
    assert world.c.get("/api/master/stats", headers=world.m).json()["revenue"] == [{"game": "memory", "passes": 2, "cents": 600}]


@pytest.mark.parametrize("seed", range(12))
def test_random_worlds_keep_the_money_rules(world, clock, monkeypatch, seed):
    """Tablets of two businesses buy, pay (or not, or twice) and the clock moves; every rule must hold at every step."""
    monkeypatch.setenv("KIOSK_PASS_S", "90")
    rnd = random.Random(seed)
    games_on(world)
    games_on(world, price=300, name="Beta Bar")
    tablets = [(name, *world.tablet(world.op[name], label=f"{name}{i}")) for name in ("Alpha Grill", "Beta Bar") for i in range(2)]
    bought = []  # (purchase id, tablet index, paid_at or None)
    for _ in range(25):
        action = rnd.choice(["buy", "buy", "pay", "pay_again", "wait", "wait_long"])
        i = rnd.randrange(len(tablets))
        if action == "buy":
            r = buy(world, tablets[i][2])
            assert r.status_code == 201
            bought.append([r.json()["id"], i, None, r.json()["amount_cents"]])
        elif action in ("pay", "pay_again") and bought:
            rec = rnd.choice(bought)
            before = rec[2]
            r = pay(world, rec[0])
            if r.status_code == 303 and rec[2] is None:
                rec[2] = clock.t
            elif r.status_code == 303 and before is not None:
                assert rec[2] == before                       # a second payment never restarts the pass
        elif action == "wait":
            clock.t += rnd.randrange(1, 40)
        else:
            clock.t += rnd.randrange(60, 1200)
        for pid, ti, paid_at, amount in bought:
            owner = tablets[ti]
            view = world.c.get(f"/api/device/purchases/{pid}", headers=owner[2]).json()
            other = tablets[(ti + 1) % len(tablets)]
            assert world.c.get(f"/api/device/purchases/{pid}", headers=other[2]).status_code == 404
            assert view["amount_cents"] == amount and view["seconds_left"] >= 0
            if paid_at is not None:
                alive = clock.t < paid_at + 90
                assert view["status"] == ("paid" if alive else "expired")
                assert view["seconds_left"] == (paid_at + 90 - clock.t if alive else 0)
            else:
                assert view["status"] in ("pending", "expired") and view["seconds_left"] == 0
    for name in ("Alpha Grill", "Beta Bar"):
        mine = [rec for rec in bought if rec[2] is not None and tablets[rec[1]][0] == name]
        rev = world.c.get("/api/operator/stats?days=366", headers=world.op[name]).json()["revenue"]
        assert sum(r["cents"] for r in rev) == sum(rec[3] for rec in mine)
        assert sum(r["passes"] for r in rev) == len(mine)


def test_paying_a_paid_purchase_late_just_shows_the_page_again(world, clock, monkeypatch):
    """A second tap on an old pay link must not answer 'expired' for a purchase that was already paid."""
    monkeypatch.setenv("KIOSK_PASS_S", str(app_mod.PURCHASE_TTL_S * 4))
    _, h = world.tablet(world.alpha)
    games_on(world)
    pid = buy(world, h).json()["id"]
    assert pay(world, pid).status_code == 303
    clock.t += app_mod.PURCHASE_TTL_S + 60
    assert pay(world, pid).status_code == 303
    assert world.c.get(f"/api/device/purchases/{pid}", headers=h).json()["status"] == "paid"
