# Czas wykluczenia z produkcji i statystyki – jak to działa

Dokument opisuje, jak aplikacja **Tygodniowy raport zdarzeń** liczy:

1. **Wykluczenie z prod. [h]** – czas, w którym maszyna była wyłączona z produkcji,
2. **wskaźniki na stronie Statystyki** (`/admin/statystyki`): liczba awarii, przestoje, MTTR, MTBF, koszty, realizacja planu.

Opis dotyczy stanu kodu z gałęzi głównej repozytorium (ostatni commit: 19.11.2026).

| Co | Gdzie w kodzie |
| --- | --- |
| Okno pracy maszyny i fabryki (rdzeń obliczeń) | `stats.py` → `working_hours_between()` |
| Liczenie „Wykluczenia z prod." dla rekordu | `app.py` → `calculate_downtime_hours()`, `effective_downtime_hours()`, `recalculate_machine_downtime()` |
| Podpowiedź wartości w formularzach | `app.py` → `/api/downtime-hours`, `static/js/downtime_hours.js` |
| Harmonogram fabryki | `app.py` → `load_factory_settings()`, `factory_shift_caps()` |
| Wskaźniki statystyk | `stats.py` → `compute_stats()` (dane z `/api/stats`, `load_stats_inputs()` w `app.py`) |
| Wykresy | `static/js/stats.js` |
| Testy | `tests/test_stats.py`, `tests/test_machine_shifts.py`, `tests/test_downtime_override.py` |

Zrzuty ekranu w dokumencie pochodzą z aplikacji uruchomionej na **danych demonstracyjnych**
(6 maszyn, ok. 130 zdarzeń) i leżą w katalogu `docs/screenshots/`. Dokument należy zapisać
w katalogu głównym repozytorium, wtedy ścieżki do obrazków będą poprawne.

---

## 1. Czas wykluczenia z produkcji

### 1.1. Idea

Wykluczenie z produkcji **nie jest zwykłą różnicą dat** między wystąpieniem a naprawą.
Liczy się tylko ta część czasu, w której maszyna **faktycznie by pracowała**. Awaria o 14:00
naprawiona następnego dnia o 9:00 nie wyłącza maszyny z produkcji na całe 19 godzin, bo noc
(gdy maszyna i tak stoi) nie jest stratą produkcyjną.

Wynik zależy od trzech rzeczy:

- **daty wystąpienia** i **daty naprawienia** rekordu,
- **oknie pracy maszyny** (ustawiane w panelu maszyn),
- **harmonogramie fabryki** (ustawiane w Ustawieniach).

### 1.2. Okno pracy maszyny

Każda maszyna ma dwa parametry:

| Parametr | Zakres | Domyślnie |
| --- | --- | --- |
| Godzina rozpoczęcia pracy (`work_start_hour`) | 0–23 | 7 |
| Liczba zmian (`shifts_per_day`) | 1–3 | 1 |

Jedna zmiana to **8 godzin** (`SHIFT_HOURS = 8`). Okno pracy zaczyna się o godzinie startu
i trwa `liczba zmian × 8 h`:

| Start | Zmiany | Okno pracy |
| --- | --- | --- |
| 7:00 | 1 | 7:00–15:00 |
| 6:00 | 2 | 6:00–22:00 |
| 22:00 | 1 | 22:00–6:00 (przechodzi przez północ) |
| dowolny | 3 | cała doba (24 h) |

Okno **należy do dnia, w którym się zaczyna**. Nocna zmiana z piątku 22:00 sięga soboty 6:00
i jest liczona jako zmiana piątkowa.

Błędne lub puste wartości są zamieniane na domyślne (start 7:00, 1 zmiana).

Ustawia się je w panelu **Maszyny** (karta maszyny → Edytuj):

![Karta maszyny: liczba zmian i początek pracy](docs/screenshots/maszyna-okno-pracy.png)

### 1.3. Harmonogram fabryki

W **Ustawienia → Harmonogram pracy fabryki** wybiera się:

- dni pracy: pon–pt, pon–sob albo pon–nd,
- liczbę zmian osobno dla pon–pt, soboty i niedzieli.

Wewnętrznie to trzy liczby `(pon–pt, sobota, niedziela)`, gdzie `0` oznacza dzień wolny.
Dzień wolny (np. sobota przy ustawieniu pon–pt) dostaje `0` zmian.

Zasada: **maszyna pracuje najwyżej tyle zmian, ile w danym dniu pracuje fabryka**:

```
zmiany_w_dniu = min(zmiany_maszyny, zmiany_fabryki_dla_tego_dnia_tygodnia)
```

Wartość domyślna fabryki to pon–pt z „3 zmianami", czyli bez ograniczenia – wtedy o zmianach
decyduje wyłącznie ustawienie maszyny, a sobota i niedziela są wolne.

