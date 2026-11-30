# `dex_trades.csv` — stały schemat paper i migracja (Etap 1)

## Kontrakt

Jedynym zapisującym paper jest `dex_bot.Engine._write_trade()`, który wywołuje
`paper_trades.append_paper_trade()`. Schemat jest zdefiniowany w jednym miejscu —
`paper_trades.PAPER_TRADE_FIELDS` — w kolejności z miejsca tworzenia rekordu
(`dex_bot.Engine._close_position`):

```
trade_id, ts, arm, name, mint, pool, entry_ts, entry_price, exit_price,
qty, usd, pnl_usd, pnl_pct, reason, hold_min
```

**Uwaga do audytu:** dokument wejściowy wspomina o 16 polach. Weryfikacja kodu
(`dex_bot.py`, `dict(trade_id=..., hold_min=...)`) daje jednoznacznie **15 pól**.
Nie dodano żadnego wymyślonego pola; GUI tworzy dodatkowe klucze (`time`,
`exit_ts`) wyłącznie w pamięci, nie w pliku CSV.

Zasady zapisu:

- nowy plik zawsze dostaje kanoniczny nagłówek;
- dopisanie zawsze używa kanonicznej listy pól, niezależnie od kolejności kluczy
  w przekazanym słowniku;
- brak wymaganego klucza, nieznany klucz lub `None` w polu obowiązkowym
  kończą się `PaperTradeSchemaError` — wadliwy rekord nie trafia ani na dysk,
  ani do pamięci silnika;
- `pool`, `entry_ts`, `entry_price`, `qty` mogą przyjąć `None` i są zapisywane
  jako puste pole (tak jak dotąd robił `csv.DictWriter`);
- jeśli istniejący plik ma inny nagłówek, zapis **odmawia** dopisania
  i sugeruje migrację. Nie ma automatycznej migracji przy starcie bota.

Czytniki (`Engine._load`, `gui.app.read_csv`, `/api/trades`, `/api/trade-chart`)
pozostają odporne na stary nagłówek; po migracji czytają te same wartości bez
przesunięcia kolumn.

## Migrator

`paper_trades.py` jest uruchamialny i domyślnie nic nie zmienia:

```bash
# Podgląd — bez zapisu, bez backupu:
python paper_trades.py --file dex_trades.csv --dry-run

# Dopiero po sprawdzeniu raportu i osobnej zgodzie:
python paper_trades.py --file dex_trades.csv --apply
```

Obsługiwane nagłówki:

- docelowy 15-polowy — migrator raportuje `already-current`, nie tworzy backupu
  i nie zmienia pliku (idempotencja);
- historyczny 8-polowy:
  `ts,arm,name,mint,pnl_usd,pnl_pct,reason,hold_min`.

Plik mieszany (8-polowy nagłówek, pod którym starsza wersja bota dopisała pełne
15-polowe rekordy) też jest obsługiwany: wiersze 15-polowe są mapowane na schemat
docelowy, o ile pola liczbowe i wymagane pasują do tej kolejności; w przeciwnym
razie migracja jest przerywana. Uprawnienia pliku są zachowywane.

Reguła kompatybilności jest jawna: osiem starych pól jest kopiowanych pod tymi
samymi nazwami, a pozostałe siedem (`trade_id`, `pool`, `entry_ts`,
`entry_price`, `exit_price`, `qty`, `usd`) dostaje pustą wartość. Nie są tworzone
żadne syntetyczne identyfikatory, ceny, pule ani wolumeny.

Bezpieczeństwo:

- `--apply` tworzy unikalny backup `<plik>.bak.<timestamp>` (bez nadpisywania
  istniejących backupów), zapisuje do pliku tymczasowego w tym samym katalogu,
  wykonuje `flush` + `fsync`, a następnie `os.replace`;
- błąd wiersza (niezgodna liczba kolumn), nieobsługiwany nagłówek lub błąd
  zapisu przerywa migrację bez podmiany oryginału;
- raport podaje `rows in / migrated / unchanged / skipped / errors`; puste
  wiersze są pomijane i liczone jako `skipped`.

Live trading (`dex_live_trades.csv`, `Engine._write_live`) ma własny format
i własny writer; żaden element tego kontraktu go nie dotyczy.

## Odczyt historii (`load_paper_trades`)

Bot (`Engine._load`) i panel (`gui.app.read_paper_rows`) czytają plik przez
`paper_trades.load_paper_trades()`:

- format wiersza wynika z liczby kolumn (8 = historyczny, 15 = kanoniczny), więc
  plik mieszany czyta się poprawnie, niezależnie od nagłówka;
- każdy wiersz jest walidowany osobno (wymagane: `ts > 0`, `pnl_usd`, `pnl_pct`,
  `arm`, `reason`; liczby opcjonalne muszą być liczbami, jeśli są wypełnione);
- błędny wiersz jest pomijany i zgłaszany z numerem linii (w logach bota i w polu
  `invalid_rows` panelu); poprawne wiersze wokół niego są zachowane;
- id starych rekordów bez `trade_id` to numer niepustego wiersza pliku, więc nie
  przesuwa się przez błędy.

`/api/trades` zwraca rekordy od najnowszego (`exit_time` malejąco), a dopiero potem
stronicuje. Kolejność dla równych czasów zachowuje kolejność pliku.

## Zapis przy niezgodnym pliku

Jeśli plik ma nagłówek historyczny, `_write_trade` nie dopisuje rekordu w kanonicznym
schemacie. Rekord trafia wtedy do `dex_trades.csv.unwritten.jsonl` (z opisem błędu),
a w logach pojawia się błąd. Transakcja nie przepada, a plik główny nie jest
zmieniany. Usunięcie tego problemu wymaga migracji (`paper_trades.py --apply`), po
której pliki `.unwritten.jsonl` trzeba przenieść ręcznie.
