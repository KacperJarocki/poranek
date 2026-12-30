"""Ocena dnia. Czyste funkcje: surowe odpowiedzi Garmina -> podsumowanie.

Personal API nie udostępnia Training Readiness ani Training Status, więc
gotowość i obciążenie liczymy tu sami, względem własnych 28 dni.
Progi są umowne; wszystkie siedzą w tym pliku.
"""

from collections import Counter
from datetime import date, datetime, timedelta
from statistics import median

from .insights import budget, collect, drivers, fitness, intensity, volume
from .workout import plan

WEIGHTS = {"hrv": 0.30, "sleep": 0.25, "rhr": 0.15, "battery": 0.15, "load": 0.15}
REST, EASY, MODERATE, HARD = range(4)
HEADLINES = {
    REST: "Dziś odpoczynek",
    EASY: "Dziś lekko",
    MODERATE: "Dziś umiarkowanie",
    HARD: "Dziś możesz mocno",
}
SPORT_NAMES = {
    "run": "Bieg", "bike": "Rower", "swim": "Pływanie",
    "strength": "Siła", "walk": "Marsz", "other": "Trening",
}


def clip(value, low=10, high=100):
    return max(low, min(high, value))


def sport_of(type_key):
    key = (type_key or "").lower()
    for sport, words in (
        ("run", ("running", "run")),
        ("bike", ("cycling", "biking", "bmx", "ride")),
        ("swim", ("swimming",)),
        ("strength", ("strength", "hiit", "bouldering", "climbing")),
        ("walk", ("walking", "hiking", "ruck")),
    ):
        if any(word in key for word in words):
            return sport
    return "other"


def zone_minutes(activity):
    return [(activity.get(f"hrTimeInZone_{z}") or 0) / 60 for z in range(1, 6)]


def activity_load(activity, zones=None):
    """(obciążenie, czy_szacowane).

    Garmin nie zawsze liczy obciążenie jazdom z Zwifta i innym importom. Wtedy
    kolejno: minuty ważone strefą tętna, średnie tętno, TSS z mocy, sam czas.
    """
    minutes = (activity.get("duration") or 0) / 60
    load = activity.get("activityTrainingLoad")
    if load:
        return load, False
    in_zones = zone_minutes(activity)
    if sum(in_zones):
        return sum(m * weight for weight, m in enumerate(in_zones, 1)), True
    pulse = activity.get("averageHR")
    table = {z.get("sport"): z for z in zones or []}.get("DEFAULT")
    if pulse and table:
        zone = sum(pulse >= (table.get(f"zone{n}Floor") or 999) for n in range(1, 6))
        return minutes * max(zone, 0.7), True
    if activity.get("trainingStressScore"):
        return activity["trainingStressScore"] * 1.5, True
    return minutes * 0.7, True


def parse_activity(raw, hr_zones=None):
    load, estimated = activity_load(raw, hr_zones)
    zones = zone_minutes(raw)
    kind = (raw.get("activityType") or {}).get("typeKey") or ""
    return {
        "date": (raw.get("startTimeLocal") or "")[:10],
        "start": raw.get("startTimeLocal"),
        "name": raw.get("activityName") or "Bez nazwy",
        "sport": sport_of(kind),
        "virtual": "virtual" in kind.lower(),
        "trail": "trail" in kind.lower(),
        "zones": zones,
        "hr": raw.get("averageHR"),
        "speed": raw.get("averageSpeed"),
        "power": raw.get("avgPower"),
        "minutes": (raw.get("duration") or 0) / 60,
        "load": load,
        "estimated": estimated,
        "hard": (
            (raw.get("aerobicTrainingEffect") or 0) >= 4
            or (raw.get("anaerobicTrainingEffect") or 0) >= 3
            or zones[3] + zones[4] >= 15
        ),
    }


def merge_duplicates(activities):
    """Ta sama jazda z Zwifta i z zegarka liczy się raz (nakładanie > połowy krótszej)."""
    def span(a):
        start = datetime.fromisoformat(a["start"])
        return start, start + timedelta(minutes=a["minutes"])

    kept = []
    # Pierwszeństwo ma wpis z obciążeniem od Garmina, potem ten z większym.
    for a in sorted(activities, key=lambda a: (a["estimated"], -a["load"])):
        twin = None
        for b in kept:
            if a["sport"] != b["sport"] or not a["start"] or not b["start"]:
                continue
            (a0, a1), (b0, b1) = span(a), span(b)
            shorter = min(a1 - a0, b1 - b0)
            if shorter and min(a1, b1) - max(a0, b0) > shorter / 2:
                twin = b
                break
        if twin:
            twin["virtual"] |= a["virtual"]
            twin["hard"] |= a["hard"]
        else:
            kept.append(a)
    return kept


