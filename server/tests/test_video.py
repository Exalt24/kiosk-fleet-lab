"""Video slides: an operator uploads an MP4, the tablet downloads it, and every wrong case is refused."""
from __future__ import annotations

from kiosk_server import app as app_mod

from conftest import png_b64

MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64


def upload(world, headers, body=MP4, title="Menu loop"):
    return world.c.post(f"/api/operator/slides/video?title={title}&duration_s=9", content=body, headers=headers)


def test_an_uploaded_video_reaches_the_tablet_as_a_video_not_a_picture(world):
    _, h = world.tablet(world.alpha)
    r = upload(world, world.alpha)
    assert r.status_code == 201
    sid = r.json()["id"]
    slide = world.config(h)["slides"][0]
    assert slide["id"] == sid and slide["has_video"] is True and slide["has_image"] is False and slide["duration_s"] == 9
    got = world.c.get(f"/api/device/media/{sid}.mp4", headers=h)
    assert got.status_code == 200 and got.content == MP4 and got.headers["content-type"] == "video/mp4"
    assert world.c.get(f"/api/device/media/{sid}.png", headers=h).status_code == 404  # never a clip served as a picture


def test_a_picture_slide_is_not_offered_as_a_video(world):
    _, h = world.tablet(world.alpha)
    sid = world.c.post("/api/operator/slides", json={"kind": "image", "image_b64": png_b64()}, headers=world.alpha).json()["id"]
    assert world.config(h)["slides"][0]["has_video"] is False
    assert world.c.get(f"/api/device/media/{sid}.mp4", headers=h).status_code == 404


def test_only_mp4_is_accepted_and_the_size_is_capped(world, monkeypatch):
    assert upload(world, world.alpha, body=b"GIF89a" + b"\x00" * 40).status_code == 422
    assert upload(world, world.alpha, body=b"").status_code == 422
    monkeypatch.setattr(app_mod, "MAX_VIDEO", 50)
    assert upload(world, world.alpha, body=MP4).status_code == 413
    assert world.c.post("/api/operator/slides", json={"kind": "video"}, headers=world.alpha).status_code == 422


def test_another_business_cannot_see_or_fetch_the_video(world):
    _, h_beta = world.tablet(world.beta)
    sid = upload(world, world.alpha).json()["id"]
    assert world.config(h_beta)["slides"] == []
    assert world.c.get(f"/api/device/media/{sid}.mp4", headers=h_beta).status_code == 404


def test_the_master_can_block_a_video_like_any_other_slide(world):
    _, h = world.tablet(world.alpha)
    sid = upload(world, world.alpha).json()["id"]
    world.c.patch(f"/api/master/slides/{sid}", json={"status": "blocked"}, headers=world.m)
    assert world.config(h)["slides"] == []
    assert world.c.get(f"/api/operator/slides/{sid}/image.png", headers=world.alpha).status_code == 404


def test_a_tablet_that_is_not_paired_cannot_fetch_a_video(world):
    sid = upload(world, world.alpha).json()["id"]
    reg = world.c.post("/api/device/register").json()
    h = {"Authorization": f"Bearer {reg['token']}"}
    assert world.c.get(f"/api/device/media/{sid}.mp4", headers=h).status_code == 404


def test_the_release_can_be_downloaded_from_the_website_without_signing_in(world):
    assert world.c.get("/download/app.apk").status_code == 404
    assert "No release" in world.c.get("/download").text
    apk = b"PK\x03\x04" + b"apk" * 20
    r = world.c.put("/api/master/app-release?version_code=7", content=apk, headers=world.m)
    assert r.status_code == 200
    got = world.c.get("/download/app.apk")
    assert got.status_code == 200 and got.content == apk and "table-display-7.apk" in got.headers["content-disposition"]
    assert r.json()["sha256"] in world.c.get("/download").text
