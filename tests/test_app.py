"""Cała droga: udawany serwer Garmina -> prawdziwy klient -> strona."""

import base64
import json
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen

import pytest

from poranek import web
from poranek.demo import demo_raw

ROUTES = {
    "/sleep-service/sleep/dailySleepSummariesByDate": "sleep", "/hrv-service/hrv/daily/": "hrv",
    "/usersummary-service/v2/dailysummaries": "days", "/usersummary-service/usersummary/daily": "today",
    "/metrics-service/": "vo2max", "/biometric-service/": "zones", "/activitylist-service/": "activities",
}


def serve(handler):
    server = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


@pytest.fixture
def garmin(monkeypatch):
    state = {"fail": {}, "calls": []}
    data = demo_raw(date(2026, 12, 30))
    data["activities"] *= 5  # ponad 100 wpisów, żeby sprawdzić stronicowanie

    class Fake(BaseHTTPRequestHandler):
        def send(self, status, body=b""):
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if self.headers["Authorization"] != "ApiKey dobry":
                return self.send(401)
            claim = base64.urlsafe_b64encode(b'{"exp": 4000000000}').decode()
            self.send(200, f"a.{claim}.b".encode())

        def do_GET(self):
            url = urlparse(self.path)
            name = next(v for k, v in ROUTES.items() if url.path.startswith(k))
            state["calls"].append(name)
            if name in state["fail"]:
                return self.send(state["fail"][name])
            body = data[name]
            if name == "activities":
                q = parse_qs(url.query)
                start = int(q["start"][0])
                body = body[start:start + int(q["limit"][0])]
            self.send(200, json.dumps(body).encode())

        def log_message(self, *args):
            pass

    server, address = serve(Fake)
    monkeypatch.setenv("GARMIN_PERSONAL_API_BASE_URL", address)
    monkeypatch.setattr(web.App, "today", lambda self: date(2026, 12, 30))
    yield state
    server.shutdown()


def make(tmp_path, key="dobry", **env):
    return web.App({"GARMIN_PERSONAL_API_KEY": key, "PORANEK_PASSWORD": "tajne", "PORANEK_DATA": str(tmp_path)} | env)


def test_fetch_and_page(garmin, tmp_path):
    app = make(tmp_path)
    app.refresh()
    assert app.error is None and len(app.raw["activities"]) == 120
    assert "Co możesz dziś robić" in web.page(app)
    assert (tmp_path / "snapshot.json").stat().st_mode & 0o077 == 0
    assert make(tmp_path).summary()["score"] == app.summary()["score"]  # przeżywa restart


def test_one_endpoint_down(garmin, tmp_path):
    garmin["fail"]["hrv"] = 500
    app = make(tmp_path)
    app.refresh()
    assert app.summary()["score"] is not None and "Garmin nie oddał: HRV" in web.page(app)


def test_rate_limit_keeps_old_data(garmin, tmp_path):
    app = make(tmp_path)
    app.refresh()
    garmin["fail"]["sleep"] = 429
    app.refresh()
    assert app.rate_limited and app.summary()["score"] is not None


def test_bad_key(garmin, tmp_path):
    app = make(tmp_path, key="zly")
    app.refresh()
    assert "wygeneruj nowy" in app.error and "Pobieram" in web.page(app)


def test_password_and_escaping(garmin, tmp_path):
    app = make(tmp_path)
    app.refresh()
    app.raw["activities"] = [{"activityName": "<script>x</script>", "startTimeLocal": "2026-12-29 08:00:00", "duration": 600}]
    server, address = serve(web.handler_for(app))
    assert urlopen(address + "/healthz").read() == b"ok"
    for header in ({}, {"Authorization": "Basic " + base64.b64encode(b"x:zle").decode()}, {"Authorization": "Basic !"}):
        with pytest.raises(HTTPError) as err:
            urlopen(Request(address + "/api/today", headers=header))
        assert err.value.code == 401
    good = {"Authorization": "Basic " + base64.b64encode(b"ja:tajne").decode()}
    html = urlopen(Request(address + "/", headers=good)).read().decode()
    assert "<script>x" not in html and "&lt;script&gt;x" in html
    server.shutdown()


def test_push_once_a_day(garmin, tmp_path, monkeypatch):
    sent = []

    class Ok:
        def raise_for_status(self):
            pass

    monkeypatch.setattr(web.requests, "post", lambda url, **kw: sent.append(kw["json"]) or Ok())
    app = make(tmp_path, NTFY_URL="http://ntfy", NTFY_TOPIC="t")
    app.refresh()
    app.refresh()
    assert len(sent) == 1 and "/100" in sent[0]["title"]


def test_refuses_to_start_without_password(tmp_path):
    with pytest.raises(SystemExit):
        web.App({"GARMIN_PERSONAL_API_KEY": "x", "PORANEK_DATA": str(tmp_path)})
