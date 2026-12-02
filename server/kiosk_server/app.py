"""Fleet control server: three roles (master, operator, device), one SQLite file."""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import html
import json
import os
import secrets
import sqlite3
from pathlib import Path
from typing import Callable, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from . import ai as ai_mod
from . import db as dbm
from . import playlist as pl
from . import render

MAX_IMAGE = 2_000_000
MAX_VIDEO = 20_000_000
MAX_APK = 40_000_000
PAIR_TTL_S = 24 * 3600
PURCHASE_TTL_S = 15 * 60
MAX_PENDING = 500


class SlideIn(BaseModel):
    kind: str = Field("text", pattern="^(text|image|video)$")
    title: str = Field("", max_length=80)
    body: str = Field("", max_length=300)
    bg: str = Field("#1b2a41", pattern="^#[0-9a-fA-F]{6}$")
    fg: str = Field("#ffffff", pattern="^#[0-9a-fA-F]{6}$")
    image_b64: Optional[str] = None
    qr_url: str = Field("", max_length=300, pattern="^(https?://.*)?$")
    duration_s: int = Field(8, ge=3, le=120)
    start_at: int = Field(0, ge=0)
    end_at: int = Field(0, ge=0)
    days: int = Field(0, ge=0, le=127)
    minute_from: int = Field(0, ge=0, le=1439)
    minute_to: int = Field(0, ge=0, le=1439)


class MasterSlideIn(SlideIn):
    reserved: bool = False
    every_n: int = Field(1, ge=1, le=20)
    target_business_id: Optional[int] = None
    target_device_id: Optional[int] = None


class SlidePatch(BaseModel):
    title: Optional[str] = Field(None, max_length=80)
    body: Optional[str] = Field(None, max_length=300)
    duration_s: Optional[int] = Field(None, ge=3, le=120)
    status: Optional[str] = Field(None, pattern="^(approved|blocked)$")
    reserved: Optional[bool] = None
    every_n: Optional[int] = Field(None, ge=1, le=20)


class EventIn(BaseModel):
    eid: str = Field(max_length=64)
    slide_id: int
    kind: str = Field(pattern="^(impression|touch|game)$")
    at: int
    duration_ms: int = Field(0, ge=0, le=3_600_000)
    game: str = Field("", max_length=32)


def _decode_image(b64: str) -> bytes:
    try:
        raw = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(422, "image_b64 is not valid base64")
    if len(raw) > MAX_IMAGE:
        raise HTTPException(413, "image over 2 MB")
    if not (raw.startswith(b"\x89PNG") or raw.startswith(b"\xff\xd8")):
        raise HTTPException(422, "only PNG or JPEG images")
    return raw


def _check_video(raw: bytes) -> bytes:
    if len(raw) > MAX_VIDEO:
        raise HTTPException(413, "video over 20 MB")
    if raw[4:8] != b"ftyp":
        raise HTTPException(422, "only MP4 video")
    return raw


