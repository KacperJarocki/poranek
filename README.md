# Poranek

Poranne podsumowanie z Garmin Connect: stan zdrowia, wytrenowanie i co dziś robić.
Garmin jest jedynym źródłem danych; Zwift dociera przez swoją synchronizację z Garminem.

## Uruchomienie

    pip install -e '.[dev]'
    PORANEK_DEMO=1 python -m poranek        # zmyślone dane, http://localhost:8080
    pytest

Z prawdziwymi danymi: klucz z https://connect.garmin.com/app/settings/personalApiToken

    GARMIN_PERSONAL_API_KEY=... PORANEK_PASSWORD=... PORANEK_DATA=./data python -m poranek

| Zmienna | Znaczenie |
|---|---|
| `GARMIN_PERSONAL_API_KEY` | klucz osobisty, tylko odczyt, ważny maksymalnie rok |
| `PORANEK_PASSWORD` | hasło do strony (login dowolny) |
| `PORANEK_DATA` | katalog na cache, domyślnie `/data` |
| `TZ` | domyślnie `Europe/Warsaw` |
| `PORANEK_WEEKLY_HOURS` | cel godzinowy, domyślnie `10-12` |
| `OLLAMA_URL`, `OLLAMA_MODEL` | opcjonalny komentarz lokalnego modelu, [instrukcja](docs/ollama-truenas.md) |
| `NTFY_URL`, `NTFY_TOPIC`, `NTFY_TOKEN`, `PUBLIC_URL` | opcjonalny push raz dziennie, gdy pojawi się dzisiejsza noc |

## Jak liczona jest gotowość

Personal API nie daje Training Readiness ani Training Status. `src/poranek/model.py`
liczy własny wynik: HRV 30%, sen 25%, tętno spoczynkowe 15%, Body Battery 15%, ostatnie
obciążenie 15%, względem Twoich 28 dni. Potem działają ograniczenia (mocny trening
wczoraj, skok obciążenia, mało snu, HRV w dół razem z tętnem w górę). Wagi i progi są umowne.

## Wnioski

- `insights.py`: forma i zmęczenie (średnie wykładnicze z 42 i 7 dni), rozkład intensywności,
  godziny wobec celu (dochodzenie po około 10% tygodniowo), dług snu, trendy HRV i tętna,
  reakcja HRV na mocne dni, tempo i moc na uderzenie serca.
- `workout.py`: jeden trening na dziś z rozpiską i powodem.
- `comment.py`: akapit z lokalnego modelu. Reguły decydują, model tylko opisuje.

## Klaster

Manifesty są w repo [homelab](https://github.com/KacperJarocki/homelab), `apps/health/poranek`.
Po scaleniu do `main` GitHub Actions budują obraz z wersją z `pyproject.toml`. Przy każdej
zmianie podbij wersję tutaj, a potem tag obrazu w homelab.
