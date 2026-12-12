(() => {
  'use strict';
  const panel = document.getElementById('flower-comparison');
  if (!panel) return;

  const content = document.getElementById('fc-content');
  const message = document.getElementById('fc-message');
  const retry = document.getElementById('fc-retry');
  const table = document.getElementById('fc-table');
  const form = document.getElementById('al-filters');
  const archive = document.getElementById('al-scroll');
  const number = new Intl.NumberFormat('fa-IR');
  const percent = new Intl.NumberFormat('fa-IR', { style: 'percent', maximumFractionDigits: 1 });
  const num = value => number.format(value);
  const pct = value => percent.format(value);
  const fraction = (value, total) => total ? value / total : 0;
  const dateText = value => value.replace(/\d/g, digit => '۰۱۲۳۴۵۶۷۸۹'[digit]);
  let period = 'week', mode = 'count', sortBy = 'rate', direction = -1;
  let controller, report, rows;

  function node(tag, className = '', label = '') {
    const element = document.createElement(tag);
    element.className = className;
    element.textContent = label;
    return element;
  }

  function action(className, label, { flower = '', status = '', count }) {
    const button = node('button', `fc-control ${className}`, label);
    button.type = 'button';
    button.dataset.drill = '';
    button.dataset.flower = flower;
    button.dataset.state = status;
    button.disabled = count === 0;
    return button;
  }

  function dot(status) {
    const element = node('i', 'fc-dot');
    element.dataset.tone = status;
    element.setAttribute('aria-hidden', 'true');
    return element;
  }

  function flowerAction(row) {
    const button = action('fc-flower', '', { flower: row.id, count: row.total });
    const avatar = node('span', 'fc-avatar', row.name[0]);
    avatar.setAttribute('aria-hidden', 'true');
    const label = node('span', '', row.name);
    label.title = row.name;
    button.append(avatar, label);
    return button;
  }

  function renderMetrics(totals) {
    const metrics = [
      { state: 'total', label: 'لید دریافتی', icon: '▤', caption: `بین ${num(rows.length)} گل` },
      { state: 'new', label: 'جدیدِ باقی‌مانده', icon: '◷', caption: `${pct(fraction(totals.new, totals.total))} از لیدهای دریافتی` },
      { state: 'booked', label: 'دارای نوبت ثبت‌شده', icon: '▦', caption: `${pct(totals.rate)} نرخ نوبت‌دهی تیم` },
      { state: 'no_answer', label: 'پاسخ نداد', icon: '◌', caption: `${pct(fraction(totals.no_answer, totals.total))} از لیدهای دریافتی` },
    ];
    document.getElementById('fc-kpis').replaceChildren(...metrics.map(metric => {
      const count = totals[metric.state];
      const button = action('fc-kpi', '', { status: metric.state === 'total' ? '' : metric.state, count });
      button.dataset.tone = metric.state;
      const top = node('span', 'fc-kpi-top', metric.label);
      const icon = node('i', 'fc-icon', metric.icon);
      icon.setAttribute('aria-hidden', 'true');
      top.append(icon);
      button.append(top, node('strong', 'fc-number', num(count)), node('span', 'fc-caption', metric.caption));
      return button;
    }));
  }

  function renderChart() {
    document.getElementById('fc-chart-hint').textContent = mode === 'share'
      ? 'طول هر بخش، سهم آن وضعیت از لیدهای همان گل است.'
      : 'برای دیدن لیدها، روی بخش رنگی نوار بزنید.';
    document.getElementById('fc-legend').replaceChildren(...report.statuses.map(status => {
      const item = node('li');
      item.append(dot(status.id), document.createTextNode(status.label));
      return item;
    }));
    const ranked = [...rows].sort((a, b) => b.total - a.total);
    const peak = ranked[0]?.total || 0;
    const bars = ranked.map(row => {
      const bar = node('div', 'fc-bar');
      const track = node('div', 'fc-track');
      const segments = node('div', 'fc-segments');
      const scale = mode === 'share' ? Number(row.total > 0) : fraction(row.total, peak);
      segments.style.width = `${scale * 100}%`;
      for (const status of report.statuses) {
        const count = row[status.id];
        if (!count) continue;
        const segment = action('fc-segment', '', { flower: row.id, status: status.id, count });
        segment.dataset.tone = status.id;
        segment.style.setProperty('--size', count);
        segment.title = `${row.name}، ${status.label}، ${num(count)} لید (${pct(fraction(count, row.total))})`;
        segment.setAttribute('aria-label', segment.title);
        segments.append(segment);
      }
      track.append(segments);
      bar.append(flowerAction(row), track, node('span', 'fc-bar-total', num(row.total)));
      return bar;
    });
    document.getElementById('fc-bars').replaceChildren(...bars);
  }

  function insight(row, status, title, value, caption) {
    const button = action('fc-insight', '', { flower: row?.id, status, count: row?.[status] || 0 });
    button.dataset.tone = status;
    const main = node('span', 'fc-insight-main', row?.name || '—');
    main.append(node('b', '', value));
    button.append(node('span', '', title), main, node('span', '', caption));
    return button;
  }

  function renderInsights() {
    const best = [...rows].filter(row => row.booked).sort((a, b) => b.rate - a.rate || b.total - a.total)[0];
    const queue = [...rows].filter(row => row.new).sort((a, b) => b.new - a.new)[0];
    document.getElementById('fc-insight-cards').replaceChildren(
      insight(best, 'booked', 'بالاترین نرخ نوبت‌دهی', best ? pct(best.rate) : '', best ? `${num(best.booked)} دارای نوبت از ${num(best.total)} لید` : 'در این بازه نوبتی ثبت نشده است.'),
      insight(queue, 'new', 'بیشترین لیدِ جدید باقی‌مانده', queue ? `${num(queue.new)} لید` : '', queue ? `${pct(fraction(queue.new, queue.total))} از لیدهای دریافتی این گل` : 'در این بازه لید جدیدی باقی نمانده است.'),
    );
  }

  function renderTable(totals) {
    const columns = [
      { id: 'name', label: 'گل' }, { id: 'total', label: 'دریافتی' },
      ...report.statuses, { id: 'rate', label: 'نرخ نوبت‌دهی' },
    ];
    const head = node('tr');
    for (const column of columns) {
      const cell = node('th');
      cell.scope = 'col';
      const button = node('button', 'fc-control fc-sort');
      button.type = 'button';
      button.dataset.sort = column.id;
      if (report.statuses.includes(column)) button.append(dot(column.id));
      button.append(document.createTextNode(column.label));
      if (sortBy === column.id) {
        cell.setAttribute('aria-sort', direction === -1 ? 'descending' : 'ascending');
        const arrow = node('span', 'fc-sort-arrow', direction === -1 ? '↓' : '↑');
        arrow.setAttribute('aria-hidden', 'true');
        button.append(arrow);
      }
      cell.append(button);
      head.append(cell);
    }
    table.tHead.replaceChildren(head);
    const maxima = Object.fromEntries(report.statuses.map(({ id }) => [id, Math.max(1, ...rows.map(row => row[id]))]));
    const ranked = [...rows].sort((a, b) => {
      const difference = sortBy === 'name' ? a.name.localeCompare(b.name, 'fa') : a[sortBy] - b[sortBy];
      return direction * difference || b.total - a.total || a.name.localeCompare(b.name, 'fa');
    });
    table.tBodies[0].replaceChildren(...ranked.map(row => {
      const tr = node('tr');
      const name = node('th');
      name.scope = 'row';
      name.append(flowerAction(row));
      tr.append(name);
      for (const column of columns.slice(1)) {
        const key = column.id;
        const status = key === 'rate' ? 'booked' : key === 'total' ? '' : key;
        const count = key === 'rate' ? row.booked : row[key];
        const button = action('fc-cell', key === 'rate' ? pct(row.rate) : num(count), { flower: row.id, status, count });
        button.setAttribute('aria-label', `${row.name}، ${column.label}، ${button.textContent}`);
        if (key in maxima && count) {
          button.dataset.tone = key;
          button.style.setProperty('--cell-bg', `color-mix(in srgb, var(--tone) ${8 + 24 * count / maxima[key]}%, transparent)`);
          button.style.setProperty('--cell-color', 'color-mix(in srgb, var(--tone) 60%, white)');
        }
        if (key === 'rate') button.style.setProperty('--cell-color', '#aef4e2');
        const cell = node('td');
        cell.append(button);
        tr.append(cell);
      }
      return tr;
    }));
    const footer = node('tr');
    const label = node('th', '', 'جمع تیم');
    label.scope = 'row';
    footer.append(label, ...columns.slice(1).map(({ id }) => node('td', '', id === 'rate' ? pct(totals.rate) : num(totals[id]))));
    table.tFoot.replaceChildren(footer);
  }

  function teamTotals() {
    const keys = ['total', 'booked', ...report.statuses.map(({ id }) => id)];
    const totals = Object.fromEntries(keys.map(key => [key, rows.reduce((sum, row) => sum + row[key], 0)]));
    totals.rate = fraction(totals.booked, totals.total);
    return totals;
  }

  async function loadPeriod() {
    controller?.abort();
    const request = new AbortController();
    controller = request;
    panel.querySelectorAll('[data-period]').forEach(button => button.setAttribute('aria-pressed', button.dataset.period === period));
    content.inert = true;
    retry.hidden = true;
    message.hidden = false;
    message.textContent = 'در حال دریافت آمار گل‌ها…';
    try {
      const response = await fetch(`${panel.dataset.endpoint}?period=${encodeURIComponent(period)}`, {
        signal: request.signal, credentials: 'same-origin', headers: { Accept: 'application/json' },
      });
      if (response.redirected) throw new Error('نشست شما پایان یافته است. صفحه را دوباره باز کنید.');
      if (!response.ok) throw new Error('دریافت آمار ممکن نشد. دوباره تلاش کنید.');
      const result = await response.json();
      if (controller !== request) return;
      report = result;
      rows = report.flowers.map(flower => ({
        ...flower, rate: fraction(flower.booked, flower.total),
        ...Object.fromEntries(report.statuses.map(({ id }) => [id, flower.states[id] || 0])),
      }));
      const range = report.from === report.to ? dateText(report.to) : `${dateText(report.from)} تا ${dateText(report.to)}`;
      document.getElementById('fc-date').textContent = report.from ? range : 'همهٔ تاریخ‌ها';
      document.getElementById('fc-team').textContent = `${num(rows.length)} گل کال‌سنتر`;
      const totals = teamTotals();
      renderMetrics(totals);
      renderChart();
      renderInsights();
      renderTable(totals);
      content.hidden = false;
      message.hidden = totals.total > 0;
      message.textContent = totals.total ? '' : 'در این بازه لیدی به گل‌های کال‌سنتر اختصاص ندارد.';
    } catch (error) {
      if (request.signal.aborted || controller !== request) return;
      document.getElementById('fc-date').textContent = '';
      content.hidden = true;
      message.textContent = error.message;
      retry.hidden = false;
    } finally {
      if (controller === request) content.inert = false;
    }
  }

  function applyArchiveFilters(button) {
    const sort = form.elements.namedItem('sort').value;
    form.reset(); // The archive already reloads once after its reset event.
    const filters = { scope: 'flowers', flower: button.dataset.flower, state: button.dataset.state, from: report.from, to: report.to, sort };
    for (const [name, value] of Object.entries(filters)) form.elements.namedItem(name).value = value;
    form.scrollIntoView({ block: 'start' });
    archive.focus({ preventScroll: true });
  }

  panel.addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button) return;
    if (button.dataset.period) {
      period = button.dataset.period;
      loadPeriod();
    } else if (button.dataset.mode) {
      mode = button.dataset.mode;
      panel.querySelectorAll('[data-mode]').forEach(item => item.setAttribute('aria-pressed', item.dataset.mode === mode));
      renderChart();
    } else if (button.dataset.sort) {
      const key = button.dataset.sort;
      direction = key === sortBy ? -direction : key === 'name' ? 1 : -1;
      sortBy = key;
      renderTable(teamTotals());
      table.tHead.querySelector(`[data-sort="${key}"]`).focus({ preventScroll: true });
    } else if ('drill' in button.dataset && report) {
      applyArchiveFilters(button);
    }
  });
  retry.addEventListener('click', loadPeriod);
  document.getElementById('al-refresh').addEventListener('click', loadPeriod);
  document.addEventListener('call-plaque-saved', event => {
    if (event.detail?.action === 'finalize') loadPeriod();
  });
  loadPeriod();
})();
