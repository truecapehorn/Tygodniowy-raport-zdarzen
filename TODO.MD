# Poprawki do kodu

- [x] Dodać możliwości czyszczenia kosza  rejestru głównego  oraz kosza zaplanowanych zdarzeń.
- [x] Usunąć problem w medalach. Zrobic tak jak w medalu podglądu rekordów oraz moodalu podgladu rekordu na stronie filtracji , ze jak wyjade myszką za modal to modal mi sie nie zamyka. Zamykanie modalu tylko poprzez przycisk zamknij X. Takie działanie jest aktualnie na modalach otwartych z kalendarza , planowania, maszyn
- [x] Umozliwienie eksportu aktualnego widoku statystyk do pliku PDF. Dla dyrekcji
- [x] Umożliwienie eksportu aktualnego widoku Planowania do pliku PDF (kolorystyka jak w exporcie zdarzen.). W celu wyśnienia jaki jest front robót w dziale UR, oraz do uzupełnienia formularzy w cmms. Potrzebny widok dzienny , tygodniowy, miesieczny . W tym PDF dodać  formularz gdzie by się zaznaczało, wykonanie zadania , data, godzina, osoba odpowiedzialna.
A może cos wymyslisz sposób aby mozna było wyświetlać ten panel Planowania na TV w pomieszczeniu działu UR?.
- [x] Dodanie do panelu Ustawień możliwości edycji parametru "LABOR_RATE_PLN_PER_HOUR", który teraz trzeba definiować w pliku config.json.
- [x] Dodac do formularza Planowania nieobowiązkowe pole "Osoba odpowiedzialna". Wartosc tego pola była by widoczna w eksporcie widoku planowania do PDF
- [x] W modalu podglądu zdarzenia oprócz przycisku Kopiuj, dodac jeszcze przycisk Utwórz planowane. Spowodował by przejscie  "planowanie/nowe" i  stworzenie nowego zdarzenia planowanego z skopiowanym opisem zdarzenia już odbytego. Chyba ze zdarzenie odbyte, było awarią to wtedy przycisk byłby nie widoczny.
- [ ] Problem z dodawaniem załączników do zdarzeń utworzonych ze strony /new. Nie dodają się załączniki przy tej metodzie. Dopiero przy edycji już utworzonego zdarzenia mogę dodac załaczniki.
- [ ] Strona z częściami zamiennymi jest widoczna dla Gościa , który loguje sie bez hasła. Potrzebuje aby  do tej strony był dopuszczony użytkownik z prawami do przeglądania lub edycji i kasowania. Zgodnie z przyznanymi prawami w panelu użytkownika /admin/users. Użytkownik z prawem przeglądania nie moze dodawać ani kasować nowych części zamiennych. 