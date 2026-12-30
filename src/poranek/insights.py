"""Wnioski, których nie widać wprost w Garminie. Czyste funkcje, bez AI.

Metody są znane i proste: forma/zmęczenie to średnie wykładnicze obciążenia
z 42 i 7 dni, progi świeżości są względne (obciążenie Garmina to nie TSS).
Porównania Twoich danych pokazują liczbę obserwacji i niczego nie dowodzą.
"""

from collections import Counter
from datetime import date, datetime, timedelta
from statistics import mean, median, pstdev

ENDURANCE = ("run", "bike", "swim")


def days_ago(day, today):
    return (date.fromisoformat(today) - date.fromisoformat(day)).days


def fitness(activities, today):
    """Forma (42 dni) i zmęczenie (7 dni) na rano danego dnia, czyli do wczoraj."""
    dated = [a for a in activities if a["date"] and a["date"] < today]
    if not dated:
        return None
    first = min(a["date"] for a in dated)
    span = days_ago(first, today)
    if span < 42:
        return None
    loads = Counter()
    for a in dated:
        loads[a["date"]] += a["load"]
    end = date.fromisoformat(today)
    fit = tired = 0.0
    series = {}
    for n in range(span, 0, -1):
        load = loads[(end - timedelta(days=n)).isoformat()]
        fit += (load - fit) / 42
        tired += (load - tired) / 7
        # Pierwsze 42 dni to rozbieg od zera, nie prawdziwa forma.
        if span - n >= 41 and n <= 90:
            series[(end - timedelta(days=n - 1)).isoformat()] = (fit, tired)
    if fit < 1:
        return None
    form = (fit - tired) / fit * 100
    month_ago = series.get((end - timedelta(days=28)).isoformat())
    trend = (fit / month_ago[0] - 1) * 100 if month_ago and month_ago[0] >= 1 else None
    if form < -30:
        label, text = "Bardzo zmęczony organizm", "Zmęczenie mocno wyprzedza formę. Kilka lżejszych dni da więcej niż kolejny mocny."
    elif form < -10:
        label, text = "Budujesz formę", "Zmęczenie jest trochę wyższe od formy. Tak wygląda okres, w którym trening działa."
    elif form < 5:
        label, text = "Równowaga", "Obciążenie utrzymuje formę, ale jej wyraźnie nie podnosi."
    elif form <= 25:
        label, text = "Świeżość", "Zmęczenie zeszło. Dobry moment na mocny trening, test albo start."
    else:
        label, text = "Długi luz", "Jesteś wypoczęty, ale forma już spada. Pora wrócić do regularności."
    return {"fitness": fit, "fatigue": tired, "form": form, "trend": trend,
            "label": label, "text": text, "series": series}


def intensity(activities, today):
    """Podział czasu z 28 dni w sportach wytrzymałościowych: spokojnie / środek / mocno."""
    window = [a for a in activities if a["sport"] in ENDURANCE and a["date"] and 0 < days_ago(a["date"], today) <= 28]
    known = [a for a in window if sum(a["zones"])]
    total = sum(sum(a["zones"]) for a in known)
    if len(known) < 4 or total < 60:
        return None
    share = [sum(sum(a["zones"][i] for i in group) for a in known) / total * 100 for group in ((0, 1), (2,), (3, 4))]
    if share[1] > 35:
        text = "Dużo czasu w środku: za mocno na regenerację, za lekko na bodziec. Spokojne sesje rób spokojniej."
    elif share[0] >= 75 and share[2] < 5:
        text = "Prawie wszystko spokojnie. Baza jest, brakuje jednego mocniejszego akcentu w tygodniu."
    elif share[2] > 25:
        text = "Bardzo dużo mocnej pracy. Trudno to utrzymać bez większej ilości spokojnych minut."
    elif share[0] >= 70:
        text = "Zdrowy układ: większość spokojnie i trochę mocno."
    else:
        text = "Mieszany układ. Więcej spokojnych minut ułatwi regenerację przed mocnymi dniami."
    return {"share": share, "sessions": len(known), "skipped": len(window) - len(known), "text": text}


