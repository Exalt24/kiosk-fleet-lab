import json
import time

import pytest

from conftest import MASTER, World, png_b64


def text_slide(**kw):
    return {"kind": "text", "title": "Special", "body": "x", **kw}


# ---------------------------------------------------------------- pairing and the device lifecycle
def test_pending_tablet_gets_a_code_and_empty_playlist(world):
    reg = world.c.post("/api/device/register").json()
    h = {"Authorization": f"Bearer {reg['token']}"}
    cfg = world.config(h)
    assert cfg["state"] == "pending" and cfg["slides"] == [] and cfg["pair_code"] == reg["pair_code"]
    assert len(reg["pair_code"]) == 6 and not set(reg["pair_code"]) & set("01OIL")
    qr = world.c.get("/api/device/pair.png", headers=h)
    assert qr.status_code == 200 and qr.content.startswith(b"\x89PNG")


def test_operator_activates_with_the_code_and_the_tablet_turns_active(world):
    dev, h = world.tablet(world.alpha)
    assert world.config(h)["state"] == "active"
    assert world.c.get("/api/device/pair.png", headers=h).status_code == 409  # code is spent


def test_a_code_works_once_and_a_wrong_code_is_refused(world):
    reg = world.c.post("/api/device/register").json()
    r1 = world.c.post("/api/operator/devices/activate", json={"code": reg["pair_code"].lower()}, headers=world.alpha)
    assert r1.status_code == 200  # case does not matter when typing a code from a screen
    assert world.c.post("/api/operator/devices/activate", json={"code": reg["pair_code"]}, headers=world.beta).status_code == 404
    assert world.c.post("/api/operator/devices/activate", json={"code": "ZZZZZZ"}, headers=world.alpha).status_code == 404


def test_expired_code_is_refused(world):
    reg = world.c.post("/api/device/register").json()
    world.app.state.conn.execute("UPDATE devices SET created=? WHERE id=?", (int(time.time()) - 25 * 3600, reg["device_id"]))
    r = world.c.post("/api/operator/devices/activate", json={"code": reg["pair_code"]}, headers=world.alpha)
    assert r.status_code == 404


def test_config_uses_etag_so_an_unchanged_playlist_costs_nothing(world):
    _, h = world.tablet(world.alpha)
    first = world.c.get("/api/device/config", headers=h)
    again = world.c.get("/api/device/config", headers={**h, "If-None-Match": first.headers["ETag"]})
    assert again.status_code == 304
    world.c.post("/api/operator/slides", json=text_slide(), headers=world.alpha)
    changed = world.c.get("/api/device/config", headers={**h, "If-None-Match": first.headers["ETag"]})
    assert changed.status_code == 200 and len(changed.json()["slides"]) == 1


def test_unauthenticated_and_cross_role_calls_are_refused(world):
    assert world.c.get("/api/device/config").status_code == 401
    assert world.c.get("/api/master/devices", headers=world.alpha).status_code == 401
    assert world.c.get("/api/operator/slides", headers=world.m).status_code == 401  # master is not an operator account
    _, h = world.tablet(world.alpha)
    assert world.c.get("/api/operator/slides", headers=h).status_code == 401


# ---------------------------------------------------------------- operators only see their own business
def test_operator_cannot_read_or_touch_another_business(world):
    a_dev, a_h = world.tablet(world.alpha)
    sid = world.c.post("/api/operator/slides", json=text_slide(title="Alpha only"), headers=world.alpha).json()["id"]
    assert world.c.get("/api/operator/slides", headers=world.beta).json() == []
    assert world.c.delete(f"/api/operator/slides/{sid}", headers=world.beta).status_code == 404
    assert world.c.patch(f"/api/operator/slides/{sid}", json={"title": "hijack"}, headers=world.beta).status_code == 404
    assert world.c.get(f"/api/operator/devices/{a_dev}/preview", headers=world.beta).status_code == 404
    assert world.c.get("/api/operator/devices", headers=world.beta).json() == []
    assert [s["title"] for s in world.config(a_h)["slides"]] == ["Alpha only"]


# ---------------------------------------------------------------- master control beats operator settings
def test_reserved_master_slot_cannot_be_removed_or_edited_by_an_operator(world):
    _, h = world.tablet(world.alpha)
    mid = world.c.post("/api/master/slides", json=text_slide(title="House ad", reserved=True), headers=world.m).json()["id"]
    assert world.c.delete(f"/api/operator/slides/{mid}", headers=world.alpha).status_code == 404
    assert world.c.patch(f"/api/operator/slides/{mid}", json={"title": "x"}, headers=world.alpha).status_code == 404
    assert [s["title"] for s in world.config(h)["slides"]] == ["House ad"]