def by_date(items, value):
    out = {}
    for item in items or []:
        day, val = item.get("calendarDate"), value(item)
        if day and val is not None:
            out[day] = val
    return out


def hrv_view(series, summary, today):
    value = series.get(today)
    past = [v for d, v in series.items() if d < today]
    base = (summary or {}).get("baseline") or {}
    low, high = base.get("balancedLow"), base.get("balancedUpper")
    if not (low and high) and len(past) >= 7:
        low, high = median(past) * 0.9, median(past) * 1.1
    if value is None or not (low and high):
        return {"value": value, "low": low, "high": high, "score": None, "below": False}
    if value < low:
        score = clip(80 - 60 * (low - value) / (low * 0.25))
    else:
        score = 90 if value <= high else 80
    return {"value": value, "low": low, "high": high, "score": score, "below": value < low}


def rhr_view(series, today):
    value = series.get(today)
    past = [v for d, v in series.items() if d < today]
    norm = median(past) if len(past) >= 7 else None
    if value is None or norm is None:
        return {"value": value, "norm": norm, "diff": None, "score": None}
    diff = value - norm
    return {"value": value, "norm": norm, "diff": diff, "score": clip(92 - 10 * max(0, diff))}


def load_view(activities, today):
    day = date.fromisoformat(today)
    daily = {(day - timedelta(days=n)).isoformat(): 0.0 for n in range(28, -1, -1)}
    for activity in activities:
        if activity["date"] in daily:
            daily[activity["date"]] += activity["load"]
    done = [v for d, v in daily.items() if d < today]  # 28 pełnych dni, od najstarszego
    acute, chronic = sum(done[-7:]), sum(done) / 4
    # Bez treningów sprzed ostatniego tygodnia nie ma z czym porównywać.
    ratio = acute / chronic if sum(done[:-7]) > 0 else None
    streak = 0
    for value in reversed(done):
        if value <= 0:
            break
        streak += 1
    score = None
    if ratio is not None:
        recent = (0.65 * done[-1] + 0.35 * done[-2]) / (chronic / 7)
        score = clip(100 - 25 * max(0, recent - 0.5))
    if ratio is None:
        state = ("Za mało historii", "Potrzebuję około trzech tygodni treningów, żeby ocenić trend.")
    elif ratio < 0.6:
        state = ("Odpuszczasz", "Ostatni tydzień był dużo lżejszy niż zwykle.")
    elif ratio < 0.8:
        state = ("Luźniejszy tydzień", "Trochę mniej niż zwykle, dobry moment na świeżość.")
    elif ratio <= 1.3:
        state = ("Trzymasz rytm", "Obciążenie jest zbliżone do Twojego normalnego tygodnia.")
    elif ratio <= 1.5:
        state = ("Mocno dokładasz", "Tydzień wyraźnie cięższy niż zwykle.")
    else:
        state = ("Skok obciążenia", "Dużo więcej niż zwykle. Teraz lepiej odpuścić.")
    return {
        "daily": daily, "acute": acute, "chronic": chronic, "ratio": ratio,
        "streak": streak, "score": score, "state": state[0], "state_text": state[1],
    }


def pick_level(score, hrv, rhr, sleep_hours, load, hard_yesterday, done_today):
    """Poziom z wyniku, potem ograniczenia. Zwraca (poziom, powody ograniczeń)."""
    level = REST if score < 35 else EASY if score < 55 else MODERATE if score < 75 else HARD
    caps = []
    if hrv["below"] and (rhr["diff"] or 0) >= 7:
        caps.append((REST, "HRV jest poniżej normy, a tętno spoczynkowe dużo wyższe niż zwykle. "
                           "Organizm może walczyć z infekcją albo zmęczeniem."))
    if sleep_hours is not None and sleep_hours < 5:
        caps.append((EASY, "Sen poniżej 5 godzin."))
    if hard_yesterday:
        caps.append((EASY, "Wczoraj był mocny trening."))
    if load["ratio"] is not None and load["ratio"] > 1.3:
        cap = EASY if load["ratio"] > 1.5 else MODERATE
        caps.append((cap, "Ostatni tydzień jest wyraźnie cięższy niż Twoja norma."))
    if load["streak"] >= 6:
        caps.append((EASY, f"{load['streak']} dni treningowych z rzędu bez przerwy."))
    if done_today:
        caps.append((EASY, "Dziś masz już trening za sobą."))
    final = min([level, *(cap for cap, _ in caps)])
    return final, [text for cap, text in caps if cap < level]


