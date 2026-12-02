"""Games on the tablet: a business switch, a master switch per game, a price that keeps a game off, play statistics."""
import time


def set_games(world, business, on):
    r = world.c.patch(f"/api/master/businesses/{world.biz[business]}", json={"features": {"games": on}}, headers=world.m)
    assert r.status_code == 200, r.text


def game_ids(cfg):
    return [g["id"] for g in cfg["games"]]


def test_games_are_off_until_the_master_turns_them_on_for_the_business(world):
    _, h = world.tablet(world.alpha)
    assert world.config(h)["games"] == []
    set_games(world, "Alpha Grill", True)
    assert game_ids(world.config(h)) == ["memory", "tictactoe"]


def test_one_business_switch_does_not_turn_games_on_for_another(world):
    _, ha = world.tablet(world.alpha)
    _, hb = world.tablet(world.beta)
    set_games(world, "Alpha Grill", True)
    assert game_ids(world.config(ha)) and world.config(hb)["games"] == []


def test_the_master_can_disable_one_game_everywhere(world):
    _, h = world.tablet(world.alpha)
    set_games(world, "Alpha Grill", True)
    r = world.c.patch("/api/master/games/memory", json={"enabled": False}, headers=world.m)
    assert r.json()["enabled"] == 0
    assert game_ids(world.config(h)) == ["tictactoe"]
    world.c.patch("/api/master/games/memory", json={"enabled": True}, headers=world.m)
    assert game_ids(world.config(h)) == ["memory", "tictactoe"]


def test_a_priced_game_is_offered_with_its_price(world):
    _, h = world.tablet(world.alpha)
    set_games(world, "Alpha Grill", True)
    world.c.patch("/api/master/games/tictactoe", json={"price_cents": 199}, headers=world.m)
    prices = {g["id"]: g["price_cents"] for g in world.config(h)["games"]}
    assert prices == {"memory": 0, "tictactoe": 199}
    world.c.patch("/api/master/games/tictactoe", json={"price_cents": 0}, headers=world.m)
    assert {g["id"]: g["price_cents"] for g in world.config(h)["games"]}["tictactoe"] == 0


def test_bad_prices_and_unknown_games_are_refused(world):
    assert world.c.patch("/api/master/games/memory", json={"price_cents": -1}, headers=world.m).status_code == 422
    assert world.c.patch("/api/master/games/memory", json={"price_cents": 1.5}, headers=world.m).status_code == 422
    assert world.c.patch("/api/master/games/chess", json={"enabled": False}, headers=world.m).status_code == 404


def test_an_operator_cannot_touch_the_game_catalog(world):
    assert world.c.get("/api/master/games", headers=world.alpha).status_code in (401, 403)
    assert world.c.patch("/api/master/games/memory", json={"enabled": False}, headers=world.alpha).status_code in (401, 403)


def test_game_plays_are_counted_per_business_and_never_twice(world):
    dev, h = world.tablet(world.alpha)
    _, hb = world.tablet(world.beta)
    ev = {"eid": "g1", "slide_id": 0, "kind": "game", "game": "tictactoe", "at": int(time.time()), "duration_ms": 12000}
    assert world.c.post("/api/device/events", json=[ev, ev], headers=h).json()["accepted"] == 1
    world.c.post("/api/device/events", json=[{**ev, "eid": "g2", "game": "memory", "duration_ms": 8000}], headers=h)
    world.c.post("/api/device/events", json=[{**ev, "eid": "b1"}], headers=hb)
    mine = world.c.get("/api/operator/stats", headers=world.alpha).json()["per_game"]
    assert {g["game"]: g["plays"] for g in mine} == {"tictactoe": 1, "memory": 1}
    allg = world.c.get("/api/master/stats", headers=world.m).json()["per_game"]
    assert {g["game"]: g["plays"] for g in allg} == {"tictactoe": 2, "memory": 1}
    assert {g["game"]: g["play_ms"] for g in allg}["tictactoe"] == 24000


def test_a_made_up_game_name_is_not_stored(world):
    _, h = world.tablet(world.alpha)
    ev = {"eid": "x", "slide_id": 0, "kind": "game", "game": "chess", "at": int(time.time()), "duration_ms": 1}
    assert world.c.post("/api/device/events", json=[ev], headers=h).json()["accepted"] == 0


def test_a_suspended_business_gets_no_games(world):
    _, h = world.tablet(world.alpha)
    set_games(world, "Alpha Grill", True)
    world.c.patch(f"/api/master/businesses/{world.biz['Alpha Grill']}", json={"suspended": True}, headers=world.m)
    assert world.config(h)["games"] == []
