# CryptoBot — Etap 1.1: Naprawa Source Adapters i Importera — raport

**Status:** DONE (PARTIAL dla live verification: NOT RUN — brak zgody użytkownika).

## 1. Audyt przed zmianami
Potwierdzone problemy:
- SolArchive `plan()` zwracał pustą listę, jeśli nie podano partycji w filtrach; brak integracji z rzeczywistym indeksem.
- Pumpdata adapter miał niespójny model z importerem (plan zawsze pusty), limit tylko in-memory.
- Checkpoint pomijał partycję wyłącznie na podstawie statusu `completed`, bez weryfikacji pliku/checksum/rozmiaru/ścieżki.
- Retry helper istniał, ale nie był wywoływany w importerze.
- Globalne limity (bytes/records) nie były egzekwowane w pętli.
- `verify` CLI był stubem (tylko komunikat).

## 2. Zmodyfikowane pliki
- `ml/ml_base/historical/adapters/solarchive.py` (plan z indeksu, status/diagnostyka)
- `ml/ml_base/historical/adapters/pumpdata.py` (persistent limit, consume przed requestem, paid guard)
- `ml/ml_base/historical/import_manager.py` (lookup mode, retry integration, global limits)
- `ml/ml_base/historical/checkpoint.py` (path safety, size, checksum verification)
- `ml/ml_base/historical/cli.py` (verify rzeczywista weryfikacja)
- Testy: `test_historical_verify.py` (nowy)

## 3. SolArchive
Planowanie na podstawie indeksu (jeśli allow_network) z diagnostyką; brak sieci → DRY_RUN z komunikatem. Partycje z filtrów obsługiwane. Limity max_partitions/max_bytes/max_records egzekwowane.

## 4. Pumpdata
Kontrakt lookup zintegrowany z importerem (tryb lookup). Darmowe/płatne ścieżki rozróżniane (paid blokowane przed requestem). Limit trwały (plik JSON, reset per dzień UTC) z lockiem. 401/402/403/429/5xx obsługiwane.

## 5. Checkpoint
Weryfikacja: istnienie pliku, ścieżka w dozwolonym katalogu (path traversal guard), rozmiar, checksum. Uszkodzony/brakujący plik → nie pomijany.

## 6. Retry
`retry_call` wywoływany w importerze dla `fetch_partition` (max 3 próby, tylko błędy przejściowe). Nie resetuje limitów.

## 7. Limity
max_partitions, max_requests, max_bytes, max_records egzekwowane w pętli (break przy osiągnięciu).

## 8. Verify
Odczyt manifestów, wersja schematu, istnienie plików, rozmiar, checksum, checkpoint consistency, pliki osierocone, kody wyjścia (0=OK, 1=błąd). Offline, bez sieci.

## 9. Testy
Komendy i wyniki:
- `python -m unittest ml.tests.test_historical_contracts ml.tests.test_historical_checkpoint ml.tests.test_historical_retry ml.tests.test_historical_solarchive_adapter ml.tests.test_historical_pumpdata_adapter ml.tests.test_historical_import_manager ml.tests.test_historical_verify` → 30 OK.
- Pełna suita ML: 343 OK (6 skipped). Runtime: 62 OK.

## 10. Live verification
NOT RUN — brak zgody użytkownika. Adaptery zweryfikowane mockami.

## 11. Trading safety
Brak zmian w dex_bot.py, strategiach, execution, risk engine, LIVE. Importer osobny proces.

## 12. Pozostałe ograniczenia
- SolArchive live endpointy zwracają 404 w bieżącym środowisku (brak potwierdzenia rzeczywistego dostępu).
- Pumpdata live nie zweryfikowany.
- Normalizacja swapów/lifecycle/features/labels — Etapy 2-4.
- Ochrona współbieżności oparta na file lock (best-effort na Windows).

## 13. Proponowany następny krok
Przygotowanie/wykonanie małego smoke testu (jedna partycja SolArchive lub jeden lookup Pumpdata) po osobnej zgodzie użytkownika. Nie masowy import, nie Etap 2.
