"""Serwer HTTP, odświeżanie w tle i strona."""

import base64
import hmac
import json
import logging
import os
import threading
import time
from datetime import date, datetime, timedelta
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from .comment import Rejected, facts, generate
from .demo import demo_raw
from .garmin import FetchError, fetch_with_key
from .model import SPORT_NAMES, analyze

log = logging.getLogger("poranek")
DAYS = ["poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela"]
MONTHS = ["stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca", "lipca",
          "sierpnia", "września", "października", "listopada", "grudnia"]


class App:
    def __init__(self, env):
        self.key = env.get("GARMIN_PERSONAL_API_KEY", "").strip()
        self.demo = env.get("PORANEK_DEMO") == "1"
        self.password = env.get("PORANEK_PASSWORD", "")
        self.tz = ZoneInfo(env.get("TZ") or "Europe/Warsaw")
        self.data = Path(env.get("PORANEK_DATA", "/data"))
        self.ntfy_url = env.get("NTFY_URL", "").rstrip("/")
        self.ntfy_topic = env.get("NTFY_TOPIC", "")
        self.ntfy_token = env.get("NTFY_TOKEN", "")
        self.ollama_url = env.get("OLLAMA_URL", "").rstrip("/")
        self.ollama_model = env.get("OLLAMA_MODEL", "")
        low, _, high = env.get("PORANEK_WEEKLY_HOURS", "10-12").partition("-")
        self.target = (float(low), float(high or low))
        self.public_url = env.get("PUBLIC_URL", "")
        if not self.demo and not self.key:
            raise SystemExit("Ustaw GARMIN_PERSONAL_API_KEY albo PORANEK_DEMO=1")
        if not self.demo and not self.password:
            raise SystemExit("Ustaw PORANEK_PASSWORD: to dane o zdrowiu")
        self.lock = threading.Lock()
        self.error = None
        self.rate_limited = False
        self.last_try = 0.0
        self.raw = self._read("snapshot.json")
        self.note = self._read("comment.json")
        self.gave_up = None

    def today(self):
        return datetime.now(self.tz).date()

    def summary(self):
        raw = demo_raw(self.today()) if self.demo else self.raw
        if not raw:
            return None
        s = analyze(raw, self.target)
        # Komentarz opisuje konkretną decyzję; po jej zmianie już nie pasuje.
        fits = self.note and self.note["date"] == s["date"] and self.note["headline"] == s["headline"]
        s["comment"] = self.note["text"] if fits else None
        return s

    def write_comment(self):
        """Raz dziennie, w tle. Gdy komputer z modelem śpi, próbujemy przy następnym obiegu."""
        if not (self.ollama_url and self.ollama_model):
            return
        s = self.summary()
        if s is None or s["score"] is None or s["comment"] or s["date"] != self.today().isoformat():
            return
        subject = (s["date"], s["headline"])
        if self.gave_up == subject:
            return
        try:
            text = generate(self.ollama_url, self.ollama_model, facts(s, PARTS))
        except Rejected:
            self.gave_up = subject
            return
        if text:
            self.note = {"date": s["date"], "headline": s["headline"], "text": text}
            self._write("comment.json", json.dumps(self.note, ensure_ascii=False))

    def refresh(self, min_gap=0):
        with self.lock:
            if self.demo or time.monotonic() - self.last_try < min_gap:
                return
            self.last_try = time.monotonic()
            self.rate_limited = False
            try:
                raw = fetch_with_key(self.key, self.data, self.today())
            except FetchError as exc:
                self.error, self.rate_limited = str(exc), exc.rate_limited
                log.warning("Odświeżanie nieudane: %s", exc)
                return
            self.raw, self.error = raw, None
            self._write("snapshot.json", json.dumps(raw))
            log.info("Dane odświeżone")
        self.notify()

    def _read(self, name):
        try:
            return json.loads((self.data / name).read_text("utf-8"))
        except (OSError, ValueError):
            return None

    def _write(self, name, text):
        path = self.data / name
        tmp = path.with_suffix(".tmp")
        tmp.touch(0o600)
        tmp.write_text(text, "utf-8")
        tmp.replace(path)

    def notify(self):
        """Jeden push dziennie, gdy pojawi się dzisiejsza noc."""
        if not (self.ntfy_url and self.ntfy_topic):
            return
        s, marker = self.summary(), self.data / "notified"
        if s["score"] is None or (marker.exists() and marker.read_text() == s["date"]):
            return
        body = {"topic": self.ntfy_topic, "title": f"{s['headline']} ({s['score']}/100)",
                "message": "\n".join([*s["reasons"][:3], *([f"• {s['plan']['title']}, {s['plan']['minutes']} min"] if s["plan"] else []),
                                      *(f"• {o['title']}: {o['detail']}" for o in s["options"][:1 if s["plan"] else 2])])}
        if self.public_url:
            body["click"] = self.public_url
        headers = {"Authorization": f"Bearer {self.ntfy_token}"} if self.ntfy_token else {}
        try:
            requests.post(self.ntfy_url, json=body, headers=headers, timeout=10).raise_for_status()
        except requests.RequestException as exc:
            log.warning("ntfy: %s", type(exc).__name__)
            return
        self._write("notified", s["date"])

    def loop(self):
        due = 0.0
        while True:
            if time.monotonic() >= due:
                due = time.monotonic() + self.refresh_and_wait()
            try:
                self.write_comment()
            except Exception:
                log.exception("Błąd komentarza")
            time.sleep(5 * 60)

    def refresh_and_wait(self):
        """Pobiera dane i zwraca sekundy do następnego pobrania."""
        try:
            self.refresh()
            s = self.summary()
            waiting = s is None or s["date"] != self.today().isoformat() or s["score"] is None
        except Exception:  # pętla ma przeżyć niespodziankę w danych
            log.exception("Błąd odświeżania")
            waiting = False
        morning = 4 <= datetime.now(self.tz).hour < 12
        return 15 * 60 if waiting and morning and not self.rate_limited else 60 * 60


