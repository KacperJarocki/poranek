"""Pobieranie danych z Garmin Connect Personal API (tylko odczyt)."""

import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from garmin_personal_api import GarminPersonalApiClient, PersonalApiAuthenticator
from garmin_personal_api.errors import GarminPersonalApiError, HttpError
from requests import RequestException

log = logging.getLogger(__name__)

HISTORY_DAYS = 28  # pełne dni przed dzisiejszym; sen pozwala na max 31 dni w zapytaniu
ACTIVITY_DAYS = 180  # forma to średnia z 42 dni, a jej początek potrzebuje rozbiegu
PAGE = 100


class FetchError(Exception):
    """Całe pobranie się nie udało; stary odczyt zostaje."""

    def __init__(self, message, rate_limited=False):
        super().__init__(message)
        self.rate_limited = rate_limited


def _activities(client, start, end):
    found = []
    while True:
        page = client.get(
            "/activitylist-service/activities/search/activities",
            params={
                "start": len(found),
                "limit": PAGE,
                "startDate": start.isoformat(),
                "endDate": end.isoformat(),
                "excludeChildren": "true",  # inaczej triathlon liczy się podwójnie
            },
        ) or []
        found += page
        if len(page) < PAGE:
            return found


def fetch(client, today: date) -> dict:
    """Zwraca surowe odpowiedzi API. Brak jednej z nich nie psuje reszty."""
    start = today - timedelta(days=HISTORY_DAYS)
    calls = {
        "sleep": lambda: client.get_daily_sleep_summaries(start, today),
        "hrv": lambda: client.get_daily_hrv_summaries(start, today),
        "days": lambda: client.get_daily_summaries(start, today),
        "today": lambda: client.get(
            "/usersummary-service/usersummary/daily",
            params={"calendarDate": today.isoformat()},
        ),
        "vo2max": lambda: client.get_daily_vo2_max(start, today),
        "zones": client.get_heart_rate_zones,
        "activities": lambda: _activities(client, today - timedelta(days=ACTIVITY_DAYS), today),
    }
    raw = {
        "date": today.isoformat(),
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "errors": {},
    }
    for name, call in calls.items():
        try:
            raw[name] = call()
        except HttpError as exc:
            if exc.status_code in (401, 429):
                raise
            log.warning("Garmin: %s -> HTTP %s", name, exc.status_code)
            raw[name], raw["errors"][name] = None, f"HTTP {exc.status_code}"
        except (RequestException, ValueError) as exc:
            log.warning("Garmin: %s -> %s", name, type(exc).__name__)
            raw[name], raw["errors"][name] = None, "brak odpowiedzi"
    if len(raw["errors"]) == len(calls):
        raise FetchError("Garmin nie odpowiada")
    return raw


def fetch_with_key(api_key: str, data_dir: Path, today: date) -> dict:
    try:
        with PersonalApiAuthenticator(bearer_token_cache_file=data_dir / "token.json") as auth:
            token = auth.obtain_token(api_key)
            with GarminPersonalApiClient(token.access_token) as client:
                try:
                    return fetch(client, today)
                except HttpError as exc:
                    if exc.status_code != 401:
                        raise
                    # Token mógł zostać unieważniony przed czasem: jedna próba z nowym.
                    token = auth.obtain_token(api_key, force_refresh=True)
                    client.update_bearer_token(token.access_token)
                    return fetch(client, today)
    except HttpError as exc:
        if exc.status_code == 429:
            raise FetchError("Garmin ogranicza liczbę zapytań, spróbuję później", True) from None
        if exc.status_code in (401, 403):
            raise FetchError("Garmin odrzucił klucz API. Pewnie wygasł, wygeneruj nowy") from None
        raise FetchError(f"Garmin odpowiedział HTTP {exc.status_code}") from None
    except RequestException:
        raise FetchError("Brak połączenia z Garminem") from None
    except GarminPersonalApiError as exc:
        raise FetchError(str(exc)) from None
