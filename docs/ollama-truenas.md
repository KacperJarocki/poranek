# Komentarz z Ollamy na TrueNAS SCALE

Opcjonalne. Bez Ollamy strona działa normalnie, tylko bez akapitu komentarza.
Dane nie wychodzą poza sieć domową. Kroki pasują do TrueNAS 25.10 i nowszych.

1. **Sterownik.** Apps > Installed > Configuration > Settings, zaznacz *Install NVIDIA Drivers*, zapisz.
   RTX 2070 Super to generacja Turing, którą te wersje obsługują. Karta nie może być
   izolowana dla maszyny wirtualnej.
2. **Aplikacja.** Apps > Discover Apps > *Ollama* > Install.
   - Network: *Publish*, port 30068. W *Host IPs* wybierz adres NAS w sieci domowej.
   - Resources: w *Select NVIDIA GPU(s)* zaznacz *Use this GPU*, pamięć ustaw na 12288 MB (12 GB).
3. **Model.** W aplikacji Ollama otwórz Workloads > Shell i uruchom `ollama pull gemma4:e4b`.
4. **Sprawdzenie** z innego komputera: `curl http://ADRES_NAS:30068/api/tags`.
5. **Poranek.** Ustaw `OLLAMA_URL=http://ADRES_NAS:30068` i `OLLAMA_MODEL=gemma4:e4b`.

## Dostęp

Ollama nie ma logowania: każdy w tej samej sieci może jej używać, pobierać i kasować
modele. Nie wystawiaj portu 30068 do internetu ani nie dodawaj mu publicznego hosta.
Jeśli NAS i klaster są w osobnych podsieciach, przepuść na firewallu tylko adresy węzłów
klastra. W tej samej podsieci ruch nie przechodzi przez router, więc firewall go nie odfiltruje.

## Zachowanie

- Komentarz powstaje raz dziennie, gdy jest dzisiejsza noc. Model jest potem od razu
  zwalniany z karty (`keep_alive: 0`).
- Gdy NAS nie odpowiada, apka próbuje co 5 minut.
- Model dostaje gotowe wnioski, nie surowe dane. Odpowiedź z liczbą, której nie ma
  w faktach, jest odrzucana; po dwóch odrzuceniach tego dnia komentarza nie ma.

## Dlaczego gemma4:e4b

Porównanie z 2026-12-30 na trzech zmyślonych dniach, uruchamiane na procesorze, nie na 2070 Super.
Gemma 4 E4B (6,6 GB) pisała poprawnie po polsku i trzymała się faktów. Bielik 4.5B pomylił
gotowość z HRV. Jeśli E4B nie zmieści się na karcie w całości, spróbuj mniejszej `gemma4:e2b` (4,6 GB).
