# cryptobot

Bot edukacyjny do memecoinów na Solanie. Skanuje nowe pule, odsiewa podejrzane tokeny i testuje
cztery strategie **na papierze**, a potem raportuje, która faktycznie zarabia.

> **To nie jest maszyna do zarabiania.** Memecoiny potrafią stracić całą wartość w kilka minut,
> a żaden filtr nie chroni kapitału. Domyślny tryb `quote` nie wydaje prawdziwych pieniędzy;
> nowe wejścia LIVE są dodatkowo zablokowane w kodzie.

## Start

Potrzebujesz tylko Dockera z Compose v2. Bez portfela i kluczy API.

```bash
git clone <adres-repozytorium> cryptobot
cd cryptobot
cp .env.example .env      # opcjonalnie: GUI_AUTH_TOKEN i klucze API
docker compose up -d --build
```

Panel: <http://127.0.0.1:8765>. Bot startuje razem z nim, a jego logi są w widoku „Logi”.

```bash
docker compose down       # stop; dane zostają na dysku
```

Dane trafiają do `/DATA/AppData/cryptobot/` (inny układ dysków: sekcja `volumes:`
w `docker-compose.yml`).

## Jak to działa

```text
nowe pule → filtry (płynność, wiek, sprzedaże) → bezpieczeństwo (mint, RugCheck, Jupiter)
          → 4 strategie → wyjście (stop / target / trailing / czas / płynność) → raport i pamięć
```

Do tego panel WWW, powiadomienia ntfy, papierowy copy trading, opcjonalny doradca AI i analityka ML.

## Dokumentacja

Wszystko szczegółowo: **[wiki](docs/wiki/README.md)**

- [Jak działa bot](docs/wiki/jak-dziala.md)
- [Konfiguracja](docs/wiki/konfiguracja.md)
- [Uruchomienie i administracja](docs/wiki/uruchomienie.md)
- [Rozwiązywanie problemów](docs/wiki/problemy.md)
- [LIVE (prawdziwe pieniądze)](docs/wiki/live.md)

## Bezpieczeństwo

- Nie wystawiaj panelu do internetu. Tymczasowo każdy w LAN/Tailscale może nim sterować bez hasła;
  ustaw `GUI_AUTH_TOKEN`, aby to zablokować.
- Nie commituj `.env` ani pliku portfela.
- Wyniki z papieru nie przenoszą się automatycznie na LIVE.