def pl(value, digits=0):
    return f"{value:.{digits}f}".replace(".", ",")


def hours(value):
    minutes = round(value * 60)
    return f"{minutes // 60} h {minutes % 60:02d} min"


def short(day):
    d = date.fromisoformat(day)
    return f"{d.day}.{d.month:02d}"


def chart(title, note, series, today, fmt, bars=False, band=None, ref=None):
    """Mały wykres 28 dni jako SVG z dymkiem i tabelą."""
    end = date.fromisoformat(today)
    days = [(end - timedelta(days=n)).isoformat() for n in range(28, -1, -1)]
    values = [series.get(d) for d in days]
    known = [v for v in values if v is not None]
    if not known:
        return f'<section class="card"><h3>{title}</h3><p class="muted">Brak danych.</p></section>'
    extra = [*(band or ()), *([ref[0]] if ref else [])]
    top, low = max(known + extra), 0 if bars else min(known + extra)
    pad = (top - low) * 0.12 or 1
    top, low = top + pad, low if bars else low - pad
    W, H, L, R, T, B = 340, 150, 34, 8, 10, 22
    step = (W - L - R) / len(days)
    x = lambda i: L + step * (i + 0.5)
    y = lambda v: T + (H - T - B) * (1 - (v - low) / (top - low))
    out = []
    if band:
        out.append(f'<rect class="band" x="{L}" y="{y(band[1]):.1f}" width="{W - L - R}" '
                   f'height="{y(band[0]) - y(band[1]):.1f}"/>')
    ticks = [0, max(known)] if bars else [min(known), max(known)]
    for t in dict.fromkeys(ticks):
        out.append(f'<line class="grid" x1="{L}" x2="{W - R}" y1="{y(t):.1f}" y2="{y(t):.1f}"/>'
                   f'<text x="{L - 5}" y="{y(t) + 3.5:.1f}" text-anchor="end">{pl(t)}</text>')
    if bars:
        for i, v in enumerate(values):
            if v:
                h = y(0) - y(v)
                r = min(3, h)
                out.append(f'<path class="mark" d="M{x(i) - step / 2 + 1:.1f} {y(0):.1f}v{-(h - r):.1f}'
                           f'q0 {-r:.1f} {r:.1f} {-r:.1f}h{step - 2 - 2 * r:.1f}q{r:.1f} 0 {r:.1f} {r:.1f}v{h - r:.1f}z"/>')
    else:
        path, pen = "", "M"
        for i, v in enumerate(values):
            if v is None:
                pen = "M"
                continue
            path += f"{pen}{x(i):.1f} {y(v):.1f}"
            pen = "L"
        out.append(f'<path class="line" d="{path}"/>')
        last = max(i for i, v in enumerate(values) if v is not None)
        out.append(f'<circle class="dot" cx="{x(last):.1f}" cy="{y(values[last]):.1f}" r="4.5"/>')
    if ref:
        out.insert(0, f'<line class="ref" x1="{L}" x2="{W - R}" y1="{y(ref[0]):.1f}" y2="{y(ref[0]):.1f}"/>')
    for i in (0, 14, 28):
        anchor = "start" if i == 0 else "end" if i == 28 else "middle"
        out.append(f'<text x="{x(i):.1f}" y="{H - 5}" text-anchor="{anchor}">{"dziś" if i == 28 else short(days[i])}</text>')
    for i, v in enumerate(values):
        tip = f"{short(days[i])}: {fmt(v) if v is not None else 'brak'}"
        out.append(f'<rect class="hit" x="{L + step * i:.1f}" y="0" width="{step:.1f}" height="{H - B}" data-tip="{tip}"/>')
    rows = "".join(f"<tr><td>{short(d)}</td><td>{fmt(v) if v is not None else '–'}</td></tr>"
                   for d, v in reversed(list(zip(days, values))))
    return (f'<section class="card"><h3>{title}</h3><p class="muted">{note}</p>'
            f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{title}, ostatnie 28 dni">{"".join(out)}</svg>'
            f'<details><summary>Tabela</summary><table>{rows}</table></details></section>')


