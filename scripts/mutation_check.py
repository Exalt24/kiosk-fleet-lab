"""Break the server on purpose, one rule at a time, and require the tests to go red.

Each mutant is applied to a temporary copy of server/, the test suite runs with -x, and a mutant that
survives (all tests still green) fails this script. Run:  python scripts/mutation_check.py
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SERVER = Path(__file__).resolve().parents[1] / "server"

MUTANTS = [
    ("playlist.py", "WHERE business_id=? AND status='approved' ORDER BY position, id", "WHERE business_id=? ORDER BY position, id",
     "a blocked operator slide still plays"),
    ("playlist.py", "(target_business_id IS NULL OR target_business_id=?)", "(1=1 OR target_business_id=?)",
     "a slide aimed at one business reaches every business"),
    ("playlist.py", '(target_device_id IS NULL OR target_device_id=?)', "(1=1 OR target_device_id=?)",
     "a slide aimed at one tablet reaches every tablet"),
    ("playlist.py", 'if i % max(1, r["every_n"]) == 0:', 'if i % max(1, r["every_n"]) == 1:',
     "a reserved slot appears at the wrong frequency"),
    ("playlist.py", "    out.extend(r for r in reserved if r[\"id\"] not in placed)\n", "",
     "a reserved slot is dropped when there are fewer operator slides than its interval"),
    ("playlist.py", 'if device["status"] == "deactivated":', 'if device["status"] == "deactivated_":',
     "a deactivated tablet keeps playing"),
    ("playlist.py", "if biz is None or biz[\"suspended\"]:", "if biz is None:",
     "a suspended business keeps playing"),
    ("playlist.py", "now - device[\"last_seen\"] <= ONLINE_WINDOW_S", "True",
     "a silent tablet is reported online"),
    ("schedule.py", "if end_at and now >= end_at:", "if end_at and now > end_at:",
     "a slide plays one second past its end"),
    ("schedule.py", "mask & (1 << ((day - 1) % 7))", "mask & (1 << (day % 7))",
     "a window past midnight is judged on the wrong day"),
    ("schedule.py", "local = now + tz_offset_min * 60", "local = now",
     "the tablet's time zone is ignored"),
    ("app.py", 'if not row or row["business_id"] != op["business_id"]:', "if not row:",
     "an operator can change another business's slide"),
    ("app.py", '"INSERT OR IGNORE INTO events(eid,', '"INSERT INTO events(eid,',
     "an offline retry double counts or crashes"),
    ("app.py", 'if dev["status"] != "active" or slide_id not in device_slide_ids(dev):\n            raise HTTPException(404, "no such slide")\n        row = conn.execute("SELECT image',
     'if False:\n            raise HTTPException(404, "no such slide")\n        row = conn.execute("SELECT image',
     "a tablet can fetch another business's media"),
    ("app.py", 'if raw[4:8] != b"ftyp":', "if False:", "a file that is not an MP4 is stored as a video"),
    ("app.py", "if len(raw) > MAX_VIDEO:", "if False:", "an oversized video is stored"),
    ("app.py", 'def device_video(slide_id: int, dev=Depends(device)):\n        if dev["status"] != "active" or slide_id not in device_slide_ids(dev):',
     'def device_video(slide_id: int, dev=Depends(device)):\n        if False:',
     "a tablet can fetch another business's video"),
    ("playlist.py", '"has_image": row["image"] is not None and row["kind"] != "video"', '"has_image": row["image"] is not None',
     "a video is offered to the tablet as a picture"),
    ("app.py", 'if row["created"] + PURCHASE_TTL_S < dbm.now():', "if False:", "an expired payment link can still be paid"),
    ("app.py", 'if not row or row["device_id"] != dev["id"]:', "if not row:", "a tablet can read another tablet's purchase"),
    ("app.py", 'if game["price_cents"] <= 0:', "if False:", "a free game can be bought"),
    ("app.py", 'if status == "paid" and row["expires_at"] <= now:', "if False:", "a pass that ran out still reads as paid"),
    ("app.py", "\"status='paid' AND paid_at>=?\"", "\"status!='x' AND paid_at>=?\"", "an unpaid purchase is counted as revenue"),
    ("app.py", 'if row["status"] == "pending":', "if True:", "paying twice restarts the pass"),
    ("app.py", 'if row["disabled"] or row["suspended"]:', 'if row["disabled"]:',
     "a suspended operator can still sign in"),
    ("app.py", "if not hmac.compare_digest(bearer(authorization), master_token):", "if False:",
     "anyone is the master"),
    ("app.py", "(f\"scan:{dbm.new_token()}\", dev[\"id\"], dev[\"business_id\"], slide_id, dbm.now())",
     "(f\"scan:{dbm.new_token()}\", dev[\"id\"], None, slide_id, dbm.now())",
     "a QR scan is not counted for its business"),
    ("ai.py", "contrast(bg, fg) < 4.5", "contrast(bg, fg) < 0",
     "unreadable model colours reach the tablet"),
    ("app.py", 'if not dev or dev["created"] < dbm.now() - PAIR_TTL_S:', 'if not dev:', "an expired pairing code works"),
    ("playlist.py", 'if biz is None or not json.loads(biz["features"]).get("games", False):', "if biz is None:",
     "games reach a business that has them switched off"),
    ("playlist.py", "FROM games WHERE enabled=1 ORDER BY id", "FROM games ORDER BY id",
     "a game the master disabled is still offered"),
    ("playlist.py", '"price_cents": r["price_cents"]}', '"price_cents": 0}',
     "a priced game is offered to the tablet as free"),
    ("app.py", 'if not conn.execute("SELECT 1 FROM games WHERE id=?", (e.game,)).fetchone():\n                    continue',
     'if False:\n                    continue', "a made up game name is stored"),
]


def main() -> int:
    survivors = []
    # optional slice, `python scripts/mutation_check.py 0 12`, so a long run can be split into shorter ones
    lo, hi = (int(sys.argv[1]), int(sys.argv[2])) if len(sys.argv) == 3 else (0, len(MUTANTS))
    chosen = MUTANTS[lo:hi]
    for fname, old, new, why in chosen:
        with tempfile.TemporaryDirectory() as td:
            work = Path(td) / "server"
            shutil.copytree(SERVER, work, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.db"))
            (work.parent / "fixtures").mkdir()
            shutil.copy(SERVER.parent / "fixtures" / "schedule_cases.tsv", work.parent / "fixtures" / "schedule_cases.tsv")
            target = work / "kiosk_server" / fname
            text = target.read_text(encoding="utf-8")
            if old not in text:
                print(f"BROKEN MUTANT (pattern not found in {fname}): {why}")
                survivors.append(why)
                continue
            target.write_text(text.replace(old, new, 1), encoding="utf-8")
            try:
                r = subprocess.run([sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", str(work / "tests")],
                                   capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, cwd=work)
                caught = r.returncode != 0
                how = "caught   "
            except subprocess.TimeoutExpired:
                caught = True                # a mutant that hangs the suite is stopped by the timeout, not by an assertion
                how = "caught (the suite hangs, stopped by the 120 s timeout) "
            print((how if caught else "SURVIVED ") + why, flush=True)
            if not caught:
                survivors.append(why)
    print(f"{len(chosen) - len(survivors)} of {len(chosen)} mutants caught")
    return 1 if survivors else 0


if __name__ == "__main__":
    sys.exit(main())
