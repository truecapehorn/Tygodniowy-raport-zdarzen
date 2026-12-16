/* Panel statystyk utrzymania ruchu: pobiera agregaty z /api/stats i rysuje KPI, wykresy i tabele. */
(() => {
    'use strict';

    const root = document.getElementById('stats-root');
    if (!root) return;

    const apiUrl = root.dataset.apiUrl;
    const filterUrl = root.dataset.filterUrl;
    const planningUrl = root.dataset.planningUrl;
    const form = document.getElementById('stats-filters');
    const kpiBox = document.getElementById('stats-kpis');
    const content = document.getElementById('stats-content');
    const emptyBox = document.getElementById('stats-empty');
    const periodBox = document.getElementById('stats-period');

    const EVENT_TYPES = ['Awaria', 'Przegląd', 'Modernizacja', 'Interwencja', 'Inne'];
    const TYPE_COLORS = {
        'Awaria': '--red', 'Przegląd': '--accent', 'Modernizacja': '--purple', 'Interwencja': '--yellow', 'Inne': '--muted',
    };
    const COST_SERIES = [
        ['labor', 'Robocizna', '--accent'],
        ['material', 'Materiał', '--green'],
        ['spare_parts', 'Części zamienne', '--purple'],
        ['service', 'Serwis', '--yellow'],
    ];
    const LOW_SAMPLE = 3;
    const MACHINE_ROWS_COLLAPSED = 15;
    const MACHINE_COLUMNS = [
        ['label', 'Maszyna', false],
        ['failures', 'Awarie', true],
        ['downtime_h', 'Przestój [h]', true],
        ['mttr_h', 'MTTR [h]', true],
        ['mtbf_h', 'MTBF', true],
        ['cost_total', 'Koszt [PLN]', true],
        ['last_failure', 'Ostatnia awaria', false],
    ];

    let charts = [];
    let lastPayload = null;
    let sortState = { key: 'downtime_h', direction: -1 };
    let showAllMachines = false;

    // ----------------------------------------------------------------- helpers

    const create = (tag, className, text) => {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined && text !== null) node.textContent = text;
        return node;
    };

    const number = (value, digits = 0) => Number(value).toLocaleString('pl-PL', {
        minimumFractionDigits: digits, maximumFractionDigits: digits,
    });

    const formatValue = (value, unit) => {
        if (value === null || value === undefined) return '—';
        switch (unit) {
            case 'count': return number(value, 0);
            case 'hours': return `${number(value, 1)} h`;
            case 'duration': return value < 48 ? `${number(value, 1)} h` : `${number(value / 24, 1)} dni`;
            case 'percent': return `${number(value, 1)}%`;
            case 'pln': return `${number(value, Math.abs(value) >= 1000 ? 0 : 2)} PLN`;
            default: return number(value, 1);
        }
    };

    const formatDate = (iso) => {
        if (!iso) return '—';
        const [year, month, day] = iso.slice(0, 10).split('-');
        return `${day}-${month}-${year}`;
    };

    const formatDateTime = (iso) => (iso ? `${formatDate(iso)} ${iso.slice(11, 16)}` : '—');

    const cssColor = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim() || '#888';

    const selectedMachine = () => {
        const select = form.elements['machine_id'];
        const option = select && select.selectedOptions[0];
        if (!option || !option.value) return null;
        return { name: option.dataset.name, type: option.dataset.type, serial: option.dataset.serial };
    };

    const filterLink = (params) => {
        const query = new URLSearchParams();
        Object.entries(params).forEach(([key, value]) => {
            if (value !== null && value !== undefined && value !== '' && value !== '-') query.set(key, value);
        });
        return `${filterUrl}?${query.toString()}`;
    };

    const machineParams = (machine) => ({
        machine: machine.name, machine_type: machine.machine_type, serial_number: machine.serial_number,
    });

    const shorten = (text, limit) => (text.length > limit ? `${text.slice(0, limit - 1)}…` : text);

    // ----------------------------------------------------------------- KPI

    const deltaInfo = (kpi) => {
        if (kpi.previous === null || kpi.previous === undefined) return { text: 'brak okresu porównawczego', tone: 'neutral' };
        if (kpi.value === null || kpi.value === undefined) return { text: `poprzednio: ${formatValue(kpi.previous, kpi.unit)}`, tone: 'neutral' };
        let change;
        let text;
        if (kpi.unit === 'percent') {
            change = kpi.value - kpi.previous;
            text = `${change > 0 ? '+' : ''}${number(change, 1)} p.p. vs poprzedni okres`;
        } else if (kpi.change_pct === null || kpi.change_pct === undefined) {
            return { text: `poprzednio: ${formatValue(kpi.previous, kpi.unit)}`, tone: 'neutral' };
        } else {
            change = kpi.change_pct;
            text = `${change > 0 ? '+' : ''}${number(change, 1)}% vs poprzedni okres`;
        }
        if (change === 0) return { text, tone: 'neutral' };
        const improved = (kpi.better === 'lower' && change < 0) || (kpi.better === 'higher' && change > 0);
        return { text: `${change > 0 ? '▲' : '▼'} ${text}`, tone: improved ? 'good' : 'bad' };
    };

    const renderKpis = (kpis) => {
        kpiBox.replaceChildren();
        kpis.forEach((kpi) => {
            const card = create('article', 'stats-kpi');
            card.append(create('div', 'stats-kpi-label', kpi.label));
            card.append(create('div', 'stats-kpi-value', formatValue(kpi.value, kpi.unit)));
            const delta = deltaInfo(kpi);
            card.append(create('div', `stats-kpi-delta is-${delta.tone}`, delta.text));
            if (kpi.n !== undefined) {
                const lowSample = kpi.value !== null && kpi.n < LOW_SAMPLE;
                const note = kpi.value === null ? 'brak danych' : `n = ${kpi.n}${lowSample ? ' – mała próba' : ''}`;
                card.append(create('div', `stats-kpi-note${lowSample || kpi.value === null ? ' is-warning' : ''}`, note));
            }
            kpiBox.append(card);
        });
    };

    // ----------------------------------------------------------------- charts

    const baseOptions = (extra = {}) => ({
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: 'index', intersect: false },
        plugins: { legend: { position: 'bottom', labels: { boxWidth: 12 } } },
        ...extra,
    });

    const addChart = (id, config) => {
        const canvas = document.getElementById(id);
        if (!canvas) return null;
        const chart = new Chart(canvas, config);
        charts.push(chart);
        return chart;
    };

    const goToFirstElement = (chart, event, build) => {
        const points = chart.getElementsAtEventForMode(event, 'index', { intersect: false }, true);
        if (!points.length) return;
        const url = build(points[0].index);
        if (url) window.location.href = url;
    };

    const renderTrend = (payload) => {
        const buckets = payload.buckets;
        const machine = selectedMachine();
        addChart('chart-trend', {
            data: {
                labels: buckets.map((bucket) => bucket.label),
                datasets: [
                    {
                        type: 'bar', label: 'Awarie', data: buckets.map((bucket) => bucket.failures),
                        backgroundColor: cssColor('--red'), yAxisID: 'y', order: 2,
                    },
                    {
                        type: 'line', label: 'Przestoje [h]', data: buckets.map((bucket) => bucket.downtime_h),
                        borderColor: cssColor('--accent'), backgroundColor: cssColor('--accent'),
                        tension: 0.25, pointRadius: 3, yAxisID: 'y1', order: 1,
                    },
                ],
            },
            options: baseOptions({
                scales: {
                    y: { beginAtZero: true, ticks: { precision: 0 }, title: { display: true, text: 'Awarie' } },
                    y1: {
                        beginAtZero: true, position: 'right', grid: { drawOnChartArea: false },
                        title: { display: true, text: 'Przestoje [h]' },
                    },
                },
                plugins: {
                    legend: { position: 'bottom', labels: { boxWidth: 12 } },
                    tooltip: {
                        callbacks: {
                            title: (items) => {
                                const bucket = buckets[items[0].dataIndex];
                                return `${bucket.label}: ${formatDate(bucket.from)} – ${formatDate(bucket.to)}`;
                            },
                        },
                    },
                },
                onClick: (event, _, chart) => goToFirstElement(chart, event, (index) => filterLink({
                    event_type: 'Awaria',
                    occurrence_from: buckets[index].from,
                    occurrence_to: buckets[index].to,
                    ...(machine ? { machine: machine.name, machine_type: machine.type, serial_number: machine.serial } : {}),
                })),
            }),
        });
    };

    const renderPareto = (payload) => {
        const items = payload.pareto.items;
        const byDowntime = payload.pareto.metric === 'downtime_h';
        const hint = document.getElementById('stats-pareto-hint');
        hint.textContent = byDowntime
            ? 'Kliknij słupek, aby zobaczyć awarie maszyny. Linia pokazuje udział narastający w całkowitym przestoju.'
            : 'Brak zapisanych przestojów – ranking według liczby awarii. Kliknij słupek, aby zobaczyć awarie maszyny.';
        addChart('chart-pareto', {
            data: {
                labels: items.map((item) => shorten(item.label, 16)),
                datasets: [
                    {
                        type: 'bar', label: byDowntime ? 'Przestoje [h]' : 'Awarie', data: items.map((item) => item.value),
                        backgroundColor: cssColor('--red'), yAxisID: 'y', order: 2,
                    },
                    {
                        type: 'line', label: 'Udział narastający [%]', data: items.map((item) => item.cum_pct),
                        borderColor: cssColor('--yellow'), backgroundColor: cssColor('--yellow'),
                        pointRadius: 3, tension: 0, yAxisID: 'y1', order: 1,
                    },
                ],
            },
            options: baseOptions({
                scales: {
                    y: { beginAtZero: true, title: { display: true, text: byDowntime ? 'Przestoje [h]' : 'Awarie' } },
                    y1: {
                        min: 0, max: 100, position: 'right', grid: { drawOnChartArea: false },
                        ticks: { callback: (value) => `${value}%` },
                    },
                    x: { ticks: { maxRotation: 50, minRotation: 30 } },
                },
                plugins: {
                    legend: { position: 'bottom', labels: { boxWidth: 12 } },
                    tooltip: { callbacks: { title: (tooltipItems) => items[tooltipItems[0].dataIndex].label } },
                },
                onClick: (event, _, chart) => goToFirstElement(chart, event, (index) => {
                    const item = items[index];
                    return filterLink({
                        ...machineParams(item), event_type: 'Awaria',
                        occurrence_from: payload.meta.from, occurrence_to: payload.meta.to,
                    });
                }),
            }),
        });
    };

    const renderCosts = (payload) => {
        const buckets = payload.buckets;
        addChart('chart-costs', {
            type: 'bar',
            data: {
                labels: buckets.map((bucket) => bucket.label),
                datasets: COST_SERIES.map(([key, label, color]) => ({
                    label, data: buckets.map((bucket) => bucket.cost[key]), backgroundColor: cssColor(color), stack: 'costs',
                })),
            },
            options: baseOptions({
                scales: {
                    x: { stacked: true },
                    y: { stacked: true, beginAtZero: true, title: { display: true, text: 'PLN' } },
                },
                plugins: {
                    legend: { position: 'bottom', labels: { boxWidth: 12 } },
                    tooltip: {
                        callbacks: {
                            label: (item) => `${item.dataset.label}: ${number(item.parsed.y, 2)} PLN`,
                            footer: (items) => `Razem: ${number(items.reduce((sum, item) => sum + item.parsed.y, 0), 2)} PLN`,
                        },
                    },
                },
            }),
        });
    };

    const renderMachineCosts = (payload) => {
        const items = payload.machine_costs;
        addChart('chart-machine-costs', {
            type: 'bar',
            data: {
                labels: items.map((item) => shorten(item.label, 28)),
                datasets: COST_SERIES.map(([key, label, color]) => ({
                    label, data: items.map((item) => item.cost[key]), backgroundColor: cssColor(color), stack: 'costs',
                })),
            },
            options: baseOptions({
                indexAxis: 'y',
                interaction: { mode: 'index', axis: 'y', intersect: false },
                scales: {
                    x: { stacked: true, beginAtZero: true, title: { display: true, text: 'PLN' } },
                    y: { stacked: true, ticks: { autoSkip: false } },
                },
                plugins: {
                    legend: { position: 'bottom', labels: { boxWidth: 12 } },
                    tooltip: {
                        callbacks: {
                            title: (tooltipItems) => items[tooltipItems[0].dataIndex].label,
                            label: (item) => `${item.dataset.label}: ${number(item.parsed.x, 2)} PLN`,
                            footer: (tooltipItems) => `Razem: ${number(tooltipItems.reduce((sum, item) => sum + item.parsed.x, 0), 2)} PLN`,
                        },
                    },
                },
                onClick: (event, elements) => {
                    const item = elements.length ? items[elements[0].index] : null;
                    if (!item || item.machine_id === null) return;
                    window.location.href = filterLink({
                        ...machineParams(item), occurrence_from: payload.meta.from, occurrence_to: payload.meta.to,
                    });
                },
            }),
        });
    };

    const renderReliability = (payload) => {
        const buckets = payload.buckets;
        const line = (label, data, color, yAxisID) => ({
            label, data, yAxisID, borderColor: cssColor(color), backgroundColor: cssColor(color),
            pointRadius: 3, tension: 0, spanGaps: true,
        });
        addChart('chart-reliability', {
            type: 'line',
            data: {
                labels: buckets.map((bucket) => bucket.label),
                datasets: [
                    line('MTTR [h]', buckets.map((bucket) => bucket.mttr_h), '--red', 'y'),
                    line('MTBF [dni]', buckets.map((bucket) => (bucket.mtbf_h === null ? null : bucket.mtbf_h / 24)), '--green', 'y1'),
                ],
            },
            options: baseOptions({
                scales: {
                    y: { beginAtZero: true, title: { display: true, text: 'MTTR [h]' } },
                    y1: {
                        beginAtZero: true, position: 'right', grid: { drawOnChartArea: false },
                        title: { display: true, text: 'MTBF [dni]' },
                    },
                },
                plugins: {
                    legend: { position: 'bottom', labels: { boxWidth: 12 } },
                    tooltip: {
                        callbacks: {
                            label: (item) => {
                                const bucket = buckets[item.dataIndex];
                                const size = item.datasetIndex === 0 ? bucket.mttr_n : bucket.mtbf_n;
                                return `${item.dataset.label}: ${number(item.parsed.y, 1)} (n = ${size})`;
                            },
                        },
                    },
                },
            }),
        });
    };

    const renderTypes = (payload) => {
        const buckets = payload.buckets;
        addChart('chart-types', {
            type: 'bar',
            data: {
                labels: buckets.map((bucket) => bucket.label),
                datasets: EVENT_TYPES.map((type) => ({
                    label: type, data: buckets.map((bucket) => bucket.types[type] || 0),
                    backgroundColor: cssColor(TYPE_COLORS[type]), stack: 'types',
                })),
            },
            options: baseOptions({
                scales: {
                    x: { stacked: true },
                    y: { stacked: true, beginAtZero: true, ticks: { precision: 0 }, title: { display: true, text: 'Zdarzenia' } },
                },
            }),
        });
    };

    // ----------------------------------------------------------------- tables

    const compareValues = (a, b) => {
        if (a === b) return 0;
        if (a === null || a === undefined) return 1;   // brak danych zawsze na końcu
        if (b === null || b === undefined) return -1;
        return typeof a === 'string' ? a.localeCompare(b, 'pl') : a - b;
    };

    const renderMachineTable = (payload) => {
        const table = document.getElementById('stats-machines');
        const head = document.getElementById('stats-machines-head');
        const body = table.querySelector('tbody');
        const toggle = document.getElementById('stats-machines-toggle');
        const rows = [...payload.machines].sort((left, right) => {
            const result = compareValues(left[sortState.key], right[sortState.key]);
            if (result === 0 || left[sortState.key] === null || right[sortState.key] === null) return result;
            return result * sortState.direction;
        });

        head.replaceChildren();
        MACHINE_COLUMNS.forEach(([key, label, numeric]) => {
            const cell = create('th');
            cell.scope = 'col';
            if (numeric) cell.classList.add('is-numeric');
            const button = create('button', 'stats-sort', label);
            button.type = 'button';
            const active = sortState.key === key;
            cell.setAttribute('aria-sort', active ? (sortState.direction === 1 ? 'ascending' : 'descending') : 'none');
            if (active) button.append(create('span', 'stats-sort-arrow', sortState.direction === 1 ? ' ▲' : ' ▼'));
            button.addEventListener('click', () => {
                sortState = {
                    key,
                    direction: sortState.key === key ? -sortState.direction : (key === 'label' ? 1 : -1),
                };
                renderMachineTable(payload);
            });
            cell.append(button);
            head.append(cell);
        });

        body.replaceChildren();
        const visible = showAllMachines ? rows : rows.slice(0, MACHINE_ROWS_COLLAPSED);
        visible.forEach((row) => {
            const tr = create('tr');
            const nameCell = create('td');
            const link = create('a', 'stats-link', row.label);
            link.href = filterLink({ ...machineParams(row), occurrence_from: payload.meta.from, occurrence_to: payload.meta.to });
            nameCell.append(link);
            tr.append(nameCell);
            tr.append(create('td', 'is-numeric', number(row.failures)));
            tr.append(create('td', 'is-numeric', row.failures ? number(row.downtime_h, 1) : '—'));
            tr.append(create('td', 'is-numeric', row.mttr_h === null ? '—' : number(row.mttr_h, 1)));
            const mtbfCell = create('td', 'is-numeric', formatValue(row.mtbf_h, 'duration'));
            if (row.mtbf_h !== null && row.mtbf_n < LOW_SAMPLE) {
                mtbfCell.classList.add('is-low-sample');
                mtbfCell.title = `Mała próba (n = ${row.mtbf_n})`;
            }
            tr.append(mtbfCell);
            tr.append(create('td', 'is-numeric', number(row.cost_total, 2)));
            tr.append(create('td', '', formatDateTime(row.last_failure)));
            body.append(tr);
        });

        const hidden = rows.length - MACHINE_ROWS_COLLAPSED;
        toggle.hidden = hidden <= 0;
        toggle.textContent = showAllMachines ? 'Pokaż mniej' : `Pokaż wszystkie (${rows.length})`;
        toggle.onclick = () => {
            showAllMachines = !showAllMachines;
            renderMachineTable(payload);
        };
        document.getElementById('stats-mtbf-note').textContent =
            `${payload.meta.mtbf_note} Kursywą oznaczono wartości z małej próby (n < ${LOW_SAMPLE}).`;
    };

    const renderOverdue = (payload) => {
        const card = document.getElementById('stats-overdue-card');
        const body = document.querySelector('#stats-overdue tbody');
        const { total, items } = payload.overdue;
        card.hidden = total === 0;
        body.replaceChildren();
        items.forEach((item) => {
            const tr = create('tr');
            const machineCell = create('td');
            const link = create('a', 'stats-link', item.machine);
            link.href = planningUrl;
            machineCell.append(link);
            tr.append(machineCell);
            tr.append(create('td', '', item.event_type));
            tr.append(create('td', '', formatDateTime(item.planned_at)));
            tr.append(create('td', 'is-overdue', `${number(item.days_overdue)} dni`));
            tr.append(create('td', '', item.description));
            body.append(tr);
        });
        document.getElementById('stats-overdue-note').textContent =
            total > items.length ? `Pokazano ${items.length} najstarszych z ${total} zaległych zdarzeń.` : '';
    };

    // ----------------------------------------------------------------- PDF

    const exportButton = document.getElementById('stats-export-pdf');
    const texts = (nodes) => [...nodes].map((node) => node.textContent.trim().replace(/\s+/g, ' '));

    // Wykresy rysujemy na chwilę w jasnym motywie i bez animacji, żeby były czytelne na białej kartce.
    const captureCharts = () => {
        const root = document.documentElement;
        const theme = root.getAttribute('data-theme');
        const animation = Chart.defaults.animation;
        root.setAttribute('data-theme', 'light');
        Chart.defaults.animation = false;
        render(lastPayload);
        const images = charts.map((chart) => ({
            title: chart.canvas.closest('.stats-card').querySelector('.card-title').textContent.trim(),
            image: chart.canvas.toDataURL('image/png'),
        }));
        Chart.defaults.animation = animation;
        if (theme === null) root.removeAttribute('data-theme');
        else root.setAttribute('data-theme', theme);
        return images;
    };

    const exportPdf = () => {
        const wasShowingAll = showAllMachines;
        showAllMachines = true; // do PDF trafiają wszystkie maszyny, w bieżącym sortowaniu
        const images = captureCharts();
        const header = texts(document.querySelectorAll('#stats-machines-head th'));
        const rows = [...document.querySelectorAll('#stats-machines tbody tr')].map((tr) => texts(tr.children));
        showAllMachines = wasShowingAll;
        renderMachineTable(lastPayload);

        const machine = form.elements['machine_id'].selectedOptions[0];
        const info = texts([document.getElementById('stats-period'), machine]);
        const excluded = document.getElementById('stats-excluded');
        if (excluded) info.push(texts([excluded])[0].replace('Zmień w panelu maszyn', ''));

        exportButton.disabled = true;
        fetch(`${exportButton.dataset.pdfUrl}${window.location.search}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                info,
                kpis: [...kpiBox.querySelectorAll('.stats-kpi')].map((card) => texts(card.children)),
                charts: images,
                table: [header, ...rows],
                note: document.getElementById('stats-mtbf-note').textContent,
            }),
        })
            .then((response) => {
                if (!response.ok) throw new Error(`HTTP ${response.status}`);
                return response.blob();
            })
            .then((blob) => {
                const link = create('a');
                link.href = URL.createObjectURL(blob);
                link.download = `statystyki-${lastPayload.meta.to.slice(0, 10)}.pdf`;
                link.click();
                setTimeout(() => URL.revokeObjectURL(link.href), 1000);
            })
            .catch(() => window.alert('Nie udało się utworzyć PDF. Spróbuj ponownie.'))
            .finally(() => { exportButton.disabled = false; });
    };
    exportButton.addEventListener('click', exportPdf);

    // ----------------------------------------------------------------- orchestration

    const syncForm = (meta) => {
        const preset = form.elements['preset'];
        if (preset) preset.value = meta.preset;
        const custom = meta.preset === 'custom';
        document.getElementById('stats-custom-range').hidden = !custom;
        form.elements['from'].value = meta.from;
        form.elements['to'].value = meta.to;
        const previous = meta.previous_from
            ? ` · porównanie z okresem ${formatDate(meta.previous_from)} – ${formatDate(meta.previous_to)}`
            : '';
        periodBox.textContent = `Okres: ${formatDate(meta.from)} – ${formatDate(meta.to)}${previous}`;
    };

    const render = (payload) => {
        lastPayload = payload;
        charts.forEach((chart) => chart.destroy());
        charts = [];
        syncForm(payload.meta);
        renderKpis(payload.kpis);
        const empty = payload.meta.record_count === 0;
        content.hidden = empty;
        emptyBox.hidden = !empty;
        exportButton.disabled = empty;
        if (empty) return;

        Chart.defaults.color = cssColor('--muted');
        Chart.defaults.borderColor = cssColor('--border');
        Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
        renderTrend(payload);
        renderPareto(payload);
        renderCosts(payload);
        renderMachineCosts(payload);
        renderTypes(payload);
        renderReliability(payload);
        renderMachineTable(payload);
        renderOverdue(payload);
    };

    const showError = (message) => {
        kpiBox.replaceChildren(create('div', 'stats-message is-error', message));
        content.hidden = true;
    };

    const load = () => {
        fetch(`${apiUrl}${window.location.search}`, { headers: { Accept: 'application/json' } })
            .then((response) => {
                if (!response.ok) throw new Error(`HTTP ${response.status}`);
                return response.json();
            })
            .then(render)
            .catch(() => showError('Nie udało się pobrać statystyk. Odśwież stronę lub spróbuj ponownie później.'));
    };

    // Filtry: zmiana pola od razu przeładowuje stronę z nowymi parametrami (zakres można zapisać w zakładce).
    form.addEventListener('change', (event) => {
        if (event.target.name === 'preset') {
            const custom = event.target.value === 'custom';
            document.getElementById('stats-custom-range').hidden = !custom;
            if (custom && !(form.elements['from'].value && form.elements['to'].value)) return;
        }
        if (event.target.name === 'from' || event.target.name === 'to') {
            if (!(form.elements['from'].value && form.elements['to'].value)) return;
        }
        form.requestSubmit();
    });
    form.addEventListener('submit', () => {
        // Puste lub nieistotne parametry nie powinny trafiać do adresu strony.
        const custom = form.elements['preset'].value === 'custom';
        [...form.elements].forEach((control) => {
            if (!control.name) return;
            if (!control.value || ((control.name === 'from' || control.name === 'to') && !custom)) control.disabled = true;
        });
    });

    // Wykresy czytają kolory z motywu – po przełączeniu jasny/ciemny rysujemy je od nowa.
    new MutationObserver(() => {
        if (lastPayload) render(lastPayload);
    }).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });

    load();
})();
