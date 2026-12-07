# Panel WWW

[← wiki](README.md)

<http://127.0.0.1:8765>

## Widoki

| Widok | Zawartość |
|---|---|
| Przegląd | otwarte pozycje, wykres, transakcje, pamięć |
| Skaner | kandydaci i powody odrzucenia |
| Portfele | śledzone adresy |
| Kopiuj | sygnały copy tradingu, pauza i stop awaryjny |
| Ochrona | dane on-chain i skuteczność strategii |
| Logi | log bota |
| Ustawienia | wejścia i ryzyko, AI, ntfy, kreator, kopie i reset |

Na górze są Start/Stop, kreator „Konfiguracja”, „Administracja” i waluta SOL/USD/EUR
(tylko wyświetlanie).

## Dostęp

- Domyślnie tylko localhost. Sieć lokalna: ustaw `GUI_BIND_ADDRESS` w `.env`.
- **Tymczasowo** zapis (start, stop, ustawienia) działa bez hasła z LAN i Tailscale. Zablokujesz to
  przez `GUI_AUTH_TOKEN`; logujesz się wtedy jako `cryptobot` z tokenem jako hasłem.
- Skrypty: `Authorization: Bearer <token>`. Każdy zapis wymaga też nagłówka `X-GUI: 1`.
- `GUI_ALLOWED_HOSTS`: dodatkowe nazwy hosta do odczytu bez tokenu.
- Nie wystawiaj panelu do internetu. Za proxy użyj HTTPS i przekazuj `Authorization`.

Inne zmienne: `GUI_PORT`, `GUI_REFRESH_MS`.

## Wykres

TradingView Lightweight Charts (Apache-2.0) leży w `gui/vendor/`, bez CDN. Świece pochodzą
z GeckoTerminal, a gdy ten odmawia, z cen zapisanych przez bota. Aktualizacja biblioteki: podmień
plik na `dist/lightweight-charts.standalone.production.js` z paczki npm i sprawdź sumę `integrity`.

## Powiadomienia (ntfy)

Włącz i ustaw temat w „Ustawieniach”. Telefon: aplikacja ntfy i adres serwera na porcie 7777
(`NTFY_BIND_ADDRESS=0.0.0.0`, żeby był widoczny w LAN; serwer nie ma logowania).
Zdarzenia: start bota, bot stoi, kill switch, nieudane wykonanie, pozycja do przeglądu,
zamknięcie pozycji, błąd kopii. Są też cisza nocna i wyciszanie pojedynczych zdarzeń.
