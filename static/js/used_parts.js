// Wybór zużytych części w formularzu nowego rekordu i w modalach edycji.
window.UsedParts = (() => {
    const el = (tag, props = {}, ...children) => {
        const node = Object.assign(document.createElement(tag), props);
        node.append(...children);
        return node;
    };

    // box: kontener; machineIds: id pól [maszyna, typ, numer]; initial: record.used_parts
    function mount(box, machineIds, initial = [], onChange = () => {}) {
        const inputs = machineIds.map(id => document.getElementById(id));
        const used = new Map(initial.filter(i => i.part_id).map(i => [i.part_id, i.quantity]));
        const rows = initial.filter(i => i.part_id || i.new_name).map(i => ({ ...i }));
        let catalog = [];
        const list = el('div');
        const value = () => rows.filter(r => r.part_id || (r.new_name || '').trim()).map(r =>
            r.new_name !== undefined ? { new_name: r.new_name.trim() } : { part_id: r.part_id, quantity: r.quantity });
        const changed = () => onChange(value());

        function select(row) {
            const node = el('select', { ariaLabel: 'Część z katalogu' }, el('option', { value: '', textContent: '— wybierz część —' }));
            const groups = [['Części tej maszyny', true], ['Pozostałe maszyny', false]];
            for (const [label, own] of groups) {
                const parts = catalog.filter(p => Boolean(p.own) === own);
                if (!parts.length) continue;
                const group = el('optgroup', { label });
                for (const p of parts) {
                    const mine = used.has(p.id) ? `, w tym rekordzie: ${used.get(p.id)}` : '';
                    const low = p.quantity <= p.min_quantity ? ' ⚠' : '';
                    group.append(el('option', {
                        value: p.id,
                        textContent: `${p.name}${p.sku ? ` [${p.sku}]` : ''} — stan: ${p.quantity} ${p.unit}${mine}${low}${own ? '' : ` (${p.machine_name})`}`,
                    }));
                }
                node.append(group);
            }
            node.value = row.part_id || '';
            node.addEventListener('change', () => { row.part_id = Number(node.value) || null; changed(); });
            return node;
        }

        function render() {
            list.replaceChildren(...rows.map((row, index) => {
                const remove = el('button', { type: 'button', className: 'btn btn-outline btn-danger btn-sm', textContent: '×', title: 'Usuń pozycję' });
                remove.addEventListener('click', () => { rows.splice(index, 1); render(); changed(); });
                if (row.new_name !== undefined) {
                    const name = el('input', { type: 'text', value: row.new_name, placeholder: 'Nazwa nowej części (zapisze się w katalogu ze stanem 0)' });
                    name.addEventListener('input', () => { row.new_name = name.value; changed(); });
                    return el('div', { className: 'used-part-row' }, name, remove);
                }
                const quantity = el('input', { type: 'number', min: '0.001', step: 'any', value: row.quantity ?? 1, ariaLabel: 'Zużyta ilość' });
                quantity.addEventListener('input', () => { row.quantity = quantity.value; changed(); });
                return el('div', { className: 'used-part-row' }, select(row), quantity, remove);
            }));
        }

        const addButton = (text, row) => {
            const button = el('button', { type: 'button', className: 'btn btn-outline btn-sm', textContent: text });
            button.addEventListener('click', () => { rows.push(row()); render(); changed(); });
            return button;
        };
        box.replaceChildren(
            el('div', { className: 'card-title', textContent: 'Zużyte części z magazynu' }), list,
            el('div', { className: 'used-part-actions' },
                addButton('+ Część z katalogu', () => ({ part_id: null, quantity: 1 })),
                addButton('+ Nowa część do katalogu', () => ({ new_name: '' }))));

        async function load() {
            const [name, type, serial] = inputs.map(i => i.value);
            const params = new URLSearchParams({ machine_name: name, machine_type: type, serial_number: serial });
            const response = await fetch(`/api/parts?${params}`);
            if (response.ok) { catalog = await response.json(); render(); }
        }
        inputs.forEach(input => input.addEventListener('change', load));
        render();
        changed();
        load();
        return { value };
    }

    // Czytelna lista zużycia w podglądzie zdarzenia.
    function view(container, items) {
        if (!items || !items.length) {
            container.classList.add('u-display-none');
            return;
        }
        container.classList.remove('u-display-none');
        container.replaceChildren(
            el('div', { className: 'dl', textContent: 'Części zużyte z magazynu' }),
            el('div', { className: 'dv' }, el('ul', {}, ...items.map(i => {
                const sku = i.sku ? ` (SKU: ${i.sku})` : '';
                return el('li', { textContent: `${i.part_name}${sku} — ${i.quantity} ${i.unit}` });
            }))));
    }
    return { mount, view };
})();