def fitness_chart(fit):
    """Forma i zmęczenie na jednej osi, do 90 dni."""
    days = sorted(fit["series"])
    pairs = [fit["series"][d] for d in days]
    top = max(max(p) for p in pairs) * 1.1
    W, H, L, R, T, B = 520, 200, 34, 84, 10, 24
    step = (W - L - R) / max(1, len(days) - 1)
    y = lambda v: T + (H - T - B) * (1 - v / top)
    out = [f'<line class="grid" x1="{L}" x2="{W - R}" y1="{y(t):.1f}" y2="{y(t):.1f}"/>'
           f'<text x="{L - 5}" y="{y(t) + 4:.1f}" text-anchor="end">{pl(t)}</text>' for t in (0, round(top / 1.1 / 2), round(top / 1.1))]
    for index, css in ((1, "tired"), (0, "fit")):
        path = "M" + "L".join(f"{L + step * i:.1f} {y(p[index]):.1f}" for i, p in enumerate(pairs))
        out.append(f'<path class="line {css}" d="{path}"/><circle class="dot {css}" cx="{W - R}" cy="{y(pairs[-1][index]):.1f}" r="4.5"/>')
    fit_y, tired_y = y(pairs[-1][0]), y(pairs[-1][1])
    if abs(fit_y - tired_y) < 14:  # etykiety nie mogą na siebie wejść
        middle, sign = (fit_y + tired_y) / 2, 1 if fit_y >= tired_y else -1
        fit_y, tired_y = middle + 7 * sign, middle - 7 * sign
    out.append(f'<text x="{W - R + 9}" y="{fit_y + 4:.1f}">forma {pl(pairs[-1][0])}</text>'
               f'<text x="{W - R + 9}" y="{tired_y + 4:.1f}">zmęcz. {pl(pairs[-1][1])}</text>')
    for i, anchor in ((0, "start"), (len(days) - 1, "end")):
        out.append(f'<text x="{L + step * i:.1f}" y="{H - 5}" text-anchor="{anchor}">{"dziś" if i else short(days[0])}</text>')
    for i, (d, p) in enumerate(zip(days, pairs)):
        out.append(f'<rect class="hit" x="{L + step * (i - .5):.1f}" y="0" width="{step:.1f}" height="{H - B}" '
                   f'data-tip="{short(d)}: forma {pl(p[0])}, zmęczenie {pl(p[1])}"/>')
    rows = "".join(f"<tr><td>{short(d)}</td><td>{pl(p[0])} / {pl(p[1])}</td></tr>" for d, p in reversed(list(zip(days, pairs))[::-7][::-1]))
    return (f'<p class="legend"><span><i class="key fit"></i>forma, średnia z 42 dni</span><span><i class="key tired"></i>zmęczenie, średnia z 7 dni</span></p>'
            f'<svg class="wide" viewBox="0 0 {W} {H}" role="img" aria-label="Forma i zmęczenie">{"".join(out)}</svg>'
            f'<details><summary>Tabela</summary><table><tr><td>Dzień</td><td>forma / zmęczenie</td></tr>{rows}</table></details>')


