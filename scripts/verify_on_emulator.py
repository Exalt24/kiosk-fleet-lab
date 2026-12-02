"""End to end check: a real Android emulator, the real control server, every step the way a person would do it.

Needs: the Android SDK (emulator running, adb on PATH or ANDROID_SDK_ROOT), a JDK, Python with server/requirements.txt.
Run:  python scripts/verify_on_emulator.py            (writes docs/last_run.json and docs/screens/*.png)

What it proves, in order: the tablet pairs with a code read off its own screen, shows content from the server,
survives the server going away (cached content keeps playing, impressions queue and arrive once, never twice),
follows remote changes, obeys a master block, deactivation and a reserved slot, stays in kiosk mode when a customer
presses Home, Back and Recents, comes back by itself after a reboot, and updates its own app from the server.
"""
from __future__ import annotations

import base64
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = "io.github.exalt24.kioskfleet"
PORT = 8800
BASE = f"http://127.0.0.1:{PORT}"
MASTER = "lab-master-token-123456"
SDK = os.environ.get("ANDROID_SDK_ROOT", r"C:\Android\sdk")
ADB = str(Path(SDK) / "platform-tools" / "adb.exe") if os.name == "nt" else "adb"
SCREENS = ROOT / "docs" / "screens"
results: dict[str, dict] = {}
server_proc: subprocess.Popen | None = None
tmp = Path(tempfile.mkdtemp(prefix="kfl_"))
DB = tmp / "kiosk.db"


def adb(*args: str, check=True, timeout=60) -> str:
    r = subprocess.run([ADB, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if check and r.returncode:
        raise RuntimeError(f"adb {' '.join(args)}: {r.stderr.strip() or r.stdout.strip()}")
    return r.stdout + (r.stderr if not check else "")


def start_server():
    global server_proc
    if http("GET", "/dashboard", raw=True) is not None:
        raise RuntimeError(f"something already answers on port {PORT}: a stale server would be tested instead of this one")
    env = dict(os.environ, KIOSK_MASTER_TOKEN=MASTER, KIOSK_DB=str(DB), KIOSK_PUBLIC_URL="http://10.0.2.2:%d" % PORT,
               KIOSK_HEARTBEAT_S="4", KIOSK_GAME_IDLE_S="25", KIOSK_PASS_S="14")
    server_proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "kiosk_server.main:app", "--host", "0.0.0.0", "--port", str(PORT)],
                                   cwd=ROOT / "server", env=env, stdout=open(tmp / "server.log", "ab"), stderr=subprocess.STDOUT)
    wait_for(lambda: http("GET", "/dashboard", raw=True) is not None, 20, "server start")


def stop_server():
    global server_proc
    if server_proc:
        server_proc.terminate()
        server_proc.wait(15)
        server_proc = None


