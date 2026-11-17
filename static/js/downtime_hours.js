// Wykluczenie z prod.[h]: domyślnie liczony z różnicy między datą wystąpienia
// a datą naprawienia, ale użytkownik może wpisać własną wartość.
// Pole oznaczone atrybutem data-downtime-hours; data-auto="1" = wartość podąża za datami.
(() => {
    const SCOPE = '#modal-edit, #main-form';

    function parseDateTime(text) {
        const value = String(text ?? '').trim();
        let m = value.match(/^(\d{2})-(\d{2})-(\d{4}) (\d{2}):(\d{2})$/);
        if (m) return new Date(+m[3], +m[2] - 1, +m[1], +m[4], +m[5]);
        m = value.match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/);
        if (m) return new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]);
        return null;
    }

    // Zwraca liczbę godzin (2 miejsca) albo '' gdy brak poprawnych dat / data naprawy nie jest późniejsza.
    function diffHours(occurrence, repaired) {
        const start = parseDateTime(occurrence);
        const end = parseDateTime(repaired);
        if (!start || !end || end <= start) return '';
        return String(Math.round((end - start) / 36000) / 100);
    }

    function fields(scope) {
        const occ = scope.querySelector('#ef-occ, [name="occurrence_at"]');
        const rep = scope.querySelector('#ef-rep, [name="repaired_at"]');
        const hours = scope.querySelector('[data-downtime-hours]');
        return occ && rep && hours ? { occ, rep, hours } : null;
    }

    const calculated = ({ occ, rep }) => diffHours(occ.value, rep.value);
    const sameNumber = (a, b) => Number(String(a).replace(',', '.')) === Number(b);

    function refresh(scope) {
        const f = fields(scope);
        if (f && f.hours.dataset.auto !== '0') f.hours.value = calculated(f);
    }

    function dateTarget(el) {
        if (el.classList && el.classList.contains('datetime-picker-input')) {
            return el.closest('.datetime-input')?.querySelector('input[type="text"]') || null;
        }
        return el;
    }

    function onDateEvent(event) {
        const target = dateTarget(event.target);
        const scope = target?.closest(SCOPE);
        if (!scope || !target.matches('#ef-occ, #ef-rep, [name="occurrence_at"], [name="repaired_at"]')) return;
        // inline oninput kopiuje datę z pickera do pola tekstowego, więc odczyt dopiero po nim
        setTimeout(() => refresh(scope), 0);
    }

    document.addEventListener('input', event => {
        const el = event.target;
        if (el.matches && el.matches('[data-downtime-hours]')) {
            const f = fields(el.closest(SCOPE) || document);
            if (f) el.dataset.auto = el.value.trim() === '' || sameNumber(el.value, calculated(f)) ? '1' : '0';
            return;
        }
        onDateEvent(event);
    });
    document.addEventListener('change', event => {
        const el = event.target;
        if (el.matches && el.matches('[data-downtime-hours]') && el.value.trim() === '') {
            el.dataset.auto = '1';
            refresh(el.closest(SCOPE) || document);
            return;
        }
        onDateEvent(event);
    });

    function initStatic() {
        document.querySelectorAll('#main-form [data-downtime-hours]').forEach(hours => {
            const f = fields(hours.closest('#main-form'));
            if (!f) return;
            hours.dataset.auto = hours.value.trim() === '' || sameNumber(hours.value, calculated(f)) ? '1' : '0';
            refresh(hours.closest('#main-form'));
        });
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initStatic);
    else initStatic();

    window.DowntimeHours = { diffHours };
})();
