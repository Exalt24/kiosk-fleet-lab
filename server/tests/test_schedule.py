from pathlib import Path

import pytest

from kiosk_server.schedule import active

CASES = [l.split("\t") for l in (Path(__file__).resolve().parents[2] / "fixtures" / "schedule_cases.tsv").read_text(encoding="utf-8").splitlines() if l]


@pytest.mark.parametrize("name,start,end,days,mf,mt,now,tz,expected", CASES, ids=[c[0] for c in CASES])
def test_shared_schedule_cases(name, start, end, days, mf, mt, now, tz, expected):
    got = active(int(start), int(end), int(days), int(mf), int(mt), int(now), int(tz))
    assert got == (expected == "1")


def test_fixture_file_is_not_trivially_one_sided():
    outcomes = {c[-1] for c in CASES}
    assert outcomes == {"0", "1"} and len(CASES) >= 20
