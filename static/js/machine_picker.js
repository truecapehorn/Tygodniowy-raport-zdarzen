document.querySelectorAll('.machine-picker-widget').forEach(widget => {
    const dialog = widget.querySelector('dialog');
    const openButton = widget.querySelector('.machine-picker-open');
    const cancelButton = widget.querySelector('.machine-picker-cancel');
    const applyButton = widget.querySelector('.machine-picker-apply');
    const search = dialog.querySelector('input[type="search"]');
    const summary = widget.querySelector('.machine-picker-summary');
    const controls = Array.from(dialog.querySelectorAll('input[type="checkbox"], input[type="radio"]'));
    const options = Array.from(dialog.querySelectorAll('.machine-picker-option'));
    const multiple = widget.dataset.multiple === 'true';
    let selectionBeforeOpen = new Set();
    let keepChanges = false;

    const selectedControls = () => controls.filter(control => control.checked);
    const updateSummary = () => {
        const selected = selectedControls();
        openButton.textContent = multiple
            ? `Wybierz maszyny (${selected.length})`
            : selected.length ? 'Zmień maszynę' : 'Wybierz maszynę';
        summary.replaceChildren();
        if (!selected.length) {
            const empty = document.createElement('span');
            empty.className = 'text-muted';
            empty.textContent = multiple ? 'Nie wybrano maszyn.' : 'Nie wybrano maszyny.';
            summary.append(empty);
            return;
        }
        for (const control of selected) {
            const tag = document.createElement('span');
            tag.className = 'machine-picker-tag';
            tag.textContent = control.closest('.machine-picker-option').querySelector('span').textContent.trim();
            summary.append(tag);
        }
    };
    const filterOptions = () => {
        const query = search.value.trim().toLocaleLowerCase();
        options.forEach(option => {
            option.hidden = !option.textContent.toLocaleLowerCase().includes(query);
        });
    };

    openButton.addEventListener('click', () => {
        selectionBeforeOpen = new Set(selectedControls().map(control => control.value));
        keepChanges = false;
        search.value = '';
        filterOptions();
        dialog.showModal();
        openButton.setAttribute('aria-expanded', 'true');
        search.focus();
    });
    cancelButton.addEventListener('click', () => dialog.close());
    applyButton.addEventListener('click', () => {
        keepChanges = true;
        dialog.close();
    });
    dialog.addEventListener('close', () => {
        if (!keepChanges) {
            controls.forEach(control => {
                control.checked = selectionBeforeOpen.has(control.value);
            });
        }
        keepChanges = false;
        openButton.setAttribute('aria-expanded', 'false');
        updateSummary();
        openButton.focus();
    });
    search.addEventListener('input', filterOptions);
    search.addEventListener('keydown', event => {
        if (event.key === 'Enter') event.preventDefault();
    });
    if (!multiple) {
        widget.closest('form').addEventListener('submit', event => {
            if (selectedControls().length) return;
            event.preventDefault();
            if (!dialog.open) {
                selectionBeforeOpen = new Set();
                keepChanges = false;
                search.value = '';
                filterOptions();
                dialog.showModal();
                openButton.setAttribute('aria-expanded', 'true');
            }
            search.focus();
        });
    }
    updateSummary();
});
