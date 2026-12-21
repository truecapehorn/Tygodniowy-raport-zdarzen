(() => {
    const collator = new Intl.Collator('pl', {numeric: true, sensitivity: 'base'});

    document.querySelectorAll('.parts-sortable').forEach(table => {
        const body = table.tBodies[0];
        const headers = Array.from(table.tHead.rows[0].cells);
        if (!body) return;

        function sortBy(columnIndex, direction) {
            const header = headers[columnIndex];
            const numeric = header.dataset.sortType === 'number';
            const multiplier = direction === 'asc' ? 1 : -1;
            const rows = Array.from(body.rows).map((row, index) => ({
                row,
                index,
                value: row.cells[columnIndex]?.dataset.sortValue ?? row.cells[columnIndex]?.textContent.trim() ?? ''
            }));

            rows.sort((left, right) => {
                if (!left.value || !right.value) {
                    if (!left.value && !right.value) return left.index - right.index;
                    return left.value ? -1 : 1;
                }
                const comparison = numeric
                    ? Number(left.value) - Number(right.value)
                    : collator.compare(left.value, right.value);
                return comparison === 0 ? left.index - right.index : comparison * multiplier;
            });
            rows.forEach(({row}) => body.appendChild(row));

            table.dataset.sortColumn = String(columnIndex);
            table.dataset.sortDirection = direction;
            headers.forEach((item, index) => {
                const active = index === columnIndex;
                item.setAttribute(
                    'aria-sort',
                    active ? (direction === 'asc' ? 'ascending' : 'descending') : 'none'
                );
                const indicator = item.querySelector('.parts-sort-button span');
                if (indicator) indicator.textContent = active ? (direction === 'asc' ? '↑' : '↓') : '↕';
            });
        }

        table.querySelectorAll('.parts-sort-button').forEach(button => {
            button.addEventListener('click', () => {
                const columnIndex = headers.indexOf(button.closest('th'));
                const isCurrentColumn = Number(table.dataset.sortColumn) === columnIndex;
                const direction = isCurrentColumn && table.dataset.sortDirection === 'asc'
                    ? 'desc'
                    : 'asc';
                sortBy(columnIndex, direction);
            });
        });
    });
})();
