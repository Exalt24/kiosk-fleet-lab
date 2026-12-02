import base64
import io
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kiosk_server.app import create_app  # noqa: E402

MASTER = "m" * 24


def stub_ai(prompt: str) -> dict:
    return {"title": "Taco Tuesday", "body": "Five dollar tacos all day", "bg": "#1b2a41", "fg": "#ffffff"}


def png_b64(color="red") -> str:
    out = io.BytesIO()
    Image.new("RGB", (8, 8), color).save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode()


class World:
    """A small platform: two businesses with an operator each, a master, tablets on demand."""

    def __init__(self, tmp_path, ai=stub_ai):
        self.app = create_app(str(tmp_path / "t.db"), MASTER, ai_provider=ai, public_url="http://hub.test")
        self.c = TestClient(self.app)
        self.m = {"Authorization": f"Bearer {MASTER}"}
        self.biz, self.op = {}, {}
        for name in ("Alpha Grill", "Beta Bar"):
            bid = self.c.post("/api/master/businesses", json={"name": name}, headers=self.m).json()["id"]
            tok = self.c.post("/api/master/operators", json={"business_id": bid, "name": name + " owner"}, headers=self.m).json()["token"]
            self.biz[name], self.op[name] = bid, {"Authorization": f"Bearer {tok}"}
        self.alpha, self.beta = self.op["Alpha Grill"], self.op["Beta Bar"]

    def tablet(self, op, label="t"):
        reg = self.c.post("/api/device/register").json()
        h = {"Authorization": f"Bearer {reg['token']}"}
        r = self.c.post("/api/operator/devices/activate", json={"code": reg["pair_code"], "label": label, "table_name": "T1"}, headers=op)
        assert r.status_code == 200, r.text
        return reg["device_id"], h

    def config(self, h):
        r = self.c.get("/api/device/config", headers=h)
        assert r.status_code == 200
        return r.json()


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)