def plan_card(p):
    load = f'<p class="muted">Spodziewane obciążenie: około {pl(p["load"])}</p>' if p["load"] else ""
    return (f'<div class="card plan"><h3>{escape(p["title"])}, {p["minutes"]} min</h3><ol>'
            + "".join(f"<li>{escape(x)}</li>" for x in p["steps"])
            + f'</ol><p><b>Dlaczego:</b> {escape(" ".join(p["why"]))}</p>{load}</div>')


def drivers_card(rows):
    body = "".join(
        f'<tr><td>{PARTS[r["key"]]}</td><td class="bar"><i style="width:{r["max"] * 2.6:.0f}px"><b style="width:{clip_pct(r["score"])}%"></b></i></td>'
        f'<td>{pl(r["max"] - r["lost"])} z {pl(r["max"])}</td></tr>' for r in rows)
    return f'<div class="card"><table>{body}</table><p class="muted">Długość paska to waga składnika, wypełnienie to zdobyte punkty.</p></div>'


def clip_pct(value):
    return round(max(0, min(100, value)))


def intensity_card(split):
    names = ("spokojnie (strefy 1–2)", "środek (strefa 3)", "mocno (strefy 4–5)")
    bar = "".join(f'<i class="s{n}" style="flex:{v:.1f}" data-tip="{names[n]}: {pl(v)}%"></i>' for n, v in enumerate(split["share"]) if v >= 0.5)
    legend = "".join(f'<span><i class="key s{n}"></i>{names[n]} <b>{pl(v)}%</b></span>' for n, v in enumerate(split["share"]))
    skipped = f' {split["skipped"]} bez tętna pominięto.' if split["skipped"] else ""
    return (f'<div class="card"><div class="stack">{bar}</div><p class="legend">{legend}</p><p>{split["text"]}</p>'
            f'<p class="muted">Czas w strefach z {split["sessions"]} treningów, 28 dni.{skipped}</p></div>')


def volume_card(v):
    today = v.get("today")
    if today is None:
        room = ""
    elif today < 20:
        room = "<p>Na dziś bez dodatkowych minut.</p>"
    else:
        room = f"<p>Dziś zmieścisz łącznie do około <b>{today} min</b> spokojnie.</p>"
    path = (f'<p class="muted">Przy około 10% więcej tygodniowo dojdziesz do {pl(v["low"])} h za mniej więcej {v["weeks"]} tyg.</p>' if v["weeks"] else "")
    return (f'<div class="tiles three">{tile("Od poniedziałku", hours(v["done"]), "bez spacerów")}'
            f'{tile("Rozsądnie w tym tygodniu", hours(v["goal"]), v["why"])}'
            f'{tile("Twoja średnia", hours(v["usual"]), f"cel to {pl(v['low'])}–{pl(v['high'])} h")}</div>'
            f'<div class="card" style="margin-top:10px"><p>Zostało {hours(v["left"])} na {v["days_left"]} '
            f'{"dzień" if v["days_left"] == 1 else "dni"}, licząc dzisiejszy.</p>{room}{path}</div>')


def tile(label, value, note, state=""):
    icon = {"good": "✓ ", "warn": "! "}.get(state, "")
    return (f'<div class="tile"><span class="muted">{label}</span><strong>{value}</strong>'
            f'<span class="note {state}">{icon}{note}</span></div>')