![Ustawienia: harmonogram pracy fabryki](docs/screenshots/harmonogram-fabryki.png)

### 1.4. Algorytm (`working_hours_between`)

Dla przedziału `[początek, koniec]` funkcja:

1. Przegląda kolejne dni, zaczynając od **dnia poprzedzającego początek** (okno, które zaczęło
   się wczoraj, może jeszcze trwać) aż do dnia końca.
2. Dla każdego dnia liczy `zmiany_w_dniu` (patrz wyżej). Jeśli wynik to 0 – dzień jest pomijany.
3. Wyznacza okno pracy: od `godzina_startu` tego dnia, długości `zmiany_w_dniu × 8 h`.
4. Obcina to okno do przedziału `[początek, koniec]` i dodaje długość części wspólnej.
5. Zwraca sumę w godzinach.

Jeśli `koniec <= początek`, wynik to `0`.

### 1.5. Przykłady

Założenie: fabryka pon–pt, bez limitu zmian. Wyniki sprawdzone na rzeczywistej funkcji.

| Maszyna | Awaria → naprawa | Obliczenie | Wykluczenie |
| --- | --- | --- | --- |
| 1 zmiana od 7:00 | pt 14:00 → pn 10:00 | pt 14–15 = 1 h; sob i niedz. wolne; pn 7–10 = 3 h | **4,0 h** |
| 1 zmiana od 7:00 | śr 10:00 → śr 16:30 | okno 7–15, więc tylko 10–15 | **5,0 h** |
| 1 zmiana od 7:00 | śr 10:00 → czw 9:36 (23,6 h kalend.) | śr 10–15 = 5 h; czw 7–9:36 = 2,6 h | **7,6 h** |
| 2 zmiany od 6:00 | śr 10:00 → czw 9:36 | śr 10–22 = 12 h; czw 6–9:36 = 3,6 h | **15,6 h** |
| 3 zmiany | śr 10:00 → czw 9:36 | cała doba, brak odejmowania | **23,6 h** |

### 1.6. Kiedy wartość jest liczona

![Nowy rekord: wykluczenie z prod. liczone automatycznie z dat](docs/screenshots/nowy-rekord-wykluczenie.png)

Na zrzucie: awaria w piątek 13-11-2026 14:00, naprawa w poniedziałek 16-11-2026 10:00,
maszyna z 1 zmianą od 7:00. Pole „Wykluczenie z prod.[h]" podpowiada **4 h** (to pierwszy
przykład z tabeli w rozdz. 1.5), a nie 68 h różnicy kalendarzowej.

- **Nowy rekord / edycja** – po wpisaniu dat (i wyborze maszyny) formularz pyta serwer
  (`/api/downtime-hours`) i podpowiada wynik w polu „Wykluczenie z prod.[h]". Cała reguła jest
  liczona w jednym miejscu (na serwerze), a przeglądarka tylko ją wyświetla. Gdy serwer jest
  niedostępny, pole dostaje zapasowo zwykłą różnicę kalendarzową.
- **Brak daty naprawy** lub naprawa nie późniejsza niż wystąpienie → **0 h**.
- **Maszyna spoza bazy** (nowa nazwa/typ/numer seryjny) → okno domyślne: 1 zmiana od 7:00
  z bieżącym harmonogramem fabryki.
- **Zmiana okna maszyny lub harmonogramu fabryki** → aplikacja przelicza zapisane wartości
  (`recalculate_machine_downtime`).

### 1.7. Ręczna korekta

Wartość w polu „Wykluczenie z prod.[h]" można zmienić ręcznie (np. gdy maszyna realnie stała
krócej niż wynika z dat).

- Jeśli wpisana liczba **różni się** od wyliczonej o co najmniej 0,005 h, jest zapisywana jako
  korekta ręczna (`downtime_override`) i **zastępuje** wartość automatyczną.
- Jeśli jest równa wyliczonej albo pole zostanie wyczyszczone, korekta znika i wartość znów
  „podąża" za datami i oknem maszyny.
- **Przeliczanie zbiorcze** (po zmianie okna maszyny lub harmonogramu fabryki) **pomija rekordy
  z korektą ręczną**. Zmieniają się tylko wartości automatyczne.
- Wartość nie może być ujemna ani nie-liczbowa. Zaokrąglenie do 2 miejsc po przecinku.

Efektywny czas wykluczenia rekordu = korekta ręczna, a jeśli jej nie ma – wartość wyliczona
z dat. To właśnie ta efektywna wartość trafia do statystyk, eksportu i PDF.

---

## 2. Statystyki projektu

![Statystyki: filtry i wskaźniki KPI](docs/screenshots/statystyki-kpi.png)