def drivers(parts, weights):
    """Ile punktów ze 100 zabrał każdy składnik."""
    known = {k: v for k, v in parts.items() if v is not None}
    total = sum(weights[k] for k in known)
    rows = [{"key": k, "score": v, "max": weights[k] / total * 100,
             "lost": weights[k] / total * (100 - v)} for k, v in known.items()]
    return sorted(rows, key=lambda r: -r["lost"])


def budget(load, today):
    """Ile obciążenia zmieści się dziś, zanim 7 dni przekroczy 130% zwykłego tygodnia."""
    if load["ratio"] is None:
        return None
    last = [v for d, v in load["daily"].items() if d <= today][-7:]
    return max(0, 1.3 * load["chronic"] - sum(last))


def clock_minutes(value):
    """Godzina zaśnięcia jako minuty od południa (noc nie przeskakuje przez zero)."""
    try:
        if isinstance(value, (int, float)):
            # Garmin zapisuje czas "lokalny" jako epokę bez strefy.
            moment = datetime(1970, 1, 1) + timedelta(milliseconds=value)
        else:
            moment = datetime.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return (moment.hour * 60 + moment.minute - 720) % 1440


def number(value, digits=0):
    return f"{value:.{digits}f}".replace(".", ",")


def sleep_insights(nights, today):
    out = []
    week = [n for d, n in nights.items() if 0 <= days_ago(d, today) < 7 and n.get("sleepTimeSeconds")]
    pairs = [(n["sleepTimeSeconds"] / 3600, (n.get("sleepNeed") or {}).get("actual")) for n in week]
    pairs = [(slept, need / 60) for slept, need in pairs if need]
    if len(pairs) >= 5:
        debt = sum(need - slept for slept, need in pairs)
        if debt >= 3:
            out.append(("Dług snu", f"Przez {len(pairs)} nocy brakuje Ci razem {number(debt, 1)} h względem potrzeby według Garmina. "
                                    f"To średnio {number(debt / len(pairs) * 60)} min na noc."))
    times = [m for m in (clock_minutes(n.get("sleepStartTimestampLocal")) for d, n in nights.items()
                         if 0 <= days_ago(d, today) < 14) if m is not None]
    if len(times) >= 10:
        spread = pstdev(times)
        if spread >= 60:
            out.append(("Nieregularne zasypianie", f"Godzina zaśnięcia waha się u Ciebie o około {number(spread)} min. "
                                                   "Stała pora zwykle pomaga bardziej niż pojedyncza długa noc."))
    return out


def trend_insight(series, today, title, unit, up_is_good, threshold):
    week = [v for d, v in series.items() if 0 <= days_ago(d, today) < 7]
    before = [v for d, v in series.items() if 7 <= days_ago(d, today) <= 28]
    if len(week) < 5 or len(before) < 10:
        return []
    change = mean(week) - mean(before)
    if abs(change) < threshold * mean(before):
        return []
    good = (change > 0) == up_is_good
    return [(title, f"Średnia z 7 dni to {number(mean(week))} {unit}, wcześniej {number(mean(before))}. "
                    + ("To dobry znak: organizm radzi sobie z obciążeniem." if good
                       else "To zwykle znak nagromadzonego zmęczenia, stresu albo gorszego snu."))]


def response_insight(activities, hrv_series, today):
    """Jak Twoje HRV reaguje na mocne dni w porównaniu z dniami wolnymi."""
    hard = {a["date"] for a in activities if a["hard"]}
    active = {a["date"] for a in activities if a["sport"] != "walk"}
    after_hard, after_rest = [], []
    for day, value in hrv_series.items():
        previous = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
        if previous in hard:
            after_hard.append(value)
        elif previous not in active:
            after_rest.append(value)
    if len(after_hard) < 4 or len(after_rest) < 4:
        return []
    change = (mean(after_hard) / mean(after_rest) - 1) * 100
    counted = f"({len(after_hard)} nocy po mocnych dniach, {len(after_rest)} po wolnych)"
    if change <= -5:
        return [("Mocne dni zostają w nocy", f"Po mocnym treningu Twoje HRV jest średnio o {number(-change)}% niższe niż po dniu wolnym {counted}. Nie planuj dwóch mocnych dni pod rząd.")]
    return [("Dobrze znosisz mocne dni", f"HRV po mocnym treningu prawie nie spada względem dni wolnych {counted}.")]