def tiles(s):
    sleep, hrv, rhr = s["sleep"], s["hrv"], s["rhr"]
    out = []
    if sleep["hours"]:
        note = f"ocena {sleep['score']}/100" if sleep["score"] is not None else "bez oceny"
        state = "" if sleep["score"] is None else "good" if sleep["score"] >= 80 else "warn" if sleep["score"] < 60 else ""
        out.append(tile("Sen", hours(sleep["hours"]), note, state))
    else:
        out.append(tile("Sen", "–", "brak dzisiejszej nocy"))
    if hrv["value"]:
        norm = f"norma {pl(hrv['low'])}–{pl(hrv['high'])}" if hrv["low"] else "norma jeszcze nieznana"
        out.append(tile("HRV", f"{hrv['value']} ms", norm, "" if hrv["score"] is None else "warn" if hrv["below"] else "good"))
    else:
        out.append(tile("HRV", "–", "brak odczytu"))
    if rhr["value"]:
        diff = rhr["diff"]
        note = "norma jeszcze nieznana" if diff is None else "jak zwykle" if abs(diff) < 1 else f"{pl(abs(diff))} {'powyżej' if diff > 0 else 'poniżej'} zwykłego"
        out.append(tile("Tętno spoczynkowe", f"{rhr['value']}", note, "" if diff is None else "warn" if diff >= 4 else "good"))
    else:
        out.append(tile("Tętno spoczynkowe", "–", "brak odczytu"))
    b = s["battery"]
    out.append(tile("Body Battery", "–" if b is None else str(b), "po przebudzeniu", "" if b is None else "good" if b >= 70 else "warn" if b < 50 else ""))
    return "".join(out)