Strona **Statystyki** (`/admin/statystyki`) jest dostępna tylko dla administratora. Dane
pobiera z `/api/stats`, a obliczenia wykonuje moduł `stats.py`, który nie zależy od Flaska ani
bazy, więc każdy wskaźnik da się testować osobno.

### 2.1. Jakie dane wchodzą do statystyk

- Tylko maszyny z włączonym polem **Uwzględniaj w statystykach** (`include_in_stats`, domyślnie
  „Tak"). Maszyna wyłączona (np. budynek) jest pomijana we wszystkich wskaźnikach, wykresach,
  tabeli maszyn i liście zaległych zdarzeń.
- Przy każdym rekordzie używany jest **efektywny czas wykluczenia** (rozdz. 1.7).
- **Awaria** = rekord o rodzaju zdarzenia `Awaria`. Pozostałe rodzaje to: Przegląd,
  Modernizacja, Interwencja, Inne.
- Zdarzenia planowane (kategoria **Własne** jest pomijana) służą tylko do wskaźnika
  „Realizacja planu".

### 2.2. Okres i porównanie

Okresy: ostatnie 4 / 12 / 26 / 52 tygodnie (domyślnie 12), od początku roku, cały okres albo
własny zakres dat. Rekord należy do okresu według **daty wystąpienia**.

Każdy wskaźnik jest porównywany z **poprzednim okresem o tej samej długości**, położonym
bezpośrednio przed wybranym (nie dotyczy „cały okres"). Zmiana procentowa:

```
zmiana % = (wartość − poprzednia) / poprzednia × 100
```

Przy poprzedniej wartości `0` lub braku danych zmiana nie jest pokazywana. Kolor zielony
oznacza poprawę, czerwony pogorszenie (zależnie od wskaźnika: mniej jest lepiej dla awarii,
przestojów, MTTR i kosztów, więcej jest lepiej dla MTBF i realizacji planu).

Wykresy grupują dane w tygodnie (poniedziałek–niedziela) lub miesiące. Automatycznie: tygodnie
dla okresu do 190 dni, miesiące dla dłuższego.

### 2.3. Wskaźniki (KPI)

| Wskaźnik | Wzór | Uwagi |
| --- | --- | --- |
| **Awarie** | liczba rekordów `Awaria` w okresie | |
| **Przestoje awaryjne** | suma czasu wykluczenia z produkcji wszystkich awarii w okresie [h] | awaria bez daty naprawy liczy się jako 0 h |
| **MTTR** | suma czasu wykluczenia **awarii zamkniętych** ÷ liczba awarii zamkniętych [h] | zamknięta = ma datę naprawy |
| **MTBF** | średnia z odstępów roboczych między awariami tej samej maszyny | liczony w godzinach pracy; wyświetlany w godzinach, a od 48 h w dniach (godziny ÷ 24), patrz rozdz. 2.4 |
| **Koszty łącznie** | suma kosztów łącznych **wszystkich** zdarzeń w okresie | |
| **Koszt jednej awarii** | koszty łączne awarii ÷ liczba awarii | |
| **Udział awarii w zdarzeniach** | awarie ÷ wszystkie zdarzenia w okresie × 100 % | |
| **Realizacja planu** | wykonane ÷ (wykonane + zaległe) × 100 % | patrz rozdz. 2.5 |

Przy MTTR, MTBF i realizacji planu pokazywana jest też liczba próbek `n`. Wynik policzony
z **mniej niż 3 próbek** jest oznaczany jako mała próba.

### 2.4. MTBF – szczegóły

MTBF to średni **czas pracy** między końcem jednej awarii a początkiem następnej awarii tej
samej maszyny.

1. Awarie każdej maszyny są sortowane po dacie wystąpienia.
2. Dla każdej pary kolejnych awarii (poprzednia → następna) liczone jest, ile godzin z przedziału
   *„koniec poprzedniej awarii … początek następnej"* mieści się w oknie pracy maszyny
   (ta sama funkcja `working_hours_between` co w rozdz. 1.4).
3. „Koniec poprzedniej awarii" to jej data naprawy. Jeśli jej brak (lub jest wcześniejsza niż
   wystąpienie), przyjmowany jest moment wystąpienia.
4. Odstęp zalicza się do okresu według **daty początku następnej awarii**.
5. MTBF okresu = średnia arytmetyczna tych odstępów.

Maszyna z jedną awarią w całej historii nie tworzy żadnego odstępu, więc dla niej MTBF jest
pusty (`n = 0`).

**Uwaga o jednostce.** MTBF jest liczony w **godzinach pracy**, ale przy wartościach od 48 h
interfejs pokazuje go w „dniach", dzieląc godziny przez 24 (nie przez długość zmiany). Wartość
„5,9 dni" na zrzucie oznacza więc ok. 142 godziny pracy maszyny, a nie 5,9 dnia kalendarzowego
ani roboczego. Maszyna pracująca na 1 zmianie ma 8 godzin pracy na dobę, więc taki odstęp
trwa wtedy około 18 dni roboczych.

Przykład: 1 zmiana od 7:00. Awaria 1 naprawiona w środę 12:00, awaria 2 w poniedziałek 9:00.

- fabryka pon–pt: śr 12–15 (3 h) + czw 8 h + pt 8 h + pn 7–9 (2 h) = **21 h**,
- fabryka pracująca 7 dni w tygodniu przy 3 zmianach: **37 h**.

**Święta nie są odejmowane** – kalendarz świąt służy w aplikacji tylko do wyświetlania na
kalendarzach, nie do obliczeń. Dzień ustawowo wolny, który wypada w dzień pracy fabryki wg
harmonogramu, jest więc liczony jak zwykły dzień pracy.

### 2.5. Realizacja planu

Brane są zdarzenia planowane z terminem w wybranym okresie (bez kategorii `Własne` i bez
usuniętych):

- **wykonane** – status `done`,
- **zaległe** – status inny niż wykonane i termin już minął.

Zdarzenia niewykonane, ale z terminem w przyszłości, nie wchodzą ani do licznika, ani do
mianownika. Wskaźnik = `wykonane / (wykonane + zaległe) × 100 %`.

Lista **zaległych zdarzeń** pod wykresami jest niezależna od wybranego okresu (maks. 8 najstarszych).

### 2.6. Wykresy i tabela maszyn

- **Awarie i przestoje w czasie** – słupki: liczba awarii, linia: godziny przestoju w tygodniu/miesiącu.
- **Pareto – maszyny o największych stratach** – słupki: przestój maszyny [h] (tylko awarie,
  maks. 10 maszyn), linia: udział narastający w sumie przestojów wszystkich maszyn. Jeśli
  w okresie nie ma żadnych godzin przestoju, ranking powstaje według liczby awarii.
- **Koszty w czasie** – podział na robociznę, materiał, części zamienne i serwis. Robocizna to
  koszt łączny pomniejszony o pozostałe trzy składniki (nie mniej niż 0).
- **Rodzaje zdarzeń** – liczba zdarzeń każdego rodzaju w okresie.
- **Tabela maszyn** – dla każdej maszyny: liczba zdarzeń i awarii, przestój, MTTR, MTBF, koszt
  łączny i data ostatniej awarii; domyślnie sortowana malejąco po przestoju.

![Statystyki: tabela maszyn](docs/screenshots/statystyki-tabela-maszyn.png)

Kliknięcie słupka na wykresie trendu lub Pareto otwiera stronę **Filtrowanie** z awariami z danego
okresu lub maszyny.

Cała strona (dane demonstracyjne):

![Statystyki: cała strona](docs/screenshots/statystyki-pelna.png)

---

## 3. Ważne uwagi i ograniczenia

1. **Przestój a koszt czasu oczekiwania.** Wykluczenie z produkcji obejmuje cały czas pracy
   maszyny między wystąpieniem a naprawą, także oczekiwanie na części, decyzje czy zamówienie
   serwisu. Nie jest to „czysty czas naprawy". Jedna awaria czekająca kilka dni na część
   podbija MTTR i przestoje, choć sama naprawa trwała godzinę. W takim przypadku wartość można
   poprawić ręcznie (rozdz. 1.7), ale wpływa to wtedy na każdą statystykę korzystającą z tego pola.
2. **MTTR liczy tylko awarie zamknięte**, a **przestoje** wszystkie awarie, przy czym otwarte
   dają 0 h. Awaria otwarta od tygodni nie podnosi więc przestojów, dopóki nie zostanie naprawiona.
3. **Kafelki strony głównej a statystyki.** Kafelek „Przestoje w tym miesiącu" na stronie głównej sumuje czas
   wykluczenia **wszystkich** rekordów bieżącego miesiąca (kolumna `downtime_hours`, niezależnie
   od rodzaju zdarzenia) i uwzględnia wszystkie maszyny. Strona Statystyki liczy przestoje
   **tylko z awarii** i tylko z maszyn z włączonym `include_in_stats`. Liczby mogą się różnić.
4. **Święta** nie są odejmowane ani od wykluczenia, ani od MTBF.
5. **Zmiana okna lub harmonogramu zmienia historię.** Po zmianie ustawień maszyny lub fabryki
   wartości automatyczne starych rekordów są przeliczane według nowych reguł, więc statystyki
   z przeszłości mogą się zmienić. Wartości z korektą ręczną pozostają bez zmian.
6. **Mała próba.** Przy `n < 3` MTTR, MTBF i realizacja planu są tylko orientacyjne.
