"""Zmyślone dane w kształcie odpowiedzi Garmina, żeby obejrzeć apkę bez klucza."""

import random
from datetime import date, datetime, timedelta, timezone

# (dni temu, typ, nazwa, minuty, obciążenie, TE aerobowy, TE beztlenowy)
WEEK = [
    (1, "running", "Bieg spokojny", 45, 85, 2.8, 0.2),
    (2, "strength_training", "Siła", 50, 45, 1.6, 1.0),
    (4, "running", "Interwały 5×1 km", 55, 190, 3.9, 3.2),
    (5, "virtual_ride", "Zwift - Watopia", 80, None, None, None),
    (6, "strength_training", "Siła", 50, 50, 1.7, 1.1),
    (7, "running", "Długi bieg", 95, 175, 3.8, 0.1),
]


def demo_raw(today: date) -> dict:
    rng = random.Random(7)
    dates = [(today - timedelta(days=n)).isoformat() for n in range(28, -1, -1)]
    activities = []
    for week in range(26):
        for ago, kind, name, minutes, load, aerobic, anaerobic in WEEK:
            day = today - timedelta(days=ago + 7 * week)
            scale = rng.uniform(0.8, 1.05) * (1 - week * 0.012)
            activity = {
                "activityName": name, "activityType": {"typeKey": kind},
                "startTimeLocal": f"{day} 17:30:00", "duration": minutes * 60 * scale,
            }
            hard = (anaerobic or 0) >= 3
            pulse = 158 if hard else 138 + rng.randint(-3, 3)
            activity["averageHR"] = pulse
            if kind == "running":
                activity["averageSpeed"] = (3.4 if hard else 2.85) * (1 - week * 0.006)
                spread = (15, 45, 15, 20, 5) if hard else (15, 70, 14, 1, 0)
                activity |= {f"hrTimeInZone_{z}": minutes * 60 * scale * p / 100 for z, p in enumerate(spread, 1)}
            if kind == "virtual_ride":
                activity["avgPower"] = 172 * (1 - week * 0.004)
            if load is None:  # Zwift: Garmin nie policzył, jest tylko tętno
                activity["hrTimeInZone_2"] = 50 * 60 * scale
                activity["hrTimeInZone_3"] = 15 * 60 * scale
            else:
                activity |= {"activityTrainingLoad": load * scale,
                             "aerobicTrainingEffect": aerobic, "anaerobicTrainingEffect": anaerobic}
            activities.append(activity)
    hrv = [58 + rng.randint(-7, 7) for _ in dates[:-1]] + [61]
    rhr = [49 + rng.randint(-2, 2) for _ in dates[:-1]] + [48]
    hours = [7.2 + rng.uniform(-1.2, 1.0) for _ in dates[:-1]] + [7.7]
    return {
        "date": today.isoformat(), "fetched_at": datetime.now(timezone.utc).isoformat(),
        "errors": {}, "demo": True,
        "sleep": [{"calendarDate": d, "sleepTimeSeconds": int(h * 3600),
                   "sleepScores": {"overall": {"value": int(40 + h * 5.6)}},
                   "sleepNeed": {"actual": 480},
                   "sleepStartTimestampLocal": f"{d}T00:{rng.randint(0, 50):02d}:00"} for d, h in zip(dates, hours)],
        "hrv": {"hrvSummaries": [{"calendarDate": d, "lastNightAvg": v, "status": "BALANCED",
                                  "baseline": {"lowUpper": 47, "balancedLow": 52, "balancedUpper": 66}}
                                 for d, v in zip(dates, hrv)]},
        "days": {"data": [{"calendarDate": d, "heartRate": {"restingValue": v}} for d, v in zip(dates, rhr)]},
        "today": {"calendarDate": today.isoformat(), "bodyBatteryAtWakeTime": 84},
        "vo2max": [{"generic": {"calendarDate": dates[0], "vo2MaxPreciseValue": 50.6}},
                   {"generic": {"calendarDate": dates[-2], "vo2MaxPreciseValue": 51.3}}],
        "zones": [{"sport": "DEFAULT", "zone1Floor": 95, "zone2Floor": 114, "zone3Floor": 133,
                   "zone4Floor": 152, "zone5Floor": 171}],
        "activities": activities,
    }