CSS = """
:root{color-scheme:light;--bg:#f5f5f3;--card:#fff;--ink:#191919;--muted:#666;--line:#e4e4e1;--blue:#257de0;--orange:#f47230;--s0:#84b9f3;--s1:#338ced;--s2:#1757ac;--good:#00700f;--warn:#a34400}
@media(prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#111;--card:#191919;--ink:#efefef;--muted:#9c9c9c;--line:#303030;--blue:#338ced;--orange:#e76624;--s0:#9dc8f7;--s1:#338ced;--s2:#1757ac;--good:#4cc55c;--warn:#f39a63}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,sans-serif}
main{max-width:820px;margin:auto;padding:20px 16px 48px}h1{font-size:2rem;line-height:1.15;margin:.1em 0 .3em;text-wrap:balance}
h2{font-size:1.1rem;margin:28px 0 10px}h3{font-size:1rem;margin:0}p{margin:.2em 0}.muted{color:var(--muted);font-size:.875rem}
.card,.tile{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px}
.hero{display:grid;grid-template-columns:1fr auto;gap:16px;align-items:start}.score{text-align:right;font-variant-numeric:tabular-nums}
.score b{font-size:3rem;line-height:1;display:block}.hero ul{margin:.4em 0 0;padding-left:1.2em}
.options{display:grid;gap:10px}.options .card{padding:12px 16px}
.tiles{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}.tile{display:flex;flex-direction:column;padding:12px 14px}
.tile strong{font-size:1.35rem;font-variant-numeric:tabular-nums}.note{font-size:.875rem;color:var(--muted)}.legend{font-size:.875rem;color:var(--muted);display:flex;flex-wrap:wrap;gap:4px 16px;align-items:center}.legend b{color:var(--ink)}
.key{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px}.line.tired{stroke:var(--orange)}.dot.tired,.key.tired{fill:var(--orange);background:var(--orange)}.key.fit{background:var(--blue)}
.stack{display:flex;gap:2px;height:22px;margin-bottom:10px}.stack i:first-child{border-radius:4px 0 0 4px}.stack i:last-child{border-radius:0 4px 4px 0}
.s0{background:var(--s0)}.s1{background:var(--s1)}.s2{background:var(--s2)}
.bar{width:45%}.bar i{display:block;background:var(--line);border-radius:4px;height:10px;max-width:100%}.bar b{display:block;height:10px;background:var(--blue);border-radius:4px}
.plan ol{margin:.5em 0;padding-left:1.3em}.coach{border-left:3px solid var(--blue);padding:2px 0 2px 14px;margin:18px 0}svg.wide text{font-size:10.5px}
.three{grid-template-columns:repeat(3,1fr)!important}.stackcards{display:grid;gap:10px}
.good{color:var(--good)}.warn{color:var(--warn)}
.charts{display:grid;grid-template-columns:repeat(2,1fr);gap:10px}svg{width:100%;display:block;margin-top:8px}
svg text{font-size:10.5px;fill:var(--muted)}.grid{stroke:var(--line)}.mark{fill:var(--blue)}.line{fill:none;stroke:var(--blue);stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
.dot{fill:var(--blue);stroke:var(--card);stroke-width:2}.band{fill:var(--blue);opacity:.1}.ref{stroke:var(--muted);stroke-width:1.5;stroke-dasharray:6 4}
.hit{fill:transparent}.hit:hover{fill:var(--ink);opacity:.07}
details{margin-top:6px;font-size:.875rem}summary{cursor:pointer;color:var(--muted)}table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
td{padding:4px 0;border-bottom:1px solid var(--line)}td:last-child{text-align:right;white-space:nowrap}
.banner{border:1px solid var(--warn);border-radius:10px;padding:10px 14px;margin-bottom:14px}
#tip{position:fixed;pointer-events:none;background:var(--ink);color:var(--bg);padding:4px 8px;border-radius:6px;font-size:.8rem;display:none}
footer{margin-top:28px}button{font:inherit;padding:8px 14px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--ink);cursor:pointer}
@media(max-width:620px){.tiles{grid-template-columns:repeat(2,1fr)}.charts{grid-template-columns:1fr}h1{font-size:1.6rem}.three{grid-template-columns:1fr!important}svg.wide text{font-size:15px}}
"""
JS = """
const t=document.getElementById('tip');
document.addEventListener('pointermove',e=>{const d=e.target.dataset?.tip;if(!d){t.style.display='none';return}
t.textContent=d;t.style.display='block';t.style.left=Math.min(e.clientX+12,innerWidth-t.offsetWidth-8)+'px';t.style.top=(e.clientY-34)+'px'});
"""
PARTS = {"hrv": "HRV", "sleep": "sen", "rhr": "tętno spoczynkowe", "battery": "Body Battery",
         "load": "ostatnie treningi"}
METHOD = """<details class="card"><summary>Jak to liczę</summary>
<p><b>Gotowość</b> to średnia ważona: HRV 30%, sen 25%, tętno spoczynkowe, Body Battery i ostatnie treningi po 15%. HRV i tętno porównuję z Twoją normą.</p>
<p><b>Ograniczenia</b> mogą tylko obniżyć poziom dnia: mocny trening wczoraj, sen poniżej 5 godzin, tydzień cięższy o ponad 30% niż zwykle, 6 dni z rzędu, niskie HRV razem z wysokim tętnem.</p>
<p><b>Forma i zmęczenie</b> to średnie wykładnicze obciążenia z 42 i 7 dni. Świeżość to różnica między nimi jako procent formy.</p>
<p><b>Trening</b> wybieram według poziomu dnia, czasu od ostatniej mocnej i długiej sesji, rozkładu intensywności i tego, ile obciążenia zmieści się w tygodniu.</p>
<p>Wagi i progi są dobrane ręcznie na podstawie popularnych zasad treningu. Komentarz, jeśli jest, pisze lokalny model na podstawie tych wyliczeń; nie zmienia decyzji.</p></details>"""
LABELS = {"sleep": "sen", "hrv": "HRV", "days": "tętno spoczynkowe", "today": "Body Battery",
          "vo2max": "VO₂max", "zones": "strefy tętna", "activities": "treningi"}


