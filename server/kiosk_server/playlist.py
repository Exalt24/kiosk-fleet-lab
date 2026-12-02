"""What one tablet should play. Pure functions over rows, so the rules are testable
without HTTP: master control always wins over operator settings."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3

from .schedule import active

ONLINE_WINDOW_S = 90


def slide_view(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"], "kind": row["kind"], "title": row["title"], "body": row["body"],
        "bg": row["bg"], "fg": row["fg"], "duration_s": row["duration_s"], "qr_url": row["qr_url"],
        "has_image": row["image"] is not None and row["kind"] != "video",
        "has_video": row["image"] is not None and row["kind"] == "video", "reserved": bool(row["reserved"]),
        "owner": "master" if row["business_id"] is None else "operator",
        "start_at": row["start_at"], "end_at": row["end_at"], "days": row["days"],
        "minute_from": row["minute_from"], "minute_to": row["minute_to"],
    }


def eligible_rows(conn: sqlite3.Connection, device: sqlite3.Row) -> tuple[list, list]:
    """Return (operator rows, master rows) that apply to this device, before the clock."""
    biz = device["business_id"]
    ops = conn.execute(
        "SELECT * FROM slides WHERE business_id=? AND status='approved' ORDER BY position, id", (biz,)
    ).fetchall()
    masters = conn.execute(
        "SELECT * FROM slides WHERE business_id IS NULL AND status='approved'"
        " AND (target_business_id IS NULL OR target_business_id=?)"
        " AND (target_device_id IS NULL OR target_device_id=?) ORDER BY position, id",
        (biz, device["id"]),
    ).fetchall()
    return ops, masters


def interleave(ops: list, masters: list) -> list:
    """Operator slides in order; each reserved master slot is placed after every N of
    them, and every master slide shows up at least once per cycle."""
    reserved = [m for m in masters if m["reserved"]]
    pushed = [m for m in masters if not m["reserved"]]
    out, placed = [], set()
    for i, op in enumerate(ops, 1):
        out.append(op)
        for r in reserved:
            if i % max(1, r["every_n"]) == 0:
                out.append(r)
                placed.add(r["id"])
    out.extend(r for r in reserved if r["id"] not in placed)
    out.extend(pushed)
    return out


def device_state(conn: sqlite3.Connection, device: sqlite3.Row) -> str:
    if device["status"] == "pending":
        return "pending"
    if device["status"] == "deactivated":
        return "deactivated"
    biz = conn.execute("SELECT suspended FROM businesses WHERE id=?", (device["business_id"],)).fetchone()
    if biz is None or biz["suspended"]:
        return "suspended"
    return "active"


def playable_games(conn: sqlite3.Connection, device: sqlite3.Row) -> list[dict]:
    """Games the tablet offers: the business has games switched on and the master left the game enabled.
    A game with a price is offered with it; the tablet asks the customer to pay from a phone before it opens."""
    biz = conn.execute("SELECT features FROM businesses WHERE id=?", (device["business_id"],)).fetchone()
    if biz is None or not json.loads(biz["features"]).get("games", False):
        return []
    return [{"id": r["id"], "title": r["title"], "price_cents": r["price_cents"]} for r in
            conn.execute("SELECT id, title, price_cents FROM games WHERE enabled=1 ORDER BY id")]


def build_config(conn: sqlite3.Connection, device: sqlite3.Row) -> dict:
    state = device_state(conn, device)
    slides: list = []
    games: list = []
    if state == "active":
        ops, masters = eligible_rows(conn, device)
        slides = [slide_view(r) for r in interleave(ops, masters)]
        games = playable_games(conn, device)
    release = conn.execute("SELECT version_code, sha256 FROM app_release").fetchone()
    cfg = {"state": state, "slides": slides, "games": games, "game_idle_s": int(os.environ.get("KIOSK_GAME_IDLE_S", "30")),
           "heartbeat_s": int(os.environ.get("KIOSK_HEARTBEAT_S", "30")),
           "app": {"version_code": release["version_code"], "sha256": release["sha256"]} if release else None}
    cfg["version"] = hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:16]
    return cfg


def playing_now(cfg: dict, now: int, tz_offset_min: int) -> list[dict]:
    return [s for s in cfg["slides"]
            if active(s["start_at"], s["end_at"], s["days"], s["minute_from"], s["minute_to"], now, tz_offset_min)]


def is_online(device: sqlite3.Row, now: int) -> bool:
    return device["status"] == "active" and now - device["last_seen"] <= ONLINE_WINDOW_S