def test_reserved_slot_frequency_and_order(world):
    _, h = world.tablet(world.alpha)
    for i in range(4):
        world.c.post("/api/operator/slides", json=text_slide(title=f"op{i}"), headers=world.alpha)
    world.c.post("/api/master/slides", json=text_slide(title="M", reserved=True, every_n=2), headers=world.m)
    assert [s["title"] for s in world.config(h)["slides"]] == ["op0", "op1", "M", "op2", "op3", "M"]


def test_master_can_block_edit_and_remove_operator_content(world):
    _, h = world.tablet(world.alpha)
    sid = world.c.post("/api/operator/slides", json=text_slide(title="Dubious"), headers=world.alpha).json()["id"]
    world.c.patch(f"/api/master/slides/{sid}", json={"status": "blocked"}, headers=world.m)
    assert world.config(h)["slides"] == []
    # the operator may keep editing it, but cannot approve it again
    world.c.patch(f"/api/operator/slides/{sid}", json={"title": "Now fine", "status": "approved"}, headers=world.alpha)
    assert world.config(h)["slides"] == []
    world.c.patch(f"/api/master/slides/{sid}", json={"status": "approved", "title": "Edited by master"}, headers=world.m)
    assert [s["title"] for s in world.config(h)["slides"]] == ["Edited by master"]
    assert world.c.delete(f"/api/master/slides/{sid}", headers=world.m).status_code == 200
    assert world.config(h)["slides"] == []


def test_master_targets_one_business_or_one_tablet(world):
    a1, h1 = world.tablet(world.alpha)
    a2, h2 = world.tablet(world.alpha)
    b1, h3 = world.tablet(world.beta)
    world.c.post("/api/master/slides", json=text_slide(title="Network"), headers=world.m)
    world.c.post("/api/master/slides", json=text_slide(title="Alpha only", target_business_id=world.biz["Alpha Grill"]), headers=world.m)
    world.c.post("/api/master/slides", json=text_slide(title="One tablet", target_device_id=a2), headers=world.m)
    titles = lambda h: sorted(s["title"] for s in world.config(h)["slides"])
    assert titles(h1) == ["Alpha only", "Network"]
    assert titles(h2) == ["Alpha only", "Network", "One tablet"]
    assert titles(h3) == ["Network"]


def test_deactivated_tablet_and_suspended_business_play_nothing(world):
    dev, h = world.tablet(world.alpha)
    world.c.post("/api/operator/slides", json=text_slide(), headers=world.alpha)
    world.c.post(f"/api/master/devices/{dev}/deactivate", json={}, headers=world.m)
    cfg = world.config(h)
    assert cfg["state"] == "deactivated" and cfg["slides"] == []
    world.c.post(f"/api/master/devices/{dev}/deactivate", json={"deactivated": False}, headers=world.m)
    assert len(world.config(h)["slides"]) == 1
    world.c.patch(f"/api/master/businesses/{world.biz['Alpha Grill']}", json={"suspended": True}, headers=world.m)
    assert world.config(h)["state"] == "suspended" and world.config(h)["slides"] == []
    assert world.c.get("/api/operator/slides", headers=world.alpha).status_code == 403
    assert world.c.get("/api/me", headers=world.alpha).status_code == 401


def test_a_deactivated_tablet_cannot_fetch_media_or_report_events(world):
    dev, h = world.tablet(world.alpha)
    sid = world.c.post("/api/operator/slides", json={"kind": "image", "image_b64": png_b64()}, headers=world.alpha).json()["id"]
    assert world.c.get(f"/api/device/media/{sid}.png", headers=h).status_code == 200
    world.c.post(f"/api/master/devices/{dev}/deactivate", json={}, headers=world.m)
    assert world.c.get(f"/api/device/media/{sid}.png", headers=h).status_code == 404
    ev = [{"eid": "1", "slide_id": sid, "kind": "impression", "at": 1, "duration_ms": 1}]
    assert world.c.post("/api/device/events", json=ev, headers=h).status_code == 403