def http(method, path, token=None, body=None, raw=False, data=None):
    req = urllib.request.Request(BASE + path, method=method, data=data if data is not None else (json.dumps(body).encode() if body is not None else None),
                                 headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            payload = r.read()
            return payload if raw else (json.loads(payload) if payload else {})
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{method} {path} -> {e.code} {e.read()[:200]!r}")
    except OSError:
        return None


def wait_for(pred, timeout=30, what="condition", poll=0.5):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        try:
            last = pred()
            if last:
                return last
        except Exception as e:  # a poll that fails is a poll that is not ready yet
            last = e
        time.sleep(poll)
    raise AssertionError(f"timed out after {timeout}s waiting for {what} (last: {last})")


def ui_nodes() -> list[dict]:
    adb("shell", "uiautomator", "dump", "/sdcard/ui.xml", check=False)
    xml = adb("exec-out", "cat", "/sdcard/ui.xml", check=False)
    try:
        root = ET.fromstring(xml[xml.index("<?xml"):] if "<?xml" in xml else xml)
    except ET.ParseError:
        return []
    return [{"text": n.get("text", ""), "desc": n.get("content-desc", ""), "pkg": n.get("package", ""), "bounds": n.get("bounds", "")}
            for n in root.iter("node")]


def tap_label(label: str) -> bool:
    """Tap the centre of the control whose text or content description is exactly `label`."""
    for n in ui_nodes():
        if label in (n["text"], n["desc"]) and n["bounds"]:
            x1, y1, x2, y2 = (int(v) for v in re.findall(r"\d+", n["bounds"]))
            adb("shell", "input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2))
            return True
    return False


def on_screen() -> str:
    return " | ".join(f"{n['text']}{n['desc']}" for n in ui_nodes() if n["text"] or n["desc"])


def focus() -> str:
    out = adb("shell", "dumpsys", "window")
    m = re.search(r"mCurrentFocus=.*", out)
    return m.group(0) if m else ""


def lock_task_state() -> str:
    out = adb("shell", "dumpsys", "activity", "activities")
    m = re.search(r"mLockTaskModeState=(\w+)", out)
    return m.group(1) if m else "unknown"


def shot(name: str):
    time.sleep(2.5)  # let the screen settle before reading it
    SCREENS.mkdir(parents=True, exist_ok=True)
    png = subprocess.run([ADB, "exec-out", "screencap", "-p"], capture_output=True, timeout=30).stdout
    (SCREENS / f"{name}.png").write_bytes(png)


def step(name):
    def deco(fn):
        t0 = time.time()
        try:
            detail = fn()
            results[name] = {"ok": True, "detail": detail, "seconds": round(time.time() - t0, 1)}
            print(f"PASS {name}: {detail}")
        except Exception as e:
            results[name] = {"ok": False, "detail": f"{type(e).__name__}: {e}", "seconds": round(time.time() - t0, 1)}
            print(f"FAIL {name}: {e}")
            raise
        return fn
    return deco


def build(version_code: int, version_name: str, dest: Path):
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "android" / "build.ps1"),
                    "-VersionCode", str(version_code), "-VersionName", version_name], check=True, capture_output=True, timeout=300)
    dest.write_bytes((ROOT / "android" / "build" / "kiosk-fleet.apk").read_bytes())


