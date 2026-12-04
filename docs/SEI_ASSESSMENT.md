# SEI (Self-Evolving Intelligence) — ocena koncepcji i rekomendacje

**Data:** 2026-12-04
**Status:** analiza koncepcyjna. Bez audytu repo i serwera; oceny dotyczące istniejących elementów to domysły z nazw modułów.

## Werdykt

Wizja jest spójna, ale kolejność etapów jest odwrócona. Do prawdziwego CryptoBota pasuje mniej więcej jedna trzecia: warstwa **badań i walidacji** ("Research Lab" wewnątrz bota). Reszta ma sens dopiero po wykazaniu, że jakakolwiek strategia zarabia po kosztach.

## Mocne strony koncepcji
- DB jako źródło prawdy, integracja z istniejącym botem zamiast drugiego systemu.
- Brak kluczy i brak Live Trading po stronie AI.
- Champion/Challenger z rollbackiem.
- Osobny etap 0 (read-only audit).
- Metryki szersze niż win rate.

## Główne zastrzeżenia

1. **Lokalny LLM 1.5–4B na low-end CPU nie będzie traderem ani inżynierem kodu.** Kilka tokenów/s, słabe użycie narzędzi i edycja kodu. Decyzje handlowe powinien podejmować model tabelaryczny (LightGBM) plus reguły. LLM tylko jako analityk i autor raportów.
2. **Overfitting przy autonomicznych eksperymentach.** Setki wariantów na ograniczonych danych dadzą fałszywe odkrycia. Potrzebne: holdout ukryty przed AI, licznik prób (deflated Sharpe), minimalna liczba transakcji, przedziały ufności, walidacja w różnych reżimach.
3. **Paper trading na Solanie zawyża wyniki** (slippage, nieudane transakcje, płynność). Wcześniejszy błąd z Jito bundle (kwoty z quote księgowane jako fille) to potwierdza.
4. **Ochrona walidatorów musi być techniczna:** osobne repo lub mount tylko do odczytu, osobny kontener evaluatora, brak klucza portfela w procesie SEI. Dodatkowo prompt injection z metadanych tokenów i danych on-chain.
5. **Za dużo architektury.** Osiem ról agentów to nadmiar. Wystarczy jeden worker z kolejką w Postgresie (`SKIP LOCKED`). Decision Engine wystawia tylko intencje, wykonanie i risk gates zostają w istniejącym silniku.
6. **Zdalne GPU jest prawie niepotrzebne.** Modele tabelaryczne i backtesting to CPU. Compute Provider Manager to przedwczesna abstrakcja.
7. **Zasoby są ciasne:** pełny swap, other services ok. 1,4 GB RAM, 4 wątki. Jeden ciężki job naraz, limity cgroup/`nice`, okna nocne.

## Co ma sens

- Rejestr eksperymentów i walidacja z zamkniętym holdoutem.
- Shadow Champion/Challenger na tym samym strumieniu sygnałów.
- Model tabelaryczny do oceny sygnałów.
- Raporty i analiza wyników przez tani lub darmowy LLM.
- Kolejka zadań i limity zasobów.

## Czego nie robić (na razie)

- Autonomicznego tradera opartego na LLM.
- Autonomicznej ewolucji kodu i architektury.
- Kilku frameworków ML naraz (Optuna, XGBoost, CatBoost).
- Drugiego magazynu danych albo wielu nowych tabel "na zapas".
- Lokalnego LoRA, zdalnego GPU, wielu agentów z rolami.

## Czego brakuje w koncepcji

- Dowodu, że jakakolwiek obecna strategia ma dodatni expectancy netto po kosztach (do potwierdzenia przez właściciela).
- Kontroli wycieku danych z przyszłości (time-aligned features).
- Kill switcha dla samego SEI i budżetu na API.
- Liczbowych kryteriów PASS/FAIL (min. N transakcji, maks. drawdown challengera).

## LLM: koszt i zwrot

Płatne API ma sens dopiero, gdy istnieje strategia z mierzalnym zwrotem. Do tego czasu koszt LLM powinien być bliski zera.

- **LLM opcjonalny:** rdzeń działa bez niego. Brak limitu lub dostępu nic nie psuje.
- **Warstwa providera** z `base_url`, `model` i kluczem w configu (API zgodne z OpenAI). Łańcuch zapasowy: darmowy, potem tani, płatny tylko za zgodą. Licznik zużycia i dzienny limit w DB.
- **Dwa poziomy:** tani model do rutyny, mocniejszy tylko do zmian w kodzie.
- **Darmowe opcje do sprawdzenia:** Nemotron (kredyty NVIDIA), modele darmowe w OpenRouter, Gemini Flash (darmowy tier), Groq, OpenCode/DeepSeek. Oferty i limity zmieniają się, a darmowe tiery bywają używane do trenowania. Nie wysyłać nic wrażliwego. Ofert nie weryfikowano na żywo.
- Do raportów darmowe limity wystarczą. Rozwój kodu zostaje w sesjach z narzędziem, bez autonomicznej pętli palącej tokeny.
- Nigdy nie wysyłać kluczy, `.env` ani konfiguracji portfela. Metadane tokenów traktować jako niezaufane dane.

## Proponowane minimum (v1)

1. Rejestr eksperymentów w istniejącej DB.
2. Harness ewaluacji z zamkniętym holdoutem i realistycznymi kosztami.
3. Shadow Champion/Challenger.
4. Jeden model tabelaryczny.
5. LLM tylko do raportów (darmowy lub tani).
6. Dopiero po wynikach decyzja o dalszej autonomii.

Automatycznie mogą się wdrażać parametry i modele w granicach limitów. Zmiany kodu na produkcję na początku przechodzą przez człowieka albo wymuszony pipeline testów.

## Otwarte pytania dla właściciela

- Czy jakakolwiek strategia ma dziś potwierdzony dodatni wynik netto?
- Jaki miesięczny budżet na API jest akceptowalny, zanim pojawi się zwrot?
- Które usługi na serwerze można ograniczyć, żeby zwolnić RAM?
- Kiedy przeprowadzić etap 0 (read-only audit repo i serwera)?