def efficiency_insight(activities, today):
    """Tempo lub moc na uderzenie serca w spokojnych sesjach: 28 dni kontra wcześniejsze 8 tygodni."""
    out = []
    for sport, field, factor, title, what in (
        ("run", "speed", 60, "Ekonomia biegu", "metra na uderzenie serca"),
        ("bike", "power", 1, "Moc na tętno", "W na uderzenie serca"),
    ):
        now, before = [], []
        for a in activities:
            if a["sport"] != sport or a["hard"] or a["trail"] or a["minutes"] < 20 or not a["hr"] or not a[field]:
                continue
            ago = days_ago(a["date"], today)
            (now if 0 <= ago <= 28 else before if ago <= 84 else []).append(a[field] * factor / a["hr"])
        if len(now) < 3 or len(before) < 3:
            continue
        change = (median(now) / median(before) - 1) * 100
        if abs(change) < 2:
            verdict = "Bez wyraźnej zmiany."
        elif change > 0:
            verdict = f"O {number(change)}% lepiej: przy tym samym tętnie robisz więcej."
        else:
            verdict = f"O {number(-change)}% gorzej. Może to zmęczenie, upał, wzniesienia albo wiatr."
        out.append((title, f"{verdict} Spokojne sesje: {number(median(now), 2)} {what}, wcześniej {number(median(before), 2)} "
                           f"({len(now)} i {len(before)} treningów)."))
    return out


def monotony_insight(load):
    week = list(load["daily"].values())[-8:-1]
    if sum(week) == 0 or pstdev(week) == 0:
        return []
    value = mean(week) / pstdev(week)
    if value < 2:
        return []
    return [("Monotonny tydzień", "Każdy dzień ma podobne obciążenie. Lepiej działa kontrast: mocne dni mocniej, lekkie naprawdę lekko.")]


def collect(activities, nights, hrv_series, rhr_series, load, today):
    found = (
        trend_insight(hrv_series, today, "Trend HRV", "ms", True, 0.05)
        + trend_insight(rhr_series, today, "Trend tętna spoczynkowego", "ud./min", False, 0.04)
        + sleep_insights(nights, today)
        + response_insight(activities, hrv_series, today)
        + efficiency_insight(activities, today)
        + monotony_insight(load)
    )
    return [{"title": title, "text": text} for title, text in found]


def volume(activities, load, fit, today, target):
    """Godziny treningu wobec celu. Do celu dochodzimy po około 10% tygodniowo."""
    end = date.fromisoformat(today)
    trained = [a for a in activities if a["date"] and a["sport"] != "walk"]
    hours_per_day = Counter()
    for a in trained:
        hours_per_day[a["date"]] += a["minutes"] / 60
    usual = sum(h for d, h in hours_per_day.items() if 0 < days_ago(d, today) <= 28) / 4
    if usual < 0.5 or load["ratio"] is None:
        return None
    done = sum(h for d, h in hours_per_day.items() if 0 <= days_ago(d, today) <= end.weekday())
    low, high = target
    tired = load["ratio"] > 1.3 or (fit is not None and fit["form"] < -30)
    if tired:
        goal, why = min(usual, high), "bez dokładania, bo ostatnie dni były ciężkie"
    elif usual >= low:
        goal, why = min(usual * 1.05, high), "jesteś w swoim celu, pilnuj regeneracji"
    else:
        goal, why = min(max(usual * 1.1, usual + 0.5), low), "około 10% więcej niż Twoja średnia"
    weeks = None
    if usual < low:
        weeks, reach = 0, usual
        while reach < low:
            reach = max(reach * 1.1, reach + 0.5)
            weeks += 1
    return {"usual": usual, "done": done, "goal": goal, "why": why, "low": low, "high": high,
            "left": max(0, goal - done), "days_left": 7 - end.weekday(), "weeks": weeks,
            "history": weekly_hours(hours_per_day, end)}


def weekly_hours(hours_per_day, end):
    monday = end - timedelta(days=end.weekday())
    out = {}
    for n in range(11, -1, -1):
        start = monday - timedelta(weeks=n)
        out[start.isoformat()] = sum(hours_per_day[(start + timedelta(days=i)).isoformat()] for i in range(7))
    return out