def main() -> int:
    t_all = time.time()
    rec = os.environ.get("KIOSK_RECORD")  # a path: also record the tablet screen for the README clip
    try:
        run(record=bool(rec))
        ok = True
    except Exception:
        import traceback
        traceback.print_exc()
        ok = False
    finally:
        stop_server()
        if rec:
            adb("shell", "pkill", "-2", "screenrecord", check=False)  # SIGINT lets screenrecord finish the file
            time.sleep(3)
            adb("pull", "/sdcard/demo.mp4", rec, check=False)
            adb("pull", "/sdcard/demo2.mp4", str(Path(rec).with_name("_raw_demo2.mp4")), check=False)
    out = {"ran_at": time.strftime("%Y-%m-%d %H:%M"), "device": adb("shell", "getprop", "ro.product.model", check=False).strip(),
           "android": adb("shell", "getprop", "ro.build.version.release", check=False).strip(),
           "display": adb("shell", "wm", "size", check=False).strip(), "total_seconds": round(time.time() - t_all),
           "all_passed": ok and all(r["ok"] for r in results.values()), "steps": results}
    (ROOT / "docs" / "last_run.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps({k: v["ok"] for k, v in results.items()}))
    return 0 if out["all_passed"] else 1


def run(record: bool = False):
    adb("devices")
    v1, v2 = tmp / "v1.apk", tmp / "v2.apk"
    out = adb("shell", "dumpsys", "package", PKG, check=False)  # a device owner app cannot be downgraded, so count up from what is installed
    m = re.search(r"versionCode=(\d+)", out)
    base = int(m.group(1)) if m else 0
    build(base + 2, "0.1.1", v2)
    build(base + 1, "0.1.0", v1)
    adb("shell", "wm", "size", "1024x600")   # a 7 inch tablet
    adb("shell", "wm", "density", "160")
    # a device owner app cannot be uninstalled or cleared (that is the point), so a re-run installs v1 over a newer build and sends reset
    adb("install", "-r", "-d", str(v1))
    owner = adb("shell", "dpm", "set-device-owner", f"{PKG}/.KioskAdmin", check=False)
    start_server()
    if record:
        subprocess.Popen([ADB, "shell", "screenrecord", "--time-limit", "170", "--bit-rate", "3000000", "/sdcard/demo.mp4"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if os.environ.get("GROQ_API_KEY") is None:
        print("note: GROQ_API_KEY not set, the AI step will be skipped")
    master = lambda m, p, b=None: http(m, p, MASTER, b)

    @step("provision: device owner")
    def _():
        assert "Success" in owner or "already set" in owner.lower(), owner
        return "device owner set" if "Success" in owner else "device owner was already set on this emulator"

    biz = master("POST", "/api/master/businesses", {"name": "Harbour Grill (made up)"})["id"]
    op = master("POST", "/api/master/operators", {"business_id": biz, "name": "Maya"})["token"]
    operator = lambda m, p, b=None: http(m, p, op, b)

    adb("shell", "am", "start", "-n", f"{PKG}/.MainActivity", "--es", "server", "http://10.0.2.2:%d" % PORT, "--ez", "reset", "true")

    @step("pairing: code read off the tablet screen activates it")
    def _():
        text = wait_for(lambda: on_screen() if "Add this tablet" in on_screen() else None, 40, "pairing screen")
        code = re.search(r"type\s+([A-Z2-9]{6})", text).group(1)
        shot("01-pairing-screen")
        dev = operator("POST", "/api/operator/devices/activate", {"code": code, "label": "Front window", "table_name": "Table 4"})
        assert dev["state"] == "active"
        wait_for(lambda: "Add this tablet" not in on_screen(), 30, "tablet leaves the pairing screen")
        return f"code {code} typed into the operator dashboard API, tablet became device {dev['device_id']}"

    @step("kiosk: lock task, Home, Back and Recents do not leave the app")
    def _():
        wait_for(lambda: lock_task_state() == "LOCKED", 40, "lock task mode", poll=1)
        for key in ("KEYCODE_HOME", "KEYCODE_BACK", "KEYCODE_APP_SWITCH", "KEYCODE_HOME"):
            adb("shell", "input", "keyevent", key)
            time.sleep(1.2)
        f = focus()
        assert PKG in f, f
        assert lock_task_state() == "LOCKED"
        shot("02-after-home-back-recents")
        return "still LOCKED and focused on the app after Home, Back, Recents, Home"

    sid_text = operator("POST", "/api/operator/slides", {"kind": "text", "title": "Happy hour", "body": "Two for one until seven",
                                                         "duration_s": 3, "bg": "#7a1f1f", "qr_url": "https://example.com/harbour-menu"})["id"]

    @step("content: an operator slide appears on the tablet, with its QR code")
    def _():
        wait_for(lambda: "Happy hour" in on_screen(), 30, "the slide on screen")
        shot("03-operator-slide-with-qr")
        assert "QR code for Happy hour" in on_screen()
        return "text slide and its QR code on screen within the sync interval"

    @step("AI: one sentence becomes a finished slide on the tablet")
    def _():
        if not os.environ.get("GROQ_API_KEY"):
            return "skipped (no key in this run)"
        r = operator("POST", "/api/operator/slides/generate", {"prompt": "Create a promotion for our $5 Taco Tuesday special"})
        wait_for(lambda: r["title"] in on_screen(), 40, "the generated slide on screen")
        shot("04-ai-generated-slide")
        return f"model wrote {r['title']!r}, server drew the PNG, tablet showed it"

    mid = http("POST", "/api/master/slides", MASTER, {"kind": "text", "title": "Network notice", "body": "Free Wi-Fi: ask your server",
                                                     "reserved": True, "every_n": 1, "duration_s": 3, "bg": "#0b3d2e"})["id"]

    @step("master: a reserved slot plays and the operator cannot remove it")
    def _():
        wait_for(lambda: "Network notice" in on_screen(), 40, "the reserved slide")
        try:
            operator("DELETE", f"/api/operator/slides/{mid}")
            raise AssertionError("operator deleted a reserved master slide")
        except RuntimeError as e:
            assert "404" in str(e)
        return "reserved slide on screen; the operator's delete answered 404"

    @step("master: blocking an operator slide removes it from the tablet remotely")
    def _():
        master("PATCH", f"/api/master/slides/{sid_text}", {"status": "blocked"})
        seen = []
        def gone():
            seen.append(on_screen())
            return all("Happy hour" not in s for s in seen[-3:]) and len(seen) >= 3
        wait_for(gone, 40, "blocked slide to stop playing", poll=1.5)
        master("PATCH", f"/api/master/slides/{sid_text}", {"status": "approved"})
        wait_for(lambda: "Happy hour" in on_screen(), 40, "approved slide back")
        return "blocked slide stopped within one sync, then came back when approved"

    @step("fleet: the master dashboard sees the tablet online and what it is playing")
    def _():
        d = master("GET", "/api/master/devices")[0]
        assert d["online"] and d["state"] == "active" and d["playing_now"], d
        return f"online, playing {[s['title'] for s in d['playing_now']]}"

    @step("offline: the server goes away, content keeps playing, impressions queue, then arrive exactly once")
    def _():
        conn = sqlite3.connect(DB)
        before = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        stop_server()
        seen = set()
        deadline = time.time() + 90
        while time.time() < deadline and len(seen) < 2:  # a full cycle is under a minute; stop the moment both have shown
            s = on_screen()
            for title in ("Happy hour", "Network notice"):
                if title in s:
                    seen.add(title)
        assert seen == {"Happy hour", "Network notice"}, f"saw only {seen} while offline"
        shot("05-offline-still-playing")
        start_server()
        conn.close()
        def flushed():
            c = sqlite3.connect(DB)
            n, d = c.execute("SELECT COUNT(*), COUNT(DISTINCT eid) FROM events").fetchone()
            c.close()
            return (n, d) if n > before + 5 else None
        n, d = wait_for(flushed, 60, "queued impressions to arrive after the server returned")
        assert n == d
        return f"both slides kept cycling with the server down; {n - before} queued events arrived after it came back, no duplicates"

    @step("deactivate: the master switches the tablet off and on")
    def _():
        did = master("GET", "/api/master/devices")[0]["id"]
        master("POST", f"/api/master/devices/{did}/deactivate", {})
        wait_for(lambda: "switched off" in on_screen(), 40, "the switched off screen")
        shot("06-deactivated")
        master("POST", f"/api/master/devices/{did}/deactivate", {"deactivated": False})
        wait_for(lambda: "switched off" not in on_screen() and ("Happy hour" in on_screen() or "Network notice" in on_screen()), 40, "content again")
        return "tablet showed the switched off screen, then resumed content after reactivation"

    @step("games: a customer plays on the tablet, the master decides which games exist")
    def _():
        if record:  # screenrecord stops at 3 minutes, so the games get a second clip of their own
            adb("shell", "pkill", "-2", "screenrecord", check=False)
            time.sleep(3)
            subprocess.Popen([ADB, "shell", "screenrecord", "--time-limit", "120", "--bit-rate", "3000000", "/sdcard/demo2.mp4"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        bid = master("GET", "/api/master/businesses")[0]["id"]
        master("PATCH", f"/api/master/businesses/{bid}", {"features": {"games": True}})
        wait_for(lambda: "Touch to play" in on_screen(), 40, "the play hint to appear after the business got games")
        adb("shell", "input", "tap", "512", "300")  # a customer touches the slide
        wait_for(lambda: "Tic-tac-toe" in on_screen() and "Memory match" in on_screen(), 20, "the game menu")
        shot("09-game-menu")
        assert tap_label("Tic-tac-toe")
        wait_for(lambda: "Your move" in on_screen(), 20, "the tic-tac-toe board")
        assert wait_for(lambda: tap_label("cell 5"), 10, "cell 5 to tap")
        wait_for(lambda: "Xcell 5" in on_screen() and "Ocell" in on_screen(), 10, "the customer's X and the tablet's reply")
        shot("10-game-tictactoe")
        # nobody touches it: back to the slideshow by itself, and the play is queued like an impression
        wait_for(lambda: "Your move" not in on_screen() and ("Happy hour" in on_screen() or "Network notice" in on_screen()
                                                              or "Touch to play" in on_screen()), 60, "the slideshow to come back by itself")
        c = sqlite3.connect(DB)
        wait_for(lambda: c.execute("SELECT COUNT(*) FROM events WHERE kind='game' AND game='tictactoe'").fetchone()[0] >= 1, 30,
                 "the play to reach the server")
        c.close()
        plays = {g["game"]: g["plays"] for g in master("GET", "/api/master/stats")["per_game"]}
        assert plays.get("tictactoe", 0) >= 1, plays
        # the master switches Memory match off for the whole network: the menu on the tablet loses it
        master("PATCH", "/api/master/games/memory", {"enabled": False})
        def menu_without_memory() -> bool:
            s = on_screen()
            if "Tic-tac-toe" not in s:
                adb("shell", "input", "tap", "512", "300")  # open the menu
                return False
            if "Memory match" in s:
                tap_label("Back to slides")  # the tablet has not synced yet: close the menu and look again
                return False
            return True
        wait_for(menu_without_memory, 60, "the menu to lose the game the master disabled", poll=0.3)
        shot("11-game-menu-memory-disabled")
        master("PATCH", "/api/master/games/memory", {"enabled": True})
        wait_for(lambda: "Your move" not in on_screen() and "Tic-tac-toe" not in on_screen(), 60, "the menu to close by itself")
        return "menu, tic-tac-toe move and reply, idle return to slides, play counted by the server, a master disabled game left the menu"

    @step("payment: a priced game is paid for from a phone, plays for a timed pass and ends by itself")
    def _():
        master("PATCH", "/api/master/games/memory", {"price_cents": 199})
        def priced_menu() -> bool:
            s = on_screen()
            if "Memory match ($1.99)" in s:
                return True
            if "Tic-tac-toe" in s or "Scan with your phone" in s:
                tap_label("Back to slides") or tap_label("Cancel")  # a menu opened before the price synced: close it and look again
            else:
                adb("shell", "input", "tap", "512", "300")
            return False
        wait_for(priced_menu, 90, "the menu to show the price", poll=0.3)
        adb("logcat", "-c")
        assert tap_label("Memory match ($1.99)")
        wait_for(lambda: "Scan with your phone to pay" in on_screen(), 20, "the payment QR code")
        shot("13-pay-with-phone")
        c = sqlite3.connect(DB)
        pid = wait_for(lambda: (c.execute("SELECT id FROM purchases WHERE status='pending'").fetchone() or [None])[0], 10, "the purchase on the server")
        # the customer's phone opens the pay page from the QR code and pays
        page = urllib.request.urlopen(urllib.request.Request(f"{BASE}/pay/{pid}/confirm", method="POST", data=b""), timeout=20).read().decode()
        assert "Paid" in page, page[:200]
        wait_for(lambda: "Find the pairs" in on_screen(), 25, "the game to open after payment")
        shot("14-game-after-payment")
        wait_for(lambda: "pass expired" in adb("logcat", "-d", "-s", "KioskFleet:I", check=False), 40, "the pass to run out", poll=2)
        wait_for(lambda: "Find the pairs" not in on_screen(), 15, "the game to close with the pass")
        rev = {r["game"]: r["cents"] for r in master("GET", "/api/master/stats")["revenue"]}
        assert rev.get("memory") == 199, rev
        c.close()
        master("PATCH", "/api/master/games/memory", {"price_cents": 0})
        return "QR code on the tablet, paid on the phone page, game opened, closed by itself when the pass ran out, revenue counted as 1.99"

    @step("video: an operator uploads an MP4 and the tablet plays it")
    def _():
        clip = tmp / "clip.mp4"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=4:size=320x180:rate=15",
                        "-pix_fmt", "yuv420p", "-c:v", "libx264", "-profile:v", "baseline", "-movflags", "+faststart", str(clip)], check=True, timeout=60)
        adb("logcat", "-c")
        vid = http("POST", "/api/operator/slides/video?title=Menu%20loop&duration_s=6", op, data=clip.read_bytes())["id"]
        wait_for(lambda: f"video slide {vid}" in adb("logcat", "-d", "-s", "KioskFleet:I", check=False), 90, "the tablet to start the video slide", poll=2)
        time.sleep(1.5)
        shot("12-video-slide")
        from PIL import Image
        colours = Image.open(SCREENS / "12-video-slide.png").convert("RGB").getcolors(maxcolors=1_000_000)
        assert colours and len(colours) > 15, "the video slide is a flat screen, nothing was drawn"
        assert "video error" not in adb("logcat", "-d", "-s", "KioskFleet:W", check=False)
        operator("DELETE", f"/api/operator/slides/{vid}")
        return f"uploaded {clip.stat().st_size} bytes of MP4, the tablet downloaded and played it, the screen showed picture content"

    @step("boot: after a reboot the app is back in front with nobody touching it")
    def _():
        adb("reboot")
        wait_for(lambda: "emulator-5554" not in adb("devices", check=False), 60, "the emulator to go down", poll=1)
        adb("wait-for-device", timeout=240)
        wait_for(lambda: adb("shell", "getprop", "sys.boot_completed", check=False).strip() == "1", 180, "boot", poll=3)
        wait_for(lambda: PKG in focus(), 90, "the app to take the screen by itself", poll=2)
        wait_for(lambda: "Happy hour" in on_screen() or "Network notice" in on_screen(), 90, "content after boot", poll=2)
        assert wait_for(lambda: lock_task_state() == "LOCKED", 30, "lock task again", poll=2)
        shot("07-after-reboot")
        return "app focused, playing and locked again after adb reboot, no launch command sent"

    @step("update: the server publishes version 2 and the tablet installs it by itself")
    def _():
        apk = v2.read_bytes()
        rel = http("PUT", f"/api/master/app-release?version_code={base + 2}", MASTER, data=apk)
        def version():
            out = adb("shell", "dumpsys", "package", PKG, check=False)
            m = re.search(r"versionCode=(\d+)", out)
            return int(m.group(1)) if m else 0
        wait_for(lambda: version() == base + 2, 120, "the installed version to go up by one", poll=3)
        wait_for(lambda: PKG in focus() and ("Happy hour" in on_screen() or "Network notice" in on_screen()), 90, "app running again after the update", poll=2)
        shot("08-after-update")
        return f"versionCode {base + 1} to {base + 2} from the server (sha256 {rel['sha256'][:12]}...), app back on screen with content"

    @step("tampered release: a wrong checksum is refused")
    def _():
        bad = b"PK\x03\x04" + b"tampered" * 50
        before = http("PUT", f"/api/master/app-release?version_code={base + 3}", MASTER, data=bad)
        conn = sqlite3.connect(DB)
        conn.execute("UPDATE app_release SET sha256=?", ("0" * 64,))  # the server says one thing, the file is another
        conn.commit()
        conn.close()
        wait_for(lambda: "checksum mismatch" in adb("logcat", "-d", "-s", "KioskFleet:I", check=False), 60, "the app to refuse the file", poll=2)
        out = adb("shell", "dumpsys", "package", PKG, check=False)
        assert re.search(rf"versionCode={base + 2}\b", out), "tablet took a release whose checksum did not match"
        return "installed version stayed where the update left it; the app logged checksum mismatch and discarded the file"


if __name__ == "__main__":
    sys.exit(main())
