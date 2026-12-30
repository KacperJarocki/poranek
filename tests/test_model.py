from datetime import date, timedelta

from poranek import model
from poranek.demo import demo_raw

TODAY = date(2026, 12, 30)


def raw(**changes):
    return demo_raw(TODAY) | changes


def ride(day, hour, minutes, kind="virtual_ride", **more):
    return {"activityName": "x", "activityType": {"typeKey": kind},
            "startTimeLocal": f"{day} {hour}:00", "duration": minutes * 60} | more


def test_good_day():
    s = model.analyze(raw())
    assert s["score"] >= 75 and s["level"] == model.HARD
    assert "Zwift" in [o["title"] for o in s["options"]]


def test_no_night_means_no_score():
    data = raw()
    data["sleep"].pop()
    data["hrv"]["hrvSummaries"].pop()
    s = model.analyze(data)
    assert s["score"] is None and s["options"] == []


def test_low_hrv_and_high_pulse_forces_rest():
    data = raw()
    data["hrv"]["hrvSummaries"][-1]["lastNightAvg"] = 40
    data["days"]["data"][-1]["heartRate"]["restingValue"] = 60
    s = model.analyze(data)
    assert s["level"] == model.REST and "infekcją" in s["reasons"][0]


def test_hard_yesterday_caps_to_easy():
    data = raw()
    data["activities"].append(ride(TODAY - timedelta(days=1), "08:00", 60, "running",
                                   activityTrainingLoad=150, anaerobicTrainingEffect=3.5))
    assert model.analyze(data)["level"] == model.EASY


def test_load_spike():
    day = lambda n: TODAY - timedelta(days=n)
    acts = [ride(day(20), "08:00", 60, activityTrainingLoad=100)]
    acts += [ride(day(n), "08:00", 60, activityTrainingLoad=200) for n in (1, 3, 5)]
    s = model.analyze(raw(activities=acts))
    assert s["load"]["state"] == "Skok obciążenia" and s["level"] <= model.EASY


def test_new_account_has_no_ratio():
    acts = [ride(TODAY - timedelta(days=2), "08:00", 60, activityTrainingLoad=100)]
    assert model.analyze(raw(activities=acts))["load"]["ratio"] is None


def test_zwift_load_fallbacks():
    zones = demo_raw(TODAY)["zones"]
    d = {"duration": 3600}
    assert model.activity_load(d | {"activityTrainingLoad": 90}, zones) == (90, False)
    assert model.activity_load(d | {"activityTrainingLoad": 0, "hrTimeInZone_3": 1200}, zones) == (60, True)
    assert model.activity_load(d | {"averageHR": 140}, zones) == (180, True)
    assert model.activity_load(d | {"trainingStressScore": 60}, None) == (90, True)
    assert model.activity_load(d, None) == (42, True)


def test_same_ride_from_watch_and_zwift_counts_once():
    day = TODAY - timedelta(days=2)
    twins = [ride(day, "18:00", 60, hrTimeInZone_3=3000),
             ride(day, "18:02", 58, "indoor_cycling", activityTrainingLoad=95),
             ride(day, "20:00", 30)]
    merged = model.merge_duplicates([model.parse_activity(a) for a in twins])
    assert sorted(a["load"] for a in merged) == [21, 95]
    assert next(a for a in merged if a["load"] == 95)["virtual"]


def test_empty_everything():
    s = model.analyze({"date": "2026-12-30", "fetched_at": "2026-12-30T05:00:00+00:00"})
    assert s["score"] is None