def zone_range(zones, sport, level):
    """Zakres tętna: lekko = strefa 2, umiarkowanie = 3, mocno = od 4."""
    wanted = {"run": "RUNNING", "bike": "CYCLING", "swim": "SWIMMING"}.get(sport)
    table = {z.get("sport"): z for z in zones or []}
    zone = table.get(wanted) or table.get("DEFAULT")
    if not zone:
        return None
    n = {EASY: 2, MODERATE: 3, HARD: 4}[level]
    low, high = zone.get(f"zone{n}Floor"), zone.get(f"zone{n + 1}Floor")
    if not low or not high:
        return None
    return f"{low}+ ud./min w odcinkach" if level == HARD else f"{low}–{high - 1} ud./min"


def options(level, activities, zones, skip=None):
    """Propozycje z tego, co faktycznie robisz; czas z mediany Twoich sesji."""
    walk = {"title": "Spacer", "detail": "20–40 min, swobodnie"}
    if level == REST:
        return [walk, {"title": "Mobilność", "detail": "10–15 min rozciągania albo nic. Wolne też się liczy."}]
    counts = Counter(a["sport"] for a in activities if a["sport"] not in ("walk", "other", skip))
    found = []
    for sport, _ in counts.most_common(3):
        usual = median(a["minutes"] for a in activities if a["sport"] == sport)
        minutes = max(20, round(usual * (0.75 if level == EASY else 1) / 5) * 5)
        name = SPORT_NAMES[sport]
        same = [a["virtual"] for a in activities if a["sport"] == sport]
        if sport == "bike" and sum(same) * 2 >= len(same):
            name = "Zwift"
        if sport == "strength":
            how = {EASY: "lekko, technika, bez serii do upadku",
                   MODERATE: "normalna sesja, zostaw 2–3 powtórzenia w zapasie",
                   HARD: "ciężej, główne boje"}[level]
            found.append({"title": name, "detail": f"około {minutes} min, {how}"})
            continue
        how = {EASY: "spokojnie, tak żeby dało się rozmawiać",
               MODERATE: "równe, żywsze tempo",
               HARD: "interwały albo tempo, z rozgrzewką"}[level]
        pulse = zone_range(zones, sport, level)
        found.append({"title": name, "detail": f"około {minutes} min, {how}" + (f" ({pulse})" if pulse else "")})
    if level == EASY or not found:
        found.append(walk)
    return found


