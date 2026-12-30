"""Komentarz trenera z lokalnego modelu (Ollama). Opcjonalny.

Reguły decydują o poziomie dnia i treningu; model tylko opisuje gotowe fakty.
Każda liczba w odpowiedzi musi być w faktach, inaczej odpowiedź odrzucamy.
"""

import logging
import re

import requests

log = logging.getLogger(__name__)

SYSTEM = """Jesteś trenerem wytrzymałościowym. Piszesz po polsku, na „ty”, prosto i konkretnie.
Dostajesz FAKTY o jednym dniu. Decyzja o treningu już zapadła i jej nie zmieniasz.
Napisz jeden akapit, 3 do 5 zdań: co jest dziś najważniejsze, z czego to wynika i na co uważać na treningu.
Połącz fakty ze sobą, zamiast je wyliczać. Użyj najwyżej trzech liczb i tylko takich, które są w faktach.
Nie stawiaj diagnoz, nie dodawaj innych ćwiczeń ani rad spoza faktów. Bez nagłówków, list i emoji."""


def facts(s, names):
    lines = [f"Decyzja: {s['headline']}. Gotowość {s['score']} na 100."]
    lines += [f"Powód: {r}" for r in s["reasons"]]
    if s["plan"]:
        p = s["plan"]
        lines.append(f"Trening: {p['title']}, {p['minutes']} min. Przebieg: {'; '.join(p['steps'])}.")
        lines += [f"Dlaczego ten trening: {w}" for w in p["why"]]
    else:
        lines += [f"Propozycja: {o['title']}, {o['detail'].rstrip('.')}." for o in s["options"][:2]]
    # Tylko to, co coś dziś zmienia. Neutralne fakty małe modele wplatają na siłę.
    if s["drivers"] and s["drivers"][0]["lost"] >= 6:
        lines.append(f"Najbardziej obniża dziś wynik: {names[s['drivers'][0]['key']]}.")
    if s["fitness"] and s["fitness"]["label"] != "Równowaga":
        lines.append(f"Forma: {s['fitness']['label']}. {s['fitness']['text']}")
    if s["load"]["state"] != "Trzymasz rytm":
        lines.append(f"Tydzień: {s['load']['state']}. {s['load']['state_text']}")
    kept = [i for i in s["insights"] if s["plan"] or i["title"] == "Dług snu" or i["title"].startswith("Trend")]
    lines += [f"{i['title']}: {i['text']}" for i in kept[:2]]
    return "\n".join(lines)


def numbers(text):
    return {n.replace(",", ".") for n in re.findall(r"\d+(?:[.,]\d+)?", text)}


def problem(text, source):
    """Powód odrzucenia odpowiedzi albo None."""
    if not 80 <= len(text) <= 900:
        return "zła długość"
    extra = numbers(text) - numbers(source)
    if extra:
        return "liczby spoza faktów: " + ", ".join(sorted(extra))
    if re.search(r"[\u0400-\u04ff\u3040-\u30ff\u4e00-\u9fff]", text):
        return "obcy alfabet"
    if re.search(r"^\s*([-*#•]|\d+\.)\s", text, re.M):
        return "lista zamiast akapitu"
    return None


class Rejected(Exception):
    """Model odpowiedział, ale nie na temat. Nie ma sensu męczyć go cały dzień."""


def generate(url, model, source, timeout=900):
    """Akapit albo None, gdy komputer z modelem jest wyłączony."""
    for attempt in range(2):
        try:
            answer = requests.post(f"{url}/api/chat", timeout=(10, timeout), json={
                "model": model, "stream": False, "think": False, "keep_alive": 0,
                "messages": [{"role": "system", "content": SYSTEM},
                             {"role": "user", "content": f"FAKTY\n{source}"}],
                "options": {"temperature": 0.3, "seed": attempt, "num_ctx": 4096, "num_predict": 400},
            })
            answer.raise_for_status()
            text = answer.json()["message"]["content"].strip()
        except (requests.RequestException, ValueError, KeyError) as exc:
            log.warning("Ollama: %s", type(exc).__name__)
            return None
        text = re.sub(r"\*\*|__", "", text)
        why = problem(text, source)
        if not why:
            return text
        log.warning("Komentarz odrzucony (%s)", why)
    raise Rejected