def test_a_tablet_cannot_fetch_another_businesss_media(world):
    _, h_beta = world.tablet(world.beta)
    sid = world.c.post("/api/operator/slides", json={"kind": "image", "image_b64": png_b64()}, headers=world.alpha).json()["id"]
    assert world.c.get(f"/api/device/media/{sid}.png", headers=h_beta).status_code == 404


def test_feature_switch_turns_the_ai_tools_off(world):
    world.c.patch(f"/api/master/businesses/{world.biz['Alpha Grill']}", json={"features": {"ai": False}}, headers=world.m)
    r = world.c.post("/api/operator/slides/generate", json={"prompt": "Create a promotion for our $5 Taco Tuesday"}, headers=world.alpha)
    assert r.status_code == 403
    assert world.c.post("/api/operator/slides/generate", json={"prompt": "Create a promotion for our $5 Taco Tuesday"}, headers=world.beta).status_code == 201


# ---------------------------------------------------------------- AI slide
def test_generate_makes_an_image_slide_with_the_models_copy(world):
    _, h = world.tablet(world.alpha)
    r = world.c.post("/api/operator/slides/generate", json={"prompt": "Create a promotion for our $5 Taco Tuesday special"}, headers=world.alpha)
    assert r.status_code == 201 and r.json()["title"] == "Taco Tuesday"
    cfg = world.config(h)
    assert cfg["slides"][0]["kind"] == "image" and cfg["slides"][0]["has_image"]
    png = world.c.get(f"/api/device/media/{cfg['slides'][0]['id']}.png", headers=h)
    assert png.content.startswith(b"\x89PNG")


def test_bad_model_output_is_cleaned_or_refused(tmp_path):
    from kiosk_server import ai
    assert ai.clean({"title": "T" * 90, "body": "b" * 500, "bg": "#ffffff", "fg": "#fefefe"}) == {
        "title": "T" * 40, "body": "b" * 120, "bg": "#1b2a41", "fg": "#ffffff"}  # unreadable colours replaced
    assert ai.clean({"title": "ok", "bg": "javascript:1", "fg": "red"})["bg"] == "#1b2a41"
    with pytest.raises(ai.AIError):
        ai.clean({"title": "  ", "body": "x"})

    def broken(prompt):
        raise ai.AIError("down")
    w = World(tmp_path, ai=broken)
    assert w.c.post("/api/operator/slides/generate", json={"prompt": "something to promote"}, headers=w.alpha).status_code == 502
    assert w.c.post("/api/operator/slides/generate", json={"prompt": "hi"}, headers=w.alpha).status_code == 422


# ---------------------------------------------------------------- input validation
@pytest.mark.parametrize("bad", [
    {"qr_url": "javascript:alert(1)"}, {"duration_s": 0}, {"bg": "red"}, {"minute_from": 2000}, {"days": 200},
    {"kind": "image"}, {"kind": "image", "image_b64": "not base64!!"}, {"kind": "image", "image_b64": "aGVsbG8="},
])
def test_invalid_slides_are_refused(world, bad):
    r = world.c.post("/api/operator/slides", json={**text_slide(), **bad}, headers=world.alpha)
    assert r.status_code in (413, 422)


def test_operator_cannot_set_master_only_fields(world):
    _, h = world.tablet(world.beta)
    sid = world.c.post("/api/operator/slides", json={**text_slide(), "reserved": True, "target_business_id": world.biz["Beta Bar"]}, headers=world.alpha).json()["id"]
    row = world.c.get("/api/master/slides", headers=world.m).json()
    mine = next(s for s in row if s["id"] == sid)
    assert mine["reserved"] is False and mine["business_id"] == world.biz["Alpha Grill"]
    assert world.config(h)["slides"] == []


# ---------------------------------------------------------------- events, scans and statistics
def test_events_are_idempotent_so_an_offline_retry_does_not_double_count(world):
    dev, h = world.tablet(world.alpha)
    sid = world.c.post("/api/operator/slides", json=text_slide(title="S"), headers=world.alpha).json()["id"]
    batch = [{"eid": f"e{i}", "slide_id": sid, "kind": "impression", "at": int(time.time()), "duration_ms": 8000} for i in range(3)]
    assert world.c.post("/api/device/events", json=batch, headers=h).json()["accepted"] == 3
    assert world.c.post("/api/device/events", json=batch + [{"eid": "e9", "slide_id": sid, "kind": "impression", "at": int(time.time()), "duration_ms": 4000}], headers=h).json()["accepted"] == 1
    st = world.c.get("/api/operator/stats", headers=world.alpha).json()
    assert st["per_slide"][0]["impressions"] == 4 and st["per_slide"][0]["avg_view_ms"] == 7000