def create_app(db_path: str = "kiosk.db", master_token: Optional[str] = None,
               ai_provider: Callable[[str], dict] = ai_mod.groq_provider,
               public_url: Optional[str] = None) -> FastAPI:
    master_token = master_token or os.environ.get("KIOSK_MASTER_TOKEN", "")
    if len(master_token) < 16:
        raise RuntimeError("KIOSK_MASTER_TOKEN must be set and at least 16 characters")
    conn = dbm.connect(db_path)
    app = FastAPI(title="kiosk-fleet-lab control server")
    app.state.conn = conn

    def base(request: Request) -> str:
        return (public_url or os.environ.get("KIOSK_PUBLIC_URL") or str(request.base_url)).rstrip("/")

    def bearer(authorization: Optional[str]) -> str:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(401, "missing bearer token")
        return authorization[7:].strip()

    def master(authorization: Optional[str] = Header(None)) -> None:
        if not hmac.compare_digest(bearer(authorization), master_token):
            raise HTTPException(401, "bad token")

    def operator(authorization: Optional[str] = Header(None)):
        row = conn.execute(
            "SELECT o.*, b.suspended, b.features FROM operators o JOIN businesses b ON b.id=o.business_id"
            " WHERE o.token_hash=?", (dbm.sha(bearer(authorization)),)).fetchone()
        if row is None:
            raise HTTPException(401, "bad token")
        if row["disabled"] or row["suspended"]:
            raise HTTPException(403, "this account is suspended")
        return row

    def device(authorization: Optional[str] = Header(None), x_tz_offset_min: Optional[int] = Header(None)):
        row = conn.execute("SELECT * FROM devices WHERE token_hash=?", (dbm.sha(bearer(authorization)),)).fetchone()
        if row is None:
            raise HTTPException(401, "bad token")
        conn.execute("UPDATE devices SET last_seen=?, tz_offset_min=COALESCE(?, tz_offset_min) WHERE id=?",
                     (dbm.now(), x_tz_offset_min, row["id"]))
        return conn.execute("SELECT * FROM devices WHERE id=?", (row["id"],)).fetchone()

    # ---------------------------------------------------------------- device side
    @app.post("/api/device/register")
    def register(request: Request):
        conn.execute("DELETE FROM devices WHERE status='pending' AND created<?", (dbm.now() - PAIR_TTL_S,))
        if conn.execute("SELECT COUNT(*) FROM devices WHERE status='pending'").fetchone()[0] >= MAX_PENDING:
            raise HTTPException(429, "too many tablets waiting to be paired")
        token = dbm.new_token()
        code = dbm.new_pair_code(conn)
        cur = conn.execute("INSERT INTO devices(token_hash, pair_code, created) VALUES(?,?,?)",
                           (dbm.sha(token), code, dbm.now()))
        return {"device_id": cur.lastrowid, "token": token, "pair_code": code,
                "pair_url": f"{base(request)}/activate?code={code}"}

    @app.get("/api/device/pair.png")
    def pair_png(request: Request, dev=Depends(device)):
        if dev["status"] != "pending" or not dev["pair_code"]:
            raise HTTPException(409, "already paired")
        return Response(render.qr_png(f"{base(request)}/activate?code={dev['pair_code']}"), media_type="image/png")

    @app.get("/api/device/config")
    def config(dev=Depends(device), if_none_match: Optional[str] = Header(None)):
        cfg = pl.build_config(conn, dev)
        if cfg["state"] == "pending":
            cfg["pair_code"] = dev["pair_code"]
        etag = f'"{cfg["version"]}"'
        if if_none_match == etag:
            return Response(status_code=304, headers={"ETag": etag})
        return Response(json.dumps(cfg), media_type="application/json", headers={"ETag": etag})

    @app.post("/api/device/heartbeat")
    def heartbeat(body: dict, dev=Depends(device)):
        conn.execute("UPDATE devices SET app_version=?, current_slide=? WHERE id=?",
                     (int(body.get("app_version", 0)), int(body.get("current_slide", 0)), dev["id"]))
        return {"ok": True}

    @app.post("/api/device/events")
    def events(items: list[EventIn], dev=Depends(device)):
        if dev["status"] != "active":
            raise HTTPException(403, "device is not active")
        new = 0
        for e in items[:500]:
            if e.kind == "game":
                if not conn.execute("SELECT 1 FROM games WHERE id=?", (e.game,)).fetchone():
                    continue
            elif not conn.execute("SELECT 1 FROM slides WHERE id=?", (e.slide_id,)).fetchone():
                continue
            cur = conn.execute(
                "INSERT OR IGNORE INTO events(eid, device_id, business_id, slide_id, kind, at, duration_ms, game)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (f"{dev['id']}:{e.eid}", dev["id"], dev["business_id"], e.slide_id, e.kind, e.at, e.duration_ms,
                 e.game if e.kind == "game" else ""))
            new += cur.rowcount
        return {"accepted": new, "received": min(len(items), 500)}

    def device_slide_ids(dev) -> set[int]:
        ops, masters = pl.eligible_rows(conn, dev)
        return {r["id"] for r in ops} | {r["id"] for r in masters}

    @app.get("/api/device/media/{slide_id}.png")
    def device_media(slide_id: int, dev=Depends(device)):
        if dev["status"] != "active" or slide_id not in device_slide_ids(dev):
            raise HTTPException(404, "no such slide")
        row = conn.execute("SELECT image, kind FROM slides WHERE id=?", (slide_id,)).fetchone()
        if not row or row["image"] is None or row["kind"] == "video":
            raise HTTPException(404, "slide has no image")
        return Response(row["image"], media_type="image/png")

    @app.get("/api/device/media/{slide_id}.mp4")
    def device_video(slide_id: int, dev=Depends(device)):
        if dev["status"] != "active" or slide_id not in device_slide_ids(dev):
            raise HTTPException(404, "no such slide")
        row = conn.execute("SELECT image, kind FROM slides WHERE id=?", (slide_id,)).fetchone()
        if not row or row["kind"] != "video" or row["image"] is None:
            raise HTTPException(404, "slide has no video")
        return Response(row["image"], media_type="video/mp4")

    @app.get("/api/device/slide_qr/{slide_id}.png")
    def device_slide_qr(slide_id: int, request: Request, dev=Depends(device)):
        if dev["status"] != "active" or slide_id not in device_slide_ids(dev):
            raise HTTPException(404, "no such slide")
        return Response(render.qr_png(f"{base(request)}/q/{slide_id}/{dev['id']}"), media_type="image/png")

    @app.get("/q/{slide_id}/{device_id}")
    def qr_scan(slide_id: int, device_id: int):
        slide = conn.execute("SELECT qr_url FROM slides WHERE id=?", (slide_id,)).fetchone()
        dev = conn.execute("SELECT id, business_id FROM devices WHERE id=?", (device_id,)).fetchone()
        if not slide or not dev or not slide["qr_url"]:
            raise HTTPException(404, "unknown code")
        conn.execute("INSERT INTO events(eid, device_id, business_id, slide_id, kind, at) VALUES(?,?,?,?,'qr_scan',?)",
                     (f"scan:{dbm.new_token()}", dev["id"], dev["business_id"], slide_id, dbm.now()))
        return RedirectResponse(slide["qr_url"], status_code=302)

    @app.get("/api/device/app.apk")
    def device_apk(dev=Depends(device)):
        row = conn.execute("SELECT apk FROM app_release").fetchone()
        if not row:
            raise HTTPException(404, "no release")
        return Response(row["apk"], media_type="application/vnd.android.package-archive")

    @app.get("/download/app.apk")
    def public_apk():
        """The same release the tablets update to, for a person installing the app from the company website."""
        row = conn.execute("SELECT apk, version_code FROM app_release").fetchone()
        if not row:
            raise HTTPException(404, "no release published yet")
        return Response(row["apk"], media_type="application/vnd.android.package-archive",
                        headers={"Content-Disposition": f'attachment; filename="table-display-{row["version_code"]}.apk"'})

    @app.get("/download")
    def download_page():
        row = conn.execute("SELECT version_code, sha256 FROM app_release").fetchone()
        body = ("<p>No release has been published yet.</p>" if not row else
                f"<p><a href='/download/app.apk'>Download the tablet app (version {row['version_code']})</a></p>"
                f"<p>SHA-256 <code>{row['sha256']}</code></p>")
        return HTMLResponse("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                            "<title>Tablet app</title><body style='font:18px system-ui;margin:24px'>" + body)

    # ---------------------------------------------------------------- shared helpers
    def insert_slide(data: SlideIn, business_id: Optional[int], extra: dict, video: Optional[bytes] = None) -> int:
        image = _decode_image(data.image_b64) if data.kind == "image" and data.image_b64 else None
        if data.kind == "image" and image is None:
            raise HTTPException(422, "an image slide needs image_b64")
        if data.kind == "video":
            if video is None:
                raise HTTPException(422, "a video slide is uploaded as an MP4 body")
            image = _check_video(video)  # the same BLOB column holds the picture or the clip; kind says which
        pos = conn.execute("SELECT COALESCE(MAX(position),0)+1 FROM slides WHERE business_id IS ?",
                           (business_id,)).fetchone()[0]
        cur = conn.execute(
            "INSERT INTO slides(business_id, target_business_id, target_device_id, reserved, every_n, kind, title, body,"
            " bg, fg, image, qr_url, duration_s, start_at, end_at, days, minute_from, minute_to, position, created)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (business_id, extra.get("target_business_id"), extra.get("target_device_id"),
             int(extra.get("reserved", False)), extra.get("every_n", 1), data.kind, data.title, data.body,
             data.bg, data.fg, image, data.qr_url, data.duration_s, data.start_at, data.end_at, data.days,
             data.minute_from, data.minute_to, pos, dbm.now()))
        return cur.lastrowid

    def device_row(d: sqlite3.Row, now: int) -> dict:
        cfg = pl.build_config(conn, d)
        now_playing = pl.playing_now(cfg, now, d["tz_offset_min"])
        biz = conn.execute("SELECT name FROM businesses WHERE id=?", (d["business_id"],)).fetchone()
        return {"id": d["id"], "business": biz["name"] if biz else None, "business_id": d["business_id"],
                "label": d["label"], "table_name": d["table_name"], "state": cfg["state"],
                "online": pl.is_online(d, now), "last_seen": d["last_seen"], "app_version": d["app_version"],
                "current_slide": d["current_slide"],
                "playing_now": [{"id": s["id"], "title": s["title"], "owner": s["owner"], "reserved": s["reserved"]}
                                for s in now_playing]}

    def stats(business_id: Optional[int], since: int) -> dict:
        where, args = "e.at>=?", [since]
        if business_id is not None:
            where += " AND e.business_id=?"
            args.append(business_id)
        per_slide = [dict(r) for r in conn.execute(
            "SELECT s.id, s.title, s.business_id IS NULL AS master_owned,"
            " SUM(e.kind='impression') AS impressions, SUM(e.kind='qr_scan') AS qr_scans, SUM(e.kind='touch') AS touches,"
            " ROUND(AVG(CASE WHEN e.kind='impression' THEN e.duration_ms END)) AS avg_view_ms"
            f" FROM events e JOIN slides s ON s.id=e.slide_id WHERE {where} GROUP BY s.id ORDER BY impressions DESC",
            args)]
        per_device = [dict(r) for r in conn.execute(
            "SELECT e.device_id, SUM(e.kind='impression') AS impressions, SUM(e.kind='qr_scan') AS qr_scans"
            f" FROM events e WHERE {where} GROUP BY e.device_id", args)]
        daily = [dict(r) for r in conn.execute(
            "SELECT date(e.at,'unixepoch') AS day, SUM(e.kind='impression') AS impressions,"
            f" SUM(e.kind='qr_scan') AS qr_scans FROM events e WHERE {where} GROUP BY day ORDER BY day", args)]
        per_game = [dict(r) for r in conn.execute(
            "SELECT e.game, COUNT(*) AS plays, SUM(e.duration_ms) AS play_ms"
            f" FROM events e WHERE e.kind='game' AND {where} GROUP BY e.game ORDER BY plays DESC", args)]
        rev_where, rev_args = "status='paid' AND paid_at>=?", [since]
        if business_id is not None:
            rev_where += " AND business_id=?"
            rev_args.append(business_id)
        revenue = [dict(r) for r in conn.execute(
            "SELECT game, COUNT(*) AS passes, SUM(amount_cents) AS cents"
            f" FROM purchases WHERE {rev_where} GROUP BY game ORDER BY cents DESC", rev_args)]
        return {"per_slide": per_slide, "per_device": per_device, "daily": daily, "per_game": per_game, "revenue": revenue}

    # ---------------------------------------------------------------- operator side
    @app.get("/api/me")
    def me(authorization: Optional[str] = Header(None)):
        tok = bearer(authorization)
        if hmac.compare_digest(tok, master_token):
            return {"role": "master"}
        row = conn.execute("SELECT o.name, b.name AS business FROM operators o JOIN businesses b ON b.id=o.business_id"
                           " WHERE o.token_hash=? AND o.disabled=0 AND b.suspended=0", (dbm.sha(tok),)).fetchone()
        if row:
            return {"role": "operator", "name": row["name"], "business": row["business"]}
        raise HTTPException(401, "bad token")

    @app.post("/api/operator/devices/activate")
    def activate(body: dict, op=Depends(operator)):
        code = str(body.get("code", "")).strip().upper()
        dev = conn.execute("SELECT * FROM devices WHERE pair_code=?", (code,)).fetchone()
        if not dev or dev["created"] < dbm.now() - PAIR_TTL_S:
            raise HTTPException(404, "that code is not valid or has expired")
        if dev["status"] != "pending":
            raise HTTPException(409, "that tablet is already paired")
        conn.execute(
            "UPDATE devices SET status='active', business_id=?, label=?, table_name=?, pair_code=NULL WHERE id=?",
            (op["business_id"], str(body.get("label", ""))[:60], str(body.get("table_name", ""))[:60], dev["id"]))
        return {"device_id": dev["id"], "state": "active"}

    @app.get("/api/operator/devices")
    def op_devices(op=Depends(operator)):
        now = dbm.now()
        rows = conn.execute("SELECT * FROM devices WHERE business_id=?", (op["business_id"],)).fetchall()
        return [device_row(d, now) for d in rows]

    @app.patch("/api/operator/devices/{device_id}")
    def op_device_patch(device_id: int, body: dict, op=Depends(operator)):
        d = conn.execute("SELECT id FROM devices WHERE id=? AND business_id=?",
                         (device_id, op["business_id"])).fetchone()
        if not d:
            raise HTTPException(404, "no such tablet")
        conn.execute("UPDATE devices SET label=COALESCE(?,label), table_name=COALESCE(?,table_name) WHERE id=?",
                     (body.get("label"), body.get("table_name"), device_id))
        return {"ok": True}

    @app.get("/api/operator/devices/{device_id}/preview")
    def op_preview(device_id: int, op=Depends(operator)):
        d = conn.execute("SELECT * FROM devices WHERE id=? AND business_id=?",
                         (device_id, op["business_id"])).fetchone()
        if not d:
            raise HTTPException(404, "no such tablet")
        return device_row(d, dbm.now())

    @app.get("/api/operator/slides")
    def op_slides(op=Depends(operator)):
        rows = conn.execute("SELECT * FROM slides WHERE business_id=? ORDER BY position, id",
                            (op["business_id"],)).fetchall()
        return [pl.slide_view(r) | {"status": r["status"]} for r in rows]

    @app.post("/api/operator/slides", status_code=201)
    def op_slide_create(data: SlideIn, op=Depends(operator)):
        return {"id": insert_slide(data, op["business_id"], {})}

    def own_slide(slide_id: int, op) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM slides WHERE id=?", (slide_id,)).fetchone()
        if not row or row["business_id"] != op["business_id"]:
            # a master slide, another business's slide and a missing one all look the same on purpose
            raise HTTPException(404, "no such slide")
        return row

    @app.patch("/api/operator/slides/{slide_id}")
    def op_slide_patch(slide_id: int, body: SlidePatch, op=Depends(operator)):
        own_slide(slide_id, op)
        conn.execute("UPDATE slides SET title=COALESCE(?,title), body=COALESCE(?,body),"
                     " duration_s=COALESCE(?,duration_s) WHERE id=?",
                     (body.title, body.body, body.duration_s, slide_id))
        return {"ok": True}

    @app.delete("/api/operator/slides/{slide_id}")
    def op_slide_delete(slide_id: int, op=Depends(operator)):
        own_slide(slide_id, op)
        conn.execute("DELETE FROM events WHERE slide_id=?", (slide_id,))
        conn.execute("DELETE FROM slides WHERE id=?", (slide_id,))
        return {"ok": True}

    @app.get("/api/operator/slides/{slide_id}/image.png")
    def op_slide_image(slide_id: int, op=Depends(operator)):
        row = own_slide(slide_id, op)
        if row["image"] is None or row["kind"] == "video":
            raise HTTPException(404, "slide has no image")
        return Response(row["image"], media_type="image/png")

    @app.post("/api/operator/slides/video", status_code=201)
    async def op_video(request: Request, title: str = "", duration_s: int = 15, op=Depends(operator)):
        raw = await request.body()
        data = SlideIn(kind="video", title=title[:80], duration_s=min(120, max(3, duration_s)))
        return {"id": insert_slide(data, op["business_id"], {}, video=raw)}

    @app.post("/api/operator/slides/generate", status_code=201)
    def op_generate(body: dict, op=Depends(operator)):
        if not json.loads(op["features"]).get("ai", False):
            raise HTTPException(403, "AI tools are switched off for this business")
        prompt = str(body.get("prompt", "")).strip()
        if len(prompt) < 5:
            raise HTTPException(422, "describe the promotion in a sentence")
        try:
            spec = ai_mod.generate(prompt, ai_provider)
        except ai_mod.AIError as exc:
            raise HTTPException(502, str(exc))
        png = render.promo_png(spec["title"], spec["body"], spec["bg"], spec["fg"])
        data = SlideIn(kind="image", title=spec["title"], body=spec["body"], bg=spec["bg"], fg=spec["fg"],
                       image_b64=base64.b64encode(png).decode())
        return {"id": insert_slide(data, op["business_id"], {}), **spec}

    @app.get("/api/operator/stats")
    def op_stats(days: int = 7, op=Depends(operator)):
        return stats(op["business_id"], dbm.now() - max(1, min(days, 366)) * 86400)

    # ---------------------------------------------------------------- master side
    @app.post("/api/master/businesses", status_code=201)
    def create_business(body: dict, _=Depends(master)):
        name = str(body.get("name", "")).strip()
        if not name:
            raise HTTPException(422, "name is required")
        cur = conn.execute("INSERT INTO businesses(name, created) VALUES(?,?)", (name, dbm.now()))
        return {"id": cur.lastrowid}

    @app.get("/api/master/businesses")
    def list_businesses(_=Depends(master)):
        return [dict(r) | {"features": json.loads(r["features"])} for r in conn.execute("SELECT * FROM businesses")]

    @app.patch("/api/master/businesses/{business_id}")
    def patch_business(business_id: int, body: dict, _=Depends(master)):
        row = conn.execute("SELECT * FROM businesses WHERE id=?", (business_id,)).fetchone()
        if not row:
            raise HTTPException(404, "no such business")
        features = json.loads(row["features"])
        features.update({k: bool(v) for k, v in (body.get("features") or {}).items()})
        suspended = None if body.get("suspended") is None else int(bool(body["suspended"]))
        conn.execute("UPDATE businesses SET suspended=COALESCE(?,suspended), features=? WHERE id=?",
                     (suspended, json.dumps(features), business_id))
        return {"ok": True}

    @app.post("/api/master/operators", status_code=201)
    def create_operator(body: dict, _=Depends(master)):
        if not conn.execute("SELECT 1 FROM businesses WHERE id=?", (body.get("business_id"),)).fetchone():
            raise HTTPException(404, "no such business")
        token = dbm.new_token()
        conn.execute("INSERT INTO operators(business_id, name, token_hash) VALUES(?,?,?)",
                     (body["business_id"], str(body.get("name", "operator"))[:60], dbm.sha(token)))
        return {"token": token}  # shown once, only the hash is stored

    @app.get("/api/master/devices")
    def master_devices(_=Depends(master)):
        now = dbm.now()
        return [device_row(d, now) for d in conn.execute("SELECT * FROM devices WHERE status!='pending'")]

    @app.post("/api/master/devices/{device_id}/deactivate")
    def deactivate(device_id: int, body: dict, _=Depends(master)):
        cur = conn.execute("UPDATE devices SET status=? WHERE id=? AND status!='pending'",
                           ("deactivated" if body.get("deactivated", True) else "active", device_id))
        if not cur.rowcount:
            raise HTTPException(404, "no such tablet")
        return {"ok": True}

    @app.get("/api/master/slides")
    def master_slides(_=Depends(master)):
        return [pl.slide_view(r) | {"status": r["status"], "business_id": r["business_id"],
                                    "target_business_id": r["target_business_id"],
                                    "target_device_id": r["target_device_id"], "every_n": r["every_n"]}
                for r in conn.execute("SELECT * FROM slides ORDER BY id")]

    @app.post("/api/master/slides", status_code=201)
    def master_slide_create(data: MasterSlideIn, _=Depends(master)):
        for table, key in (("businesses", data.target_business_id), ("devices", data.target_device_id)):
            if key is not None and not conn.execute(f"SELECT 1 FROM {table} WHERE id=?", (key,)).fetchone():
                raise HTTPException(404, f"no such {table[:-1]}")
        return {"id": insert_slide(data, None, data.model_dump())}

    @app.patch("/api/master/slides/{slide_id}")
    def master_slide_patch(slide_id: int, body: SlidePatch, _=Depends(master)):
        if not conn.execute("SELECT 1 FROM slides WHERE id=?", (slide_id,)).fetchone():
            raise HTTPException(404, "no such slide")
        reserved = None if body.reserved is None else int(body.reserved)
        conn.execute(
            "UPDATE slides SET title=COALESCE(?,title), body=COALESCE(?,body), duration_s=COALESCE(?,duration_s),"
            " status=COALESCE(?,status), reserved=COALESCE(?,reserved), every_n=COALESCE(?,every_n) WHERE id=?",
            (body.title, body.body, body.duration_s, body.status, reserved, body.every_n, slide_id))
        return {"ok": True}

    @app.delete("/api/master/slides/{slide_id}")
    def master_slide_delete(slide_id: int, _=Depends(master)):
        cur = conn.execute("DELETE FROM slides WHERE id=?", (slide_id,))
        if not cur.rowcount:
            raise HTTPException(404, "no such slide")
        return {"ok": True}

    @app.get("/api/master/slides/{slide_id}/image.png")
    def master_slide_image(slide_id: int, _=Depends(master)):
        row = conn.execute("SELECT image FROM slides WHERE id=?", (slide_id,)).fetchone()
        if not row or row["image"] is None or row["kind"] == "video":
            raise HTTPException(404, "no image")
        return Response(row["image"], media_type="image/png")

    @app.get("/api/master/games")
    def list_games(_=Depends(master)):
        return [dict(r) for r in conn.execute("SELECT id, title, enabled, price_cents FROM games ORDER BY id")]

    @app.patch("/api/master/games/{game_id}")
    def patch_game(game_id: str, body: dict, _=Depends(master)):
        if not conn.execute("SELECT 1 FROM games WHERE id=?", (game_id,)).fetchone():
            raise HTTPException(404, "no such game")
        if "price_cents" in body and (not isinstance(body["price_cents"], int) or body["price_cents"] < 0):
            raise HTTPException(422, "price_cents must be a whole number, zero or more")
        conn.execute("UPDATE games SET enabled=COALESCE(?,enabled), price_cents=COALESCE(?,price_cents) WHERE id=?",
                     (None if "enabled" not in body else int(bool(body["enabled"])), body.get("price_cents"), game_id))
        return dict(conn.execute("SELECT id, title, enabled, price_cents FROM games WHERE id=?", (game_id,)).fetchone())

    # ---------------------------------------------------------------- paying for a game from a phone
    # The tablet shows a QR code for /pay/<id>. The customer's phone opens that page and pays. The page here is a
    # stand-in for a hosted checkout (Stripe Checkout in a real deployment): paying marks the purchase paid and opens a
    # timed pass; the tablet polls the purchase and ends the session by itself when the pass runs out.
    def own_purchase(purchase_id: str, dev) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM purchases WHERE id=?", (purchase_id,)).fetchone()
        if not row or row["device_id"] != dev["id"]:
            raise HTTPException(404, "no such purchase")
        return row

    def purchase_view(row: sqlite3.Row) -> dict:
        now = dbm.now()
        status = row["status"]
        if status == "paid" and row["expires_at"] <= now:
            status = "expired"
        if status == "pending" and row["created"] + PURCHASE_TTL_S < now:
            status = "expired"
        return {"id": row["id"], "game": row["game"], "amount_cents": row["amount_cents"], "status": status,
                "seconds_left": max(0, row["expires_at"] - now) if status == "paid" else 0}

    @app.post("/api/device/purchases", status_code=201)
    def create_purchase(body: dict, request: Request, dev=Depends(device)):
        if dev["status"] != "active":
            raise HTTPException(403, "device is not active")
        game = conn.execute("SELECT id, title, price_cents FROM games WHERE id=? AND enabled=1", (str(body.get("game", "")),)).fetchone()
        offered = {g["id"] for g in pl.playable_games(conn, dev)}
        if not game or game["id"] not in offered:
            raise HTTPException(404, "that game is not on this tablet")
        if game["price_cents"] <= 0:
            raise HTTPException(422, "that game is free")
        pid = secrets.token_urlsafe(9)
        conn.execute("INSERT INTO purchases(id, device_id, business_id, game, amount_cents, created) VALUES(?,?,?,?,?,?)",
                     (pid, dev["id"], dev["business_id"], game["id"], game["price_cents"], dbm.now()))
        return {**purchase_view(conn.execute("SELECT * FROM purchases WHERE id=?", (pid,)).fetchone()),
                "pay_url": f"{base(request)}/pay/{pid}"}

    @app.get("/api/device/purchases/{purchase_id}")
    def get_purchase(purchase_id: str, dev=Depends(device)):
        return purchase_view(own_purchase(purchase_id, dev))

    @app.get("/api/device/purchases/{purchase_id}/qr.png")
    def purchase_qr(purchase_id: str, request: Request, dev=Depends(device)):
        own_purchase(purchase_id, dev)
        return Response(render.qr_png(f"{base(request)}/pay/{purchase_id}"), media_type="image/png")

    @app.get("/pay/{purchase_id}")
    def pay_page(purchase_id: str):
        row = conn.execute("SELECT p.*, g.title FROM purchases p JOIN games g ON g.id=p.game WHERE p.id=?", (purchase_id,)).fetchone()
        if not row:
            raise HTTPException(404, "no such purchase")
        v = purchase_view(row)
        money = f"${row['amount_cents'] / 100:.2f}"
        if v["status"] == "paid":
            body = f"<p>Paid. {html.escape(row['title'])} is open on the tablet.</p>"
        elif v["status"] == "expired":
            body = "<p>This payment link has expired. Touch the tablet to start again.</p>"
        else:
            body = (f"<p>{html.escape(row['title'])}: {money}</p>"
                    f"<form method='post' action='/pay/{purchase_id}/confirm'><button>Pay {money} (test payment)</button></form>")
        return HTMLResponse("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                            "<title>Pay for a game</title><body style='font:18px system-ui;margin:24px'>" + body)

    @app.post("/pay/{purchase_id}/confirm")
    def pay_confirm(purchase_id: str):
        row = conn.execute("SELECT * FROM purchases WHERE id=?", (purchase_id,)).fetchone()
        if not row:
            raise HTTPException(404, "no such purchase")
        if row["status"] == "pending":
            if row["created"] + PURCHASE_TTL_S < dbm.now():
                raise HTTPException(410, "this payment link has expired")
            now = dbm.now()
            conn.execute("UPDATE purchases SET status='paid', paid_at=?, expires_at=? WHERE id=? AND status='pending'",
                         (now, now + int(os.environ.get("KIOSK_PASS_S", "1800")), purchase_id))
        return RedirectResponse(f"/pay/{purchase_id}", status_code=303)

    @app.get("/api/master/stats")
    def master_stats(days: int = 7, _=Depends(master)):
        since = dbm.now() - max(1, min(days, 366)) * 86400
        out = stats(None, since)
        out["per_business"] = [dict(r) for r in conn.execute(
            "SELECT b.id, b.name, SUM(e.kind='impression') AS impressions, SUM(e.kind='qr_scan') AS qr_scans"
            " FROM businesses b LEFT JOIN events e ON e.business_id=b.id AND e.at>=? GROUP BY b.id", (since,))]
        now = dbm.now()
        out["devices"] = {"online": sum(1 for d in conn.execute("SELECT * FROM devices") if pl.is_online(d, now)),
                          "total": conn.execute("SELECT COUNT(*) FROM devices WHERE status!='pending'").fetchone()[0]}
        return out

    @app.put("/api/master/app-release")
    async def put_release(request: Request, version_code: int, _=Depends(master)):
        apk = await request.body()
        if not apk.startswith(b"PK") or len(apk) > MAX_APK:
            raise HTTPException(422, "not an APK, or over 40 MB")
        digest = hashlib.sha256(apk).hexdigest()
        conn.execute("INSERT INTO app_release(id, version_code, sha256, apk) VALUES(1,?,?,?)"
                     " ON CONFLICT(id) DO UPDATE SET version_code=excluded.version_code,"
                     " sha256=excluded.sha256, apk=excluded.apk", (version_code, digest, apk))
        return {"version_code": version_code, "sha256": digest}

    # ---------------------------------------------------------------- pages
    static = Path(__file__).parent / "static"

    @app.get("/activate")
    def activate_page(code: str = ""):
        return RedirectResponse(f"/dashboard?code={code}")

    @app.get("/dashboard")
    def dashboard():
        return FileResponse(static / "dashboard.html")

    return app