def page(app, nonce=""):
    s = app.summary()
    banners = []
    if app.error:
        banners.append(app.error + ".")
    if s and s["demo"]:
        banners.append("Dane przykładowe, zmyślone. To nie są Twoje wyniki.")
    if s and s["date"] != app.today().isoformat():
        banners.append(f"To podsumowanie z {short(s['date'])}, dzisiejszego jeszcze nie ma.")
    if s and s["errors"]:
        banners.append("Garmin nie oddał: " + ", ".join(LABELS[k] for k in s["errors"]) + ".")
    top = "".join(f'<div class="banner">{escape(b)}</div>' for b in banners)
    body = content(s, app.tz) if s else "<h1>Pobieram pierwsze dane</h1><p>Odśwież stronę za chwilę.</p>"
    return (f'<!doctype html><html lang="pl"><head><meta charset="utf-8"><title>Poranek</title>'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><style>{CSS}</style></head>'
            f'<body><main>{top}{body}</main><div id="tip"></div><script nonce="{nonce}">{JS}</script></body></html>')


def content(s, tz):
    d = date.fromisoformat(s["date"])
    load, hrv, rhr = s["load"], s["hrv"], s["rhr"]
    fetched = datetime.fromisoformat(s["fetched_at"]).astimezone(tz)
    score = f'<div class="score"><b>{s["score"]}</b><span class="muted">gotowość / 100</span></div>' if s["score"] is not None else ""
    reasons = "".join(f"<li>{escape(r)}</li>" for r in s["reasons"])
    options = "".join(f'<div class="card"><h3>{escape(o["title"])}</h3><p>{escape(o["detail"])}</p></div>' for o in s["options"])
    ratio = f"{pl(load['ratio'] * 100)}% zwykłego tygodnia" if load["ratio"] is not None else "brak porównania"
    vo2 = s["vo2max"]
    vo2_note = "" if not vo2 else "bez zmian przez 4 tyg." if abs(vo2["change"]) < 0.1 else f"{'+' if vo2['change'] > 0 else '−'}{pl(abs(vo2['change']), 1)} przez 4 tyg."
    form = (tile("Ostatnie 7 dni", pl(load["acute"]), ratio)
            + tile("Zwykły tydzień", pl(load["chronic"]), "średnia z 4 tygodni")
            + tile("Dni z rzędu", str(load["streak"]), "z treningiem, do wczoraj")
            + tile("VO₂max", pl(vo2["value"], 1) if vo2 else "–", vo2_note or "brak odczytu"))
    recent = "".join(
        f'<tr><td>{short(a["date"])} · {escape(a["name"])}<br><span class="muted">{SPORT_NAMES[a["sport"]]}, {pl(a["minutes"])} min</span></td>'
        f'<td>{pl(a["load"])}{"*" if a["estimated"] else ""}</td></tr>' for a in s["recent"])
    footnote = '<p class="muted">* Garmin nie podał obciążenia (częste przy Zwifcie), więc szacuję je z tętna, mocy albo czasu.</p>' if s["estimated_load"] else ""
    band = (hrv["low"], hrv["high"]) if hrv["low"] else None
    ref = (rhr["norm"], "") if rhr["norm"] else None
    charts = (
        chart("Obciążenie", "suma na dzień", load["daily"], s["date"], lambda v: pl(v), bars=True)
        + chart("HRV w nocy", "ms, tło to Twoja norma" if band else "ms", hrv["series"], s["date"], lambda v: f"{pl(v)} ms", band=band)
        + chart("Tętno spoczynkowe", f"ud./min, linia przerywana to Twoja norma ({pl(rhr['norm'])})" if ref else "ud./min", rhr["series"], s["date"], lambda v: pl(v), ref=ref)
        + chart("Sen", "godziny", s["sleep"]["series"], s["date"], hours, bars=True))
    fit, split, volume = s["fitness"], s["intensity"], s["volume"]
    main = plan_card(s["plan"]) if s["plan"] else ""
    coach = f'<p class="coach">{escape(s["comment"])}<br><span class="muted">komentarz lokalnego modelu</span></p>' if s.get("comment") else ""
    if fit:
        trend = "" if fit["trend"] is None else f" Forma przez 4 tygodnie: {'+' if fit['trend'] >= 0 else '−'}{pl(abs(fit['trend']))}%."
        form_block = (f'<h2>Forma: {fit["label"].lower()}</h2><div class="card"><p>{fit["text"]}{trend}</p>'
                      f'<p class="muted">Świeżość {pl(fit["form"]).replace("-", "−")}% formy.</p>{fitness_chart(fit)}</div>')
    else:
        form_block = ""
    found = "".join(f'<div class="card"><h3>{escape(i["title"])}</h3><p>{escape(i["text"])}</p></div>' for i in s["insights"])
    return f"""
<p class="muted">{DAYS[d.weekday()].capitalize()}, {d.day} {MONTHS[d.month - 1]}</p>
<div class="hero"><div><h1>{s["headline"]}</h1><ul>{reasons}</ul></div>{score}</div>
{coach}
{f'<h2>Co możesz dziś robić</h2><div class="options">{main}{options}</div>' if main or options else ""}
{f'<h2>Godziny w tym tygodniu</h2>{volume_card(volume)}' if volume else ""}
{f'<h2>Skąd {s["score"]} punktów</h2>{drivers_card(s["drivers"])}' if s["drivers"] else ""}
{f'<h2>Co widać w Twoich danych</h2><div class="stackcards">{found}</div>' if found else ""}
{form_block}
{f'<h2>Jak intensywnie trenujesz</h2>{intensity_card(split)}' if split else ""}
<h2>Zdrowie</h2><div class="tiles">{tiles(s)}</div>
<h2>Wytrenowanie: {load["state"].lower()}</h2><p class="muted">{load["state_text"]}</p><div class="tiles" style="margin-top:10px">{form}</div>
<h2>Ostatnie 4 tygodnie</h2><div class="charts">{charts}</div>
<h2>Ostatnie treningi</h2><div class="card"><table>{recent or '<tr><td>Brak treningów.</td></tr>'}</table></div>{footnote}
<h2>Metoda</h2>{METHOD}
<footer><form method="post" action="refresh"><button>Odśwież z Garmina</button></form>
<p class="muted">Dane z {fetched:%H:%M}. Gotowość to własne wyliczenie, nie Training Readiness Garmina i nie porada medyczna.</p></footer>"""


