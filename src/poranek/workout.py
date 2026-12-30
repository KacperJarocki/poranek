"""Jeden konkretny trening na dziś: rodzaj, rozpiska, tętno i powód."""

from collections import Counter
from statistics import median

from .insights import ENDURANCE, days_ago

EASY, MODERATE, HARD = 1, 2, 3


def pulse(zones, sport, low_zone, high_zone=None):
    """Zakres tętna od dołu jednej strefy do góry drugiej."""
    table = {z.get("sport"): z for z in zones or []}
    zone = table.get({"run": "RUNNING", "bike": "CYCLING", "swim": "SWIMMING"}[sport]) or table.get("DEFAULT") or {}
    low = zone.get(f"zone{low_zone}Floor")
    high = zone.get(f"zone{(high_zone or low_zone) + 1}Floor")
    if not low or not high:
        return ""
    return f"{low}–{high - 1} ud./min"


def steps_for(kind, minutes, zones, sport):
    def at(text, *z):
        found = pulse(zones, sport, *z)
        return f"{text}, {found}" if found else text

    if kind == "intervals":
        return ["15 min rozgrzewki, spokojnie",
                at("4 × 4 min mocno, ale równo", 4),
                "między nimi 3 min bardzo lekko",
                "10 min schłodzenia"]
    if kind == "tempo":
        return ["15 min rozgrzewki, spokojnie",
                at("2 × 12 min żywym, kontrolowanym tempem", 3),
                "między nimi 4 min lekko",
                "10 min schłodzenia"]
    if kind == "long":
        return [at(f"{minutes} min równo i spokojnie", 2), "ostatnie 10 min możesz minimalnie przyspieszyć"]
    return [at(f"{minutes} min swobodnie, tak żeby dało się rozmawiać", 2)]


def plan(level, activities, zones, today, room, split, names):
    """Zwraca trening albo None (dzień wolny lub brak sportów wytrzymałościowych)."""
    recent = [a for a in activities if a["date"] and 0 <= days_ago(a["date"], today) <= 28]
    counts = Counter(a["sport"] for a in recent if a["sport"] in ENDURANCE)
    if level < EASY or not counts:
        return None
    sport = counts.most_common(1)[0][0]
    mine = [a for a in recent if a["sport"] == sport]
    usual, longest = median(a["minutes"] for a in mine), max(a["minutes"] for a in mine)
    long_from = max(60, usual * 1.25)
    since_hard = min((days_ago(a["date"], today) for a in recent if a["hard"]), default=None)
    since_long = min((days_ago(a["date"], today) for a in recent
                      if a["sport"] in ENDURANCE and a["minutes"] >= long_from), default=None)
    grey = split and split["share"][1] > 35

    why = []
    if level == HARD and (since_hard is None or since_hard >= 3):
        kind = "intervals"
        why.append("W ostatnich 4 tygodniach nie było mocnego treningu, a dziś masz na niego świeżość." if since_hard is None
                   else f"Ostatni mocny trening był {since_hard} dni temu, a dziś masz świeżość na kolejny.")
    elif level >= MODERATE and (since_long is None or since_long >= 7):
        kind = "long"
        why.append("Od co najmniej tygodnia nie było dłuższej, spokojnej sesji.")
    elif level >= MODERATE and not grey:
        kind = "tempo"
        why.append("Mocny i długi trening są niedawno za Tobą, więc dziś pasuje żywsze tempo bez zajeżdżania.")
    else:
        kind = "easy"
        why.append("Dziś celem jest regeneracja w ruchu, nie bodziec." if level == EASY
                   else "Ostatnio dużo czasu spędzasz w środkowej intensywności, więc dziś lepiej naprawdę spokojnie.")

    minutes = {
        "intervals": 50, "tempo": 53,
        # Długo, ale najwyżej 10% ponad najdłuższą sesję z 4 tygodni.
        "long": round(min(max(60, usual * 1.3), max(longest * 1.1, usual)) / 5) * 5,
        "easy": max(20, round(usual * (0.75 if level == EASY else 1) / 5) * 5),
    }[kind]

    def rate(hard):
        same = [a["load"] / a["minutes"] for a in mine if a["minutes"] >= 15 and a["hard"] == hard]
        return median(same) if same else None

    per_minute = (rate(True) or (rate(False) or 0) * 1.4) if kind == "intervals" else rate(False)
    if per_minute and room is not None and per_minute * minutes > room:
        soft = rate(False) or per_minute
        kind = "easy"
        minutes = max(20, min(minutes, int(room / soft / 5) * 5))
        per_minute = soft
        why = ["Tydzień jest już blisko górnej granicy, więc dziś krótko i lekko zamiast mocniejszej sesji."]
    title = {"intervals": "interwały", "tempo": "tempo", "long": "dłuższa sesja", "easy": "spokojnie"}[kind]
    return {
        "sport": sport, "kind": kind, "title": f"{names[sport]}: {title}", "minutes": minutes,
        "steps": steps_for(kind, minutes, zones, sport), "why": why,
        "load": per_minute * minutes if per_minute else None,
    }