def test_qr_scan_redirects_and_is_counted_for_the_right_business(world):
    dev, h = world.tablet(world.alpha)
    sid = world.c.post("/api/operator/slides", json=text_slide(qr_url="https://example.com/menu"), headers=world.alpha).json()["id"]
    img = world.c.get(f"/api/device/slide_qr/{sid}.png", headers=h)
    assert img.status_code == 200 and img.content.startswith(b"\x89PNG")
    r = world.c.get(f"/q/{sid}/{dev}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "https://example.com/menu"
    assert world.c.get(f"/q/{sid}/{dev}", follow_redirects=False).status_code == 302
    assert world.c.get("/api/operator/stats", headers=world.alpha).json()["per_slide"][0]["qr_scans"] == 2
    assert world.c.get("/api/operator/stats", headers=world.beta).json()["per_slide"] == []
    plain = world.c.post("/api/operator/slides", json=text_slide(), headers=world.alpha).json()["id"]
    assert world.c.get(f"/q/{plain}/{dev}", follow_redirects=False).status_code == 404


def test_master_statistics_cover_every_business_and_online_devices(world):
    d1, h1 = world.tablet(world.alpha)
    d2, h2 = world.tablet(world.beta)
    s1 = world.c.post("/api/operator/slides", json=text_slide(), headers=world.alpha).json()["id"]
    s2 = world.c.post("/api/operator/slides", json=text_slide(), headers=world.beta).json()["id"]
    now = int(time.time())
    world.c.post("/api/device/events", json=[{"eid": "a", "slide_id": s1, "kind": "impression", "at": now, "duration_ms": 1}], headers=h1)
    world.c.post("/api/device/events", json=[{"eid": "b", "slide_id": s2, "kind": "impression", "at": now, "duration_ms": 1}] * 2, headers=h2)
    st = world.c.get("/api/master/stats", headers=world.m).json()
    assert {b["name"]: b["impressions"] for b in st["per_business"]} == {"Alpha Grill": 1, "Beta Bar": 1}
    assert st["devices"] == {"online": 2, "total": 2}


def test_offline_detection_and_playing_now_preview(world):
    dev, h = world.tablet(world.alpha, label="front window")
    world.c.post("/api/operator/slides", json=text_slide(title="Always"), headers=world.alpha)
    world.c.post("/api/operator/slides", json=text_slide(title="Never today", end_at=1), headers=world.alpha)
    assert world.c.get("/api/master/devices", headers=world.m).json()[0]["online"] is False  # paired, never phoned in
    world.config(h)
    row = world.c.get("/api/master/devices", headers=world.m).json()[0]
    assert row["online"] and [s["title"] for s in row["playing_now"]] == ["Always"]
    world.app.state.conn.execute("UPDATE devices SET last_seen=? WHERE id=?", (int(time.time()) - 600, dev))
    assert world.c.get("/api/master/devices", headers=world.m).json()[0]["online"] is False


# ---------------------------------------------------------------- app update channel
def test_release_upload_and_download_round_trip(world):
    _, h = world.tablet(world.alpha)
    assert world.config(h)["app"] is None
    apk = b"PK\x03\x04" + b"x" * 100
    up = world.c.put("/api/master/app-release?version_code=7", content=apk, headers=world.m).json()
    cfg = world.config(h)
    assert cfg["app"] == {"version_code": 7, "sha256": up["sha256"]}
    assert world.c.get("/api/device/app.apk", headers=h).content == apk
    assert world.c.put("/api/master/app-release?version_code=8", content=b"nope", headers=world.m).status_code == 422
    assert world.c.put("/api/master/app-release?version_code=8", content=apk, headers=world.alpha).status_code == 401


def test_server_refuses_to_start_without_a_strong_master_token(tmp_path):
    from kiosk_server.app import create_app
    with pytest.raises(RuntimeError):
        create_app(str(tmp_path / "x.db"), "short")


def test_dashboard_page_is_served(world):
    r = world.c.get("/dashboard")
    assert r.status_code == 200 and "Fleet control" in r.text
    assert world.c.get("/activate?code=ABC234", follow_redirects=False).headers["location"] == "/dashboard?code=ABC234"