def analyze(raw, target=(10, 12)):
    today = raw["date"]
    yesterday = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
    nights = {s["calendarDate"]: s for s in raw.get("sleep") or [] if s.get("calendarDate")}
    hrvs = {h["calendarDate"]: h for h in (raw.get("hrv") or {}).get("hrvSummaries") or [] if h.get("calendarDate")}
    days = (raw.get("days") or {}).get("data") or []
    daily = raw.get("today") or {}
    activities = merge_duplicates(
        [parse_activity(a, raw.get("zones")) for a in raw.get("activities") or []])

    hrv_series = {d: h["lastNightAvg"] for d, h in hrvs.items() if h.get("lastNightAvg")}
    hrv = hrv_view(hrv_series, hrvs.get(today), today)
    rhr_series = by_date(days, lambda d: (d.get("heartRate") or {}).get("restingValue"))
    rhr = rhr_view(rhr_series, today)

    night = nights.get(today) or {}
    seconds = night.get("sleepTimeSeconds") or None
    need = (night.get("sleepNeed") or {}).get("actual")
    sleep_score = ((night.get("sleepScores") or {}).get("overall") or {}).get("value")
    sleep = {
        "hours": seconds / 3600 if seconds else None,
        "score": sleep_score,
        "need_hours": need / 60 if need else None,
        "series": {d: s["sleepTimeSeconds"] / 3600 for d, s in nights.items() if s.get("sleepTimeSeconds")},
    }
    if sleep_score is None and seconds:
        sleep_score = clip(100 * sleep["hours"] / (sleep["need_hours"] or 8) - 10, 10, 90)

    battery = daily.get("bodyBatteryAtWakeTime") if daily.get("calendarDate") == today else None
    load = load_view(activities, today)
    month = [a for a in activities if a["date"] >= min(load["daily"])]
    split = intensity(activities, today)
    fit = fitness(activities, today)

    parts = {"hrv": hrv["score"], "sleep": sleep_score, "rhr": rhr["score"],
             "battery": battery, "load": load["score"]}
    known = {k: v for k, v in parts.items() if v is not None}
    # Bez nocy z dzisiaj nie zgadujemy: wczorajszy wynik udawałby dzisiejszy.
    ready = len([k for k in known if k != "load"]) >= 2 and ("hrv" in known or "sleep" in known)
    score = round(sum(WEIGHTS[k] * v for k, v in known.items()) / sum(WEIGHTS[k] for k in known)) if ready else None

    done_today = [a for a in activities if a["date"] == today and a["sport"] != "walk"]
    result = {
        "date": today, "fetched_at": raw["fetched_at"], "errors": raw.get("errors") or {},
        "demo": bool(raw.get("demo")), "score": score, "parts": parts,
        "hrv": hrv | {"series": hrv_series}, "rhr": rhr | {"series": rhr_series},
        "sleep": sleep, "battery": battery, "load": load,
        "vo2max": vo2max_view(raw.get("vo2max")),
        "recent": sorted(activities, key=lambda a: a["start"] or "", reverse=True)[:5],
        "estimated_load": any(a["estimated"] for a in month),
        "level": None, "plan": None, "drivers": [],
        "fitness": fit, "volume": volume(activities, load, fit, today, target), "intensity": split, "budget": budget(load, today),
        "insights": collect(activities, nights, hrv_series, rhr_series, load, today),
        "headline": "Czekam na dane z nocy", "reasons": [], "options": [],
    }
    if score is None:
        result["reasons"] = ["Zegarek jeszcze nie wysłał dzisiejszej nocy. Otwórz Garmin Connect "
                             "w telefonie, żeby zsynchronizować; sprawdzę ponownie za kilkanaście minut."]
        return result
    hard_yesterday = any(a["hard"] for a in activities if a["date"] == yesterday)
    level, limits = pick_level(score, hrv, rhr, sleep["hours"], load, hard_yesterday, bool(done_today))
    today_plan = None if done_today else plan(level, activities, raw.get("zones"), today, result["budget"], split, SPORT_NAMES)
    if result["volume"]:
        result["volume"]["today"] = room_today(result, month, level)
    result |= {
        "plan": today_plan, "drivers": drivers(parts, WEIGHTS),
        "level": level, "headline": HEADLINES[level],
        "reasons": limits + describe(hrv, rhr, sleep_score, battery, limits),
        "options": options(level, month, raw.get("zones"), today_plan and today_plan["sport"]),
    }
    return result


def room_today(result, month, level):
    """Najwięcej spokojnych minut na dziś: limit tygodnia, obciążenia i najdłuższej sesji."""
    if level == REST:
        return 0
    calm = [a for a in month if not a["hard"] and a["minutes"] >= 20 and a["sport"] in ("run", "bike", "swim")]
    if not calm:
        return None
    per_minute = median(a["load"] / a["minutes"] for a in calm)
    limits = [result["volume"]["left"] * 60, max(a["minutes"] for a in calm) * 1.1]
    if per_minute:
        limits.append(result["budget"] / per_minute)
    if level == EASY:
        limits.append(median(a["minutes"] for a in calm))
    return int(min(limits) / 5) * 5


def describe(hrv, rhr, sleep_score, battery, limits):
    good, bad = [], []
    told = any("HRV" in text for text in limits)  # to ograniczenie mówi już o HRV i tętnie
    if hrv["score"] is not None and not told:
        (bad if hrv["below"] else good).append("HRV poniżej Twojej normy." if hrv["below"] else "HRV w normie.")
    if sleep_score is not None:
        if sleep_score < 60:
            bad.append("Słaby sen.")
        elif sleep_score >= 80:
            good.append("Dobry sen.")
    if rhr["diff"] is not None and rhr["diff"] >= 4 and not told:
        bad.append(f"Tętno spoczynkowe o {rhr['diff']:.0f} wyższe niż zwykle.")
    if battery is not None and battery < 50:
        bad.append(f"Body Battery po przebudzeniu tylko {battery}.")
    # Przy ograniczeniach dobre wieści i tak pokazujemy: tłumaczą wynik.
    return bad + good


def vo2max_view(items):
    series = {}
    for item in items or []:
        value = item.get("generic") or item.get("cycling") or {}
        number = value.get("vo2MaxPreciseValue") or value.get("vo2MaxValue")
        if number and value.get("calendarDate"):
            series[value["calendarDate"]] = number
    if not series:
        return None
    order = sorted(series)
    return {"value": series[order[-1]], "change": series[order[-1]] - series[order[0]]}
