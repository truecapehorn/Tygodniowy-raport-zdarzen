# Tygodniowy-raport-zdarzen

Przeglądarkowa aplikacja Flask do prowadzenia tygodniowego raportu napraw dla działu utrzymania ruchu.

## Spis tresci

- [Tygodniowy-raport-zdarzen](#tygodniowy-raport-zdarzen)
  - [Spis tresci](#spis-tresci)
  - [Uruchomienie](#uruchomienie)
  - [Konfiguracja](#konfiguracja)
  - [Dostępne funkcje](#dostępne-funkcje)
  - [Przykładowy wygląd aplikacji](#przykładowy-wygląd-aplikacji)
    - [Strona główna](#strona-główna)
    - [Filtrowanie i eksport](#filtrowanie-i-eksport)
    - [Nowy rekord](#nowy-rekord)
    - [Planowanie zdarzeń](#planowanie-zdarzeń)
    - [Statystyki](#statystyki)
    - [Import / Export](#import--export)
    - [Logowanie i zmiana hasła](#logowanie-i-zmiana-hasła)
    - [Panel maszyn](#panel-maszyn)
    - [Panel użytkowników](#panel-użytkowników)
  - [Testy](#testy)


## Uruchomienie

```bash
python -m venv .venv
# Linux/macOS:
source .venv/bin/activate
# Windows PowerShell:
# .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
flask --app app:create_app run --host 0.0.0.0 --port 5001
```

Aplikacja używa bazy SQLite tworzonej automatycznie w katalogu `instance/`.

Po uruchomieniu jest dostępna lokalnie pod `http://localhost:5001/` oraz z
innych komputerów w sieci pod `http://ADRES_IP_SERWERA:5001/`. Aby uruchomić
ją bezpośrednio, można także użyć `python app.py`; ten tryb również nasłuchuje
na porcie `5001` i wszystkich interfejsach sieciowych.

Na serwerze należy zezwolić w zaporze systemowej na przychodzące połączenia TCP
na porcie `5001`. W Zaporze systemu Windows można to zrobić z poziomu
„Reguły przychodzące” przez dodanie reguły dla portu TCP `5001`.
## Konfiguracja

Aplikacja obsługuje plik `config.json` do elastycznego konfigurowania:

- **DATABASE** - ścieżka do bazy danych (obsługuje dyski sieciowe UNC/NFS)
- **UPLOAD_DIR** - katalog dla przesyłanych plików
- **PORT** - port nasłuchiwania
- **HOST** - adres IP nasłuchiwania
- **DEBUG** - tryb debugowania
- **LABOR_RATE_PLN_PER_HOUR** - stawka godzinowa dla obliczeń
- **MAX_UPLOAD_SIZE_MB** - maksymalny rozmiar pliku
- **REQUIRE_LOGIN** - czy logowanie jest wymagane
- **TIMEZONE** - strefa czasowa IANA używana przy wyświetlaniu dat (domyślnie `Europe/Warsaw`)
- **HOLIDAYS_COUNTRY** - kraj, którego dni wolne od pracy są zaznaczane w kalendarzach (domyślnie `PL`; zob. `HOLIDAYS_*` w `CONFIG.md`)

**Przykład dla dysku sieciowego (Windows UNC):**
```json
{
  "DATABASE": "//nas-server/share/repair_reports.sqlite3",
  "UPLOAD_DIR": "//nas-server/share/uploads"
}
```

**Przykład dla Linux (NFS):**
```json
{
  "DATABASE": "/mnt/nas/repair_reports.sqlite3",
  "UPLOAD_DIR": "/mnt/nas/uploads"
}
```

Pełna dokumentacja: [CONFIG.md](CONFIG.md), [CONFIG_EXAMPLES.md](CONFIG_EXAMPLES.md), [NETWORK_STORAGE.md](NETWORK_STORAGE.md)
## Dostępne funkcje

- wpisywanie rekordów napraw i interwencji,
- planowanie przeglądów, interwencji i innych zdarzeń z możliwością ustawienia powtarzalności w dniach, tygodniach i miesiącach,
- dashboard z listą zaplanowanych oraz wykonanych zdarzeń oraz alertami o zbliżających się terminach,
- automatyczne wyliczanie roku, tygodnia, pozycji w tygodniu, czasu wykluczenia z produkcji i kosztu łącznego,
- czas wykluczenia z produkcji liczy się tylko w oknie pracy maszyny: każda maszyna ma w panelu maszyn godzinę rozpoczęcia pracy (domyślnie 7:00) i liczbę zmian 1–3 po 8 h (domyślnie 1, czyli 7:00–15:00; 2 zmiany od 6:00 to 6:00–22:00; okno może przechodzić przez północ, np. 22:00–6:00, a 3 zmiany to cała doba). Dodatkowo w **Ustawienia → Harmonogram pracy fabryki** wybiera się, czy fabryka pracuje pon–pt, pon–sob czy pon–nd, oraz ile zmian jest w pon–pt, w sobotę i w niedzielę (domyślnie pon–pt, bez ograniczenia zmian): maszyna pracuje najwyżej tyle zmian, ile fabryka danego dnia, więc awaria w piątek o 14:00 naprawiona w poniedziałek o 10:00 nie liczy soboty i niedzieli. Okno zmiany należy do dnia, w którym się zaczyna (nocna zmiana z piątku sięga soboty rano). Święta nie są jeszcze uwzględniane. Czas można nadal poprawić ręcznie w polu „Wykluczenie z prod.[h]”; zmiana okna maszyny lub harmonogramu fabryki przelicza tylko wartości liczone automatycznie,
- filtrowanie rekordów po maszynie, rodzaju zdarzenia, zakresie dat i słowach z opisu,
- podgląd poprzednich wpisów dla wybranej maszyny,
- panel **Statystyki** ze wskaźnikami utrzymania ruchu (liczba awarii, przestoje, MTTR, MTBF, koszty, realizacja planu) i wykresami: trend, Pareto strat według maszyn, koszty oraz rodzaje zdarzeń,
- import danych z plików `.xls` i `.xlsx`,
- eksport przefiltrowanych danych lub całej bazy do `.xlsx`,
- logowanie użytkowników i administratorów,
- zarządzanie uprawnieniami do przeglądania, tworzenia, edycji i usuwania rekordów,
- rejestr maszyn z dodatkowymi danymi technicznymi, sortowaniem i liczbą powiązanych wpisów,
- import i eksport listy maszyn z poziomu strony **Import / Export** (administrator).

## Przykładowy wygląd aplikacji

Poniższe zrzuty ekranu pokazują kolejne strony aplikacji w jasnym motywie
(przełącznik trybu jasnego i ciemnego znajduje się w menu). Zawierają wyłącznie
fikcyjne dane demonstracyjne.

### Strona główna

![Strona główna aplikacji z listą ostatnich rekordów](docs/screenshots/strona-glowna.png)

Strona główna (`/`) pokazuje rejestr ostatnich zdarzeń: datę, maszynę, rodzaj
zdarzenia, opis, przyczynę, sposób naprawy i informację o załącznikach. Nad listą
znajdują się kafelki podsumowujące bieżący miesiąc (liczba awarii, przestoje,
koszty i zdarzenia bez daty naprawy). Listę można zawęzić do okresu (tydzień,
miesiąc, rok, 2 lata albo wszystkie rekordy) i grupować dziennie lub
tygodniowo. Kliknięcie wiersza
otwiera szczegóły rekordu; zależnie od uprawnień można go edytować lub usunąć,
a także pobrać jego raport PDF i załączniki.

### Filtrowanie i eksport

![Filtrowanie rekordów i tabela wyników](docs/screenshots/filtrowanie.png)

Na stronie **Filtrowanie** (`/filter`) można zawęzić rejestr według nazwy,
typu lub numeru seryjnego maszyny, rodzaju zdarzenia, zakresu dat oraz słów
w opisie, przyczynie, naprawie, wymienionych częściach i uwagach. Wiele słów
można rozdzielić średnikiem. Użytkownicy inni niż goście mogą pobrać wyniki
filtrowania do pliku `.xlsx`.

### Nowy rekord

![Dodawanie zdarzeń utrzymania ruchu](docs/screenshots/nowy-rekord.PNG)

Formularz **Nowy rekord** (`/new`) służy do zapisania zdarzenia utrzymania ruchu.
Zawiera daty wystąpienia i naprawy, dane maszyny, rodzaj zdarzenia, opis,
przyczynę, sposób naprawy, części, uczestników, koszty i uwagi. Można także
dodać załączniki, między innymi przez przeciągnięcie plików, wybór z dysku lub
wklejenie ze schowka. Podczas uzupełniania danych maszyny formularz może
wyświetlić historię jej wcześniejszych wpisów. Rok, tydzień, kolejność wpisu,
czas przestoju i koszt łączny są wyliczane automatycznie.

### Planowanie zdarzeń

![Kalendarz i harmonogram planowania zdarzeń](docs/screenshots/planowanie.PNG)

Strona **Planowanie** (`/scheduled` / `/planowanie`) pokazuje liczbę zdarzeń
zaplanowanych i zrealizowanych oraz oddzielne listy harmonogramu i historii
wykonania. Formularz tworzenia znajduje się na osobnej stronie dostępnej przez
przycisk **Zaplanuj nowe zdarzenie** (`/scheduled/new`). Zdarzenie zawiera
maszynę, typ, numer seryjny, datę, rodzaj i opis, a także pola przyczyny, sposobu
naprawy lub wykonania prac, części do wymiany i uwag. Można ustawić powtarzanie
w dniach, tygodniach lub miesiącach. Szczegóły rekordu pokazują wszystkie
wprowadzone informacje, a dostępne akcje pozwalają go usunąć lub oznaczyć jako
wykonany. Oznaczenie zdarzenia jako wykonanego tworzy powiązany rekord w
głównym rejestrze. Maszyna, rodzaj zdarzenia, opis, przyczyna, sposób naprawy,
części, uwagi i planowana data są kopiowane do odpowiadających im pól rejestru;
data wykonania trafia do pola daty naprawienia/interwencji. Starsze zdarzenia
już oznaczone jako wykonane są dodawane do rejestru przy aktualizacji aplikacji.
Po wykonaniu zdarzenia cyklicznego jego wykonana kopia trafia do historii i
rejestru, a zaplanowane zdarzenie pozostaje w harmonogramie z następnym terminem
wyliczonym według ustawionego interwału. Jednorazowe zdarzenia są przenoszone do
historii po wykonaniu. Kategoria **Własne** jest prywatna: jej zdarzenia widzi
wyłącznie konto, które je utworzyło, a oznaczenie ich jako wykonanych nie tworzy
wpisu w głównym rejestrze. Dotyczy to również zdarzeń cyklicznych. Zdarzenia
własne są oznaczane kolorem różowym.

Kalendarz planowania udostępnia widok tygodniowy (od poniedziałku do niedzieli,
w podziale na godziny od 00:00 do 23:00), miesięczny i roczny. Bieżący dzień
jest wyróżniony w każdym widoku. Użytkownik z uprawnieniem do tworzenia zdarzeń
może kliknąć pole godziny w widoku tygodniowym albo dzień w widoku miesięcznym
lub rocznym, aby otworzyć formularz nowego zdarzenia z wstępnie ustawioną datą.
W widoku tygodniowym ustawiana jest także kliknięta godzina; w widokach
miesięcznym i rocznym domyślną godziną jest 08:00.

Na stronie głównej aplikacja wyświetla alerty o zdarzeniach, które osiągnęły
termin wykonania, dopóki nie zostaną oznaczone jako wykonane lub przeniesione na
inną datę.

### Statystyki

![Panel statystyk: wskaźniki, wykresy i tabela maszyn](docs/screenshots/statystyki.png)

Strona **Statystyki** (`/admin/statystyki`) podsumowuje rejestr w postaci wskaźników i
wykresów. Jest dostępna wyłącznie dla konta administratora. Dane pobiera z punktu `/api/stats`, a obliczenia wykonuje moduł
`stats.py`.

**Filtry.** Okres: ostatnie 4, 12, 26 lub 52 tygodnie, od początku roku, cały
okres albo własny zakres dat. Grupowanie wykresów: automatyczne, tygodnie lub
miesiące. Można też wybrać jedną maszynę. Ustawienia są zapisane w adresie
strony, więc widok można dodać do zakładek. Wskaźniki są porównywane z
poprzednim okresem o tej samej długości (z wyjątkiem okresu „cały okres”);
zielony kolor oznacza poprawę, czerwony pogorszenie.

**Maszyny pomijane w statystykach.** Obiekty, które nie wpływają na zdolności
produkcyjne (na przykład budynek), można wyłączyć ze statystyk w panelu maszyn:
pole **Uwzględniaj w statystykach** w formularzu maszyny (domyślnie *Tak*). Wyłączona
maszyna jest pomijana we wszystkich wskaźnikach, wykresach, tabeli maszyn i liście
zaległych zdarzeń, a nad wskaźnikami wyświetla się lista pominiętych maszyn.
Ustawienie dotyczy wyłącznie strony Statystyki: rejestr, filtrowanie, planowanie
i kafelki strony głównej nadal uwzględniają wszystkie maszyny.

| Wskaźnik | Jak jest liczony |
| --- | --- |
| Awarie | liczba rekordów o rodzaju zdarzenia **Awaria** |
| Przestoje awaryjne | suma czasu wykluczenia z produkcji tych awarii (w godzinach); awaria bez daty naprawy liczy się jako 0 h |
| MTTR | średni czas wykluczenia z produkcji podzielony przez liczbę awarii z datą naprawy |
| MTBF | średni czas od końca jednej awarii do początku następnej tej samej maszyny; liczony w godzinach pracy maszyny, czyli tylko z części odstępu w oknie pracy maszyny i w dni pracy fabryki (patrz niżej); święta nie są odejmowane |
| Koszty łącznie, koszt jednej awarii | suma kosztów netto wszystkich zdarzeń; koszt awarii podzielony przez ich liczbę |
| Udział awarii w zdarzeniach | awarie podzielone przez wszystkie zdarzenia w okresie |
| Realizacja planu | zdarzenia planowane wykonane podzielone przez sumę wykonanych i zaległych, o terminie w wybranym okresie; kategoria **Własne** jest pomijana |

Przy MTTR, MTBF i realizacji planu wyświetlana jest liczba próbek `n`. Wartości
policzone z mniej niż trzech próbek są oznaczone jako mała próba.

**Wykresy.**

- *Awarie i przestoje w czasie* – słupki: liczba awarii, linia: godziny
  przestoju w kolejnych tygodniach lub miesiącach.
- *Pareto – maszyny o największych stratach* – słupki pokazują przestój maszyny
  w godzinach (tylko awarie, maksymalnie 10 maszyn), a linia udział narastający
  w całkowitym przestoju wszystkich maszyn. Jeśli w okresie nie zapisano
  żadnych przestojów, ranking powstaje według liczby awarii.
- *Koszty w czasie* – podział na robociznę (koszt netto pomniejszony o pozostałe
  składniki), materiał, części zamienne i serwis.
- *Rodzaje zdarzeń* – liczba zdarzeń każdego rodzaju; pozwala ocenić proporcję
  pracy planowej do awaryjnej.

Kliknięcie słupka na wykresie trendu lub Pareto otwiera stronę **Filtrowanie**
z awariami z danego okresu lub maszyny. Poniżej wykresów znajduje się sortowalna
tabela maszyn (liczba awarii, przestój, MTTR, MTBF, koszt, ostatnia awaria) oraz
lista najstarszych zaległych zdarzeń planowanych, niezależna od wybranego okresu.

Wykresy rysuje biblioteka Chart.js 4.5.0 dołączona lokalnie
(`static/js/vendor/chart.umd.js`, licencja MIT), więc aplikacja nie wymaga
dostępu do internetu. Kolory pochodzą z motywu, dlatego wykresy dopasowują się do
trybu jasnego i ciemnego. Logika po stronie przeglądarki znajduje się w
`static/js/stats.js`, a testy obliczeń w `tests/test_stats.py`.

### Import / Export

Strona **Import / Export** jest dostępna pod adresem `/admin/data`. Pozwala importować
dane z plików Excel `.xls` i `.xlsx`. Aplikacja szuka arkusza `ZBIORCZE`; jeśli
go nie znajdzie, używa pierwszego arkusza. Kolumny są dopasowywane automatycznie,
a importowane dane nie usuwają istniejących rekordów. Strona oraz import i eksport
są dostępne wyłącznie dla administratora.

Administrator może pobrać eksport całej bazy jako plik `.xlsx`.
Plik zawiera arkusz `ZBIORCZE` z kolumnami w układzie raportu tygodniowego.

Administrator znajdzie na tej stronie również import i eksport bazy maszyn.
Import maszyn przyjmuje pliki `.xlsx`; dopasowane maszyny są aktualizowane,
a puste komórki nie nadpisują już zapisanych danych. Eksport tworzy plik
`maszyny.xlsx` z arkuszem `MASZYNY`.

### Logowanie i zmiana hasła

Strona logowania (`/login`) umożliwia wejście na konto użytkownika lub
administratora. Pozostawienie loginu i hasła pustych otwiera dostęp gościa
wyłącznie do odczytu. Zalogowany użytkownik może otworzyć **Zmień hasło**
(`/change-password`), podać obecne hasło i ustawić nowe o długości co najmniej
4 znaków.

### Panel maszyn

![Lista maszyn w bazie danych](docs/screenshots/machines.jpg)

Administrator oraz użytkownik z uprawnieniem do tworzenia, edycji lub usuwania
rekordów może otworzyć pozycję **Maszyny** w menu albo adres `/admin/machines`.
Administrator może dodawać, edytować i usuwać maszyny; pozostali uprawnieni
użytkownicy mają dostęp tylko do odczytu.

Lista pokazuje nazwę firmy, model, numer seryjny, rodzaj maszyny, liczbę
powiązanych wpisów oraz informację, czy maszyna jest uwzględniana w statystykach
(kolumna **Statystyki**). Nagłówki kolumn pozwalają sortować listę. Szczegóły maszyny
obejmują też datę uruchomienia, długość i wyliczoną datę końca gwarancji, moc
i jej jednostkę, zabezpieczenie, dane sprzedawcy oraz uwagi.

Administrator może edytować dane maszyny; zmiany danych identyfikacyjnych
dotyczą wszystkich przypisanych do niej wpisów. Pole **Uwzględniaj w statystykach**
wyłącza maszynę z panelu Statystyki (nie usuwa żadnych wpisów i można je w każdej
chwili przywrócić). Istniejące bazy są aktualizowane automatycznie, a wszystkie
dotychczasowe maszyny pozostają uwzględniane. Numer seryjny musi być unikalny;
zapis nie powiedzie się, jeśli jest już używany przez inną maszynę.

Usunięcie maszyny usuwa również wszystkie jej wpisy i załączone pliki. Przed
operacją aplikacja pokazuje liczbę wpisów do usunięcia i prosi o potwierdzenie.
Usunięcia nie można cofnąć.

### Panel użytkowników

![Dodawanie i usuwanie użytkowników](docs/screenshots/2-uzytkownicy.jpg)

Administrator może otworzyć panel użytkowników pod adresem `/admin/users` i zarządzać kontami bezpośrednio z poziomu aplikacji.

Panel umożliwia:

- tworzenie nowych kont użytkowników,
- edycję istniejących kont i ich uprawnień,
- zmianę roli użytkownika na użytkownika lub administratora,
- zmianę hasła użytkownika,
- nadawanie niezależnych uprawnień do przeglądania, tworzenia, edycji i usuwania rekordów,
- usuwanie kont użytkowników.

W panelu znajduje się również dziennik aktywności. Rejestrowane są między innymi logowania i wylogowania, zmiany haseł, operacje na rekordach i załącznikach, import i eksport danych oraz zarządzanie kontami. Dziennik wyświetla 20 zdarzeń na stronie i posiada paginację.

Administrator ma pełne uprawnienia niezależnie od ustawień poszczególnych pól. Zwykły użytkownik może wykonywać tylko operacje wynikające z przyznanych mu uprawnień.

## Testy

```bash
python -m unittest discover -s tests
```
