// Wykluczenie z prod.[h]: domyślnie liczone z dat wystąpienia i naprawienia, ale tylko w oknie pracy
// wybranej maszyny (godzina startu + liczba zmian ustawiane w panelu maszyn). Wynik liczy serwer
// (/api/downtime-hours), żeby reguła była w jednym miejscu. Użytkownik może wpisać własną wartość.
// Pole oznaczone atrybutem data-downtime-hours; data-auto="1" = wartość podąża za datami i maszyną.
(() => {
    const SCOPE = '#modal-edit, #main-form, #calendar-record-modal';
    const DATE_FIELDS = '#ef-occ, #ef-rep, #calendar-edit-occurrence_at, #calendar-edit-repaired_at, [name="occurrence_at"], [name="repaired_at"]';
    const MACHINE_FIELDS = '#ef-machine, #ef-mtype, #ef-serial, #calendar-edit-machine_name, #calendar-edit-machine_type, #calendar-edit-serial_number, [name="machine_name"], [name="machine_type"], [name="serial_number"]';
    const requestTokens = new WeakMap();

    function parseDateTime(text) {
        const value = String(text ?? '').trim();
        let m = value.match(/^(\d{2})-(\d{2})-(\d{4}) (\d{2}):(\d{2})$/);
        if (m) return new Date(+m[3], +m[2] - 1, +m[1], +m[4], +m[5]);
        m = value.match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/);
        if (m) return new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]);
        return null;
    }

    function isoLocal(date) {
        const p = n => String(n).padStart(2, '0');
        return `${date.getFullYear()}-${p(date.getMonth() + 1)}-${p(date.getDate())}T${p(date.getHours())}:${p(date.getMinutes())}`;
    }

    // Różnica kalendarzowa (zapas, gdy serwer jest niedostępny); '' gdy brak poprawnych dat.
    function diffHours(occurrence, repaired) {
        const start = parseDateTime(occurrence);
        const end = parseDateTime(repaired);
        if (!start || !end || end <= start) return '';
        return String(Math.round((end - start) / 36000) / 100);
    }

    function fields(scope) {
        const occ = scope.querySelector('#ef-occ, #calendar-edit-occurrence_at, [name="occurrence_at"]');
        const rep = scope.querySelector('#ef-rep, #calendar-edit-repaired_at, [name="repaired_at"]');
        const hours = scope.querySelector('[data-downtime-hours]');
        return occ && rep && hours ? { occ, rep, hours } : null;
    }

    function machineParams(scope) {
        const value = selector => (scope.querySelector(selector)?.value || '').trim();
        return {
            machine_name: value('#ef-machine, #calendar-edit-machine_name, [name="machine_name"]'),
            machine_type: value('#ef-mtype, #calendar-edit-machine_type, [name="machine_type"]'),
            serial_number: value('#ef-serial, #calendar-edit-serial_number, [name="serial_number"]'),
        };
    }

    // Zwraca wyliczoną liczbę godzin jako tekst albo '' (brak dat / naprawa nie jest późniejsza).
    async function calculate(scope, f) {
        const start = parseDateTime(f.occ.value);
        const end = parseDateTime(f.rep.value);
        if (!start || !end || end <= start) return '';
        const params = new URLSearchParams({
            occurrence_at: isoLocal(start),
            repaired_at: isoLocal(end),
            ...machineParams(scope),
        });
        try {
            const response = await fetch(`/api/downtime-hours?${params}`, { headers: { Accept: 'application/json' } });
            if (!response.ok) throw new Error(response.status);
            const data = await response.json();
            return data.hours === null || data.hours === undefined ? '' : String(data.hours);
        } catch (error) {
            return diffHours(f.occ.value, f.rep.value);
        }
    }

    const sameNumber = (a, b) => String(b) !== '' && Number(String(a).replace(',', '.')) === Number(b);

    // Przelicza wartość automatyczną; zwraca ją, a w data-calc zapamiętuje do rozpoznania ręcznych zmian.
    async function refresh(scope) {
        const f = fields(scope);
        if (!f) return;
        const token = (requestTokens.get(f.hours) || 0) + 1;
        requestTokens.set(f.hours, token);
        const calculated = await calculate(scope, f);
        if (requestTokens.get(f.hours) !== token) return;  // nowsze zapytanie wyprzedziło to
        f.hours.dataset.calc = calculated;
        if (f.hours.dataset.auto !== '0') f.hours.value = calculated;
    }

    function dateTarget(el) {
        if (el.classList && el.classList.contains('datetime-picker-input')) {
            return el.closest('.datetime-input')?.querySelector('input[type="text"]') || null;
        }
        return el;
    }

    function onInputEvent(event) {
        const target = dateTarget(event.target);
        const scope = target?.closest(SCOPE);
        if (!scope || !target.matches(`${DATE_FIELDS}, ${MACHINE_FIELDS}`)) return;
        // inline oninput kopiuje datę z pickera do pola tekstowego, więc odczyt dopiero po nim
        setTimeout(() => refresh(scope), 0);
    }

    document.addEventListener('input', event => {
        const el = event.target;
        if (el.matches && el.matches('[data-downtime-hours]')) {
            el.dataset.auto = el.value.trim() === '' || sameNumber(el.value, el.dataset.calc ?? '') ? '1' : '0';
            return;
        }
        onInputEvent(event);
    });
    // Okno edycji nie ma jeszcze wyliczonej wartości: pobierz ją przy wejściu w pole (ręczna wartość zostaje).
    document.addEventListener('focusin', event => {
        const el = event.target;
        if (el.matches && el.matches('[data-downtime-hours]') && el.dataset.calc === undefined) {
            refresh(el.closest(SCOPE) || document);
        }
    });
    document.addEventListener('change', event => {
        const el = event.target;
        if (el.matches && el.matches('[data-downtime-hours]') && el.value.trim() === '') {
            el.dataset.auto = '1';
            refresh(el.closest(SCOPE) || document);
            return;
        }
        onInputEvent(event);
    });

    async function initStatic() {
        for (const hours of document.querySelectorAll('#main-form [data-downtime-hours]')) {
            const scope = hours.closest('#main-form');
            const f = fields(scope);
            if (!f) continue;
            hours.dataset.calc = await calculate(scope, f);
            hours.dataset.auto = hours.value.trim() === '' || sameNumber(hours.value, hours.dataset.calc) ? '1' : '0';
            await refresh(scope);
        }
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initStatic);
    else initStatic();

    window.DowntimeHours = { diffHours, refresh };
})();