def handler_for(app):
    class Handler(BaseHTTPRequestHandler):
        server_version = "poranek"
        sys_version = ""

        def allowed(self):
            if not app.password:
                return True
            scheme, _, value = self.headers.get("Authorization", "").partition(" ")
            try:
                given = base64.b64decode(value).partition(b":")[2]
            except ValueError:
                given = b""
            return scheme.lower() == "basic" and hmac.compare_digest(given, app.password.encode())

        def reply(self, status, body="", kind="text/plain", headers=()):
            data = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for name, value in headers:
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def guard(self):
            if self.allowed():
                return True
            self.reply(401, "Podaj hasło", headers=[("WWW-Authenticate", 'Basic realm="Poranek", charset="UTF-8"')])
            return False

        def do_GET(self):
            if self.path == "/healthz":
                return self.reply(200, "ok")
            if not self.guard():
                return
            if self.path == "/":
                nonce = base64.b64encode(os.urandom(16)).decode()
                policy = (f"default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-{nonce}'; "
                          "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
                return self.reply(200, page(app, nonce), "text/html", [("Content-Security-Policy", policy)])
            if self.path == "/api/today":
                return self.reply(200, json.dumps(app.summary(), ensure_ascii=False), "application/json")
            self.reply(404, "Nie ma takiej strony")

        def do_POST(self):
            if not self.guard():
                return
            if self.path != "/refresh":
                return self.reply(404, "Nie ma takiej strony")
            app.refresh(min_gap=120)
            self.reply(303, headers=[("Location", "/")])

        def log_message(self, fmt, *args):
            if self.path != "/healthz":
                log.info(fmt, *args)

    return Handler


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    app = App(os.environ)
    if not app.demo:
        threading.Thread(target=app.loop, daemon=True).start()
    port = int(os.environ.get("PORT", "8080"))
    log.info("Słucham na :%s%s", port, " (dane przykładowe)" if app.demo else "")
    ThreadingHTTPServer(("", port), handler_for(app)).serve_forever()
