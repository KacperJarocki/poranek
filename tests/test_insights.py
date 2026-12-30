from datetime import date, timedelta

import pytest

from poranek import comment, model, web
from poranek.demo import demo_raw
from poranek.insights import clock_minutes, fitness, intensity, volume

TODAY = date(2026, 12, 30)


def analyzed(change=None, target=(10, 12)):
    data = demo_raw(TODAY)
    if change:
        change(data)
    return model.analyze(data, target)


def activity(ago, load=100, minutes=60, **more):
    return {"activityName": "x", "activityType": {"typeKey": "running"}, "duration": minutes * 60,
            "startTimeLocal": f"{TODAY - timedelta(days=ago)} 08:00:00", "activityTrainingLoad": load} | more


def parsed(items):
    return [model.parse_activity(a) for a in items]


def test_constant_load_gives_balance():
    fit = fitness(parsed([activity(n) for n in range(1, 181)]), TODAY.isoformat())
    assert fit["fitness"] == pytest.approx(100, abs=2) and fit["fatigue"] == pytest.approx(100, abs=0.1)
    assert fit["label"] == "Równowaga" and max(fit["series"]) == TODAY.isoformat()


def test_fitness_needs_six_weeks():
    assert fitness(parsed([activity(n) for n in range(1, 30)]), TODAY.isoformat()) is None


def test_hard_block_shows_as_fatigue():
    acts = [activity(n, load=300 if n <= 7 else 80) for n in range(1, 120)]
    assert fitness(parsed(acts), TODAY.isoformat())["form"] < -30


def test_too_much_middle_zone_switches_to_easy():
    def grey(data):
        for a in data["activities"]:
            a.pop("hrTimeInZone_1", None), a.pop("hrTimeInZone_2", None)
            a["hrTimeInZone_3"] = 3000
        # Mocny i długi trening niedawno: bez szarej strefy wyszłoby tempo.
        data["activities"].append(activity(2, load=60, minutes=100, anaerobicTrainingEffect=3.1, hrTimeInZone_3=3000))
        data["hrv"]["hrvSummaries"][-1]["lastNightAvg"] = 45
    s = analyzed(grey)
    assert s["intensity"]["share"][1] > 35 and s["level"] in (model.MODERATE, model.HARD)
    assert s["plan"]["kind"] == "easy" and "środkowej" in s["plan"]["why"][0]


def test_plan_respects_weekly_load():
    def heavy(data):
        data["activities"] = [activity(n, load=100) for n in range(8, 100, 2)]
        data["activities"] += [activity(n, load=115) for n in (3, 4, 5, 6)]
    s = analyzed(heavy)
    assert s["plan"]["kind"] == "easy" and "górnej granicy" in s["plan"]["why"][0]


def test_rest_day_has_no_plan():
    def sick(data):
        data["hrv"]["hrvSummaries"][-1]["lastNightAvg"] = 40
        data["days"]["data"][-1]["heartRate"]["restingValue"] = 60
    s = analyzed(sick)
    assert s["plan"] is None and s["volume"]["today"] == 0


def test_volume_builds_up_gradually():
    s = analyzed()
    v = s["volume"]
    assert v["usual"] < 10 and v["goal"] == pytest.approx(max(v["usual"] * 1.1, v["usual"] + 0.5))
    assert v["weeks"] > 0 and v["days_left"] == 5  # środa


def test_volume_at_target_and_when_tired():
    acts = parsed([activity(n, load=80, minutes=95) for n in range(1, 60)])
    calm = {"ratio": 1.0}
    assert volume(acts, calm, None, TODAY.isoformat(), (10, 12))["goal"] <= 12
    tired = volume(acts, calm, {"form": -40}, TODAY.isoformat(), (10, 12))
    assert tired["goal"] == pytest.approx(tired["usual"])


def test_drivers_add_up_to_score():
    s = analyzed()
    assert 100 - sum(r["lost"] for r in s["drivers"]) == pytest.approx(s["score"], abs=0.51)


def test_intensity_ignores_sessions_without_heart_rate():
    acts = [activity(n, hrTimeInZone_2=3600) for n in range(1, 6)] + [activity(7)]
    split = intensity(parsed(acts), TODAY.isoformat())
    assert split["share"] == [100, 0, 0] and split["skipped"] == 1


def test_bedtime_formats():
    assert clock_minutes("2026-12-30T00:30:00") == 750
    assert clock_minutes(30 * 60 * 1000) == 750  # epoka w ms
    assert clock_minutes(None) is None


GOOD = "Dziś masz świeżość na interwały, bo ostatni mocny trening był 4 dni temu, a HRV jest w normie. Pilnuj równego tempa."


def test_comment_guard():
    source = "Ostatni mocny trening był 4 dni temu. Tętno 152–170 ud./min. Dług 3,9 h."
    assert comment.problem(GOOD, source) is None
    assert "152" not in (comment.problem(GOOD + " Trzymaj 152 do 170.", source) or "")
    assert "180" in comment.problem(GOOD + " Dobij do 180.", source)
    assert comment.problem("Za krótko.", source)
    assert comment.problem("- punkt pierwszy\n" + GOOD, source)


class Reply:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass

    def json(self):
        return {"message": {"content": self.text}}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(web.App, "today", lambda self: TODAY)
    app = web.App({"GARMIN_PERSONAL_API_KEY": "x", "PORANEK_PASSWORD": "x", "PORANEK_DATA": str(tmp_path),
                   "OLLAMA_URL": "http://nas:30068/", "OLLAMA_MODEL": "m"})
    app.raw = demo_raw(TODAY)
    return app


def test_comment_is_written_once_and_shown(app, monkeypatch):
    calls = []
    monkeypatch.setattr(comment.requests, "post", lambda url, **kw: calls.append(url) or Reply(GOOD))
    app.write_comment()
    app.write_comment()
    assert calls == ["http://nas:30068/api/chat"] and GOOD in web.page(app)
    app.raw["activities"].append(activity(0))  # decyzja się zmienia, komentarz znika
    assert GOOD not in web.page(app)


def test_ollama_off_then_on(app, monkeypatch):
    def down(*args, **kwargs):
        raise comment.requests.ConnectionError

    monkeypatch.setattr(comment.requests, "post", down)
    app.write_comment()
    assert "Co możesz dziś robić" in web.page(app) and app.gave_up is None
    monkeypatch.setattr(comment.requests, "post", lambda url, **kw: Reply(GOOD))
    app.write_comment()
    assert GOOD in web.page(app)


def test_invented_numbers_stop_after_two_tries(app, monkeypatch):
    calls = []
    monkeypatch.setattr(comment.requests, "post", lambda url, **kw: calls.append(1) or Reply(GOOD + " Spal 777 kcal."))
    app.write_comment()
    app.write_comment()
    assert len(calls) == 2 and "777" not in web.page(app)
