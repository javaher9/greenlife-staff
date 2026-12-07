/* Mount inside the executive room's shadow root. Preserve keyboard focus and the
 * selected reporting period when polling refreshes the underlying snapshot. */
function renderCentres(host, cards, clinic) {
  if (!Array.isArray(cards)) return;
  if (host.updateCentres) {
    host.updateCentres(cards, clinic);
    return;
  }
  function node(tag, cls, text) {
    const el = document.createElement(tag);
    el.className = cls;
    if (text !== undefined) el.textContent = text;
    return el;
  }
  const count = value => Number.isFinite(value) ? value.toLocaleString('en-US') : '—';
  const periods = {month: 'این ماه', all: 'از ابتدا تا امروز'};
  const statuses = {
    booked: 'در انتظار مراجعه', arrived: 'مراجعه کرده', completed: 'انجام‌شده',
    no_show: 'عدم مراجعه', cancelled: 'لغوشده',
  };
  let period = 'month';
  let selected = null;
  let snapshot = [];
  let operations;
  const header = node('div', 'gc-toolbar');
  const heading = node('div', 'gc-intro');
  const title = node('h2', 'gc-heading', 'مسیر مراجعه در مطب');
  heading.append(title, node('small', '', 'صف امروز هر مرکز · فرم اولیه در کال‌سنتر تکمیل می‌شود.'));
  const tabs = node('div', 'gc-periods');
  tabs.setAttribute('role', 'group');
  tabs.setAttribute('aria-label', 'بازه ثبت نوبت');
  tabs.append(node('span', 'gc-period-label', 'نوبت‌دهی مراکز'));
  const switches = new Map();
  Object.entries(periods).forEach(([key, label]) => {
    const button = node('button', 'gc-tab', label);
    button.type = 'button';
    button.onclick = () => { period = key; refresh(); };
    tabs.append(button);
    switches.set(key, button);
  });
  header.append(heading, tabs);
  const grid = node('div', 'gc-cards');
  const note = node('div', 'gc-scale');
  const detail = node('section', 'gc-detail');
  detail.id = 'centre-cohort-detail';
  detail.hidden = true;
  host.append(header, grid, note, detail);
  const cardsByName = new Map();
  function tank(key, label) {
    const face = node('span', 'gc-gauge gc-' + key);
    const glass = node('span', 'gc-glass');
    glass.setAttribute('aria-hidden', 'true');
    const chamber = node('span', 'gc-chamber');
    const liquid = node('span', 'gc-liquid');
    const spray = node('span', 'gc-spray');
    for (let i = 0; i < 4; i++) spray.append(node('i', 'gc-bubble'));
    liquid.append(spray);
    chamber.append(liquid);
    glass.append(chamber, node('i', 'gc-ticks'), node('i', 'gc-sheen'));
    const amount = node('strong', 'gc-count');
    face.append(glass, amount, node('span', 'gc-caption', label));
    return {face, liquid, amount};
  }
  // Linework is a location mark for each city, with no dependency on map services.
  const cityMarks = {
    'نیاوران': 'M2 30 17 18l5 4L39 5l7 10 5-4 21 19 M3 33l18-10 8 4 16-11 25 17 M21 34v-5h7v-6h4v11m4 0v-5h7v5m4 0v-8h5v8',
    'پونک': 'M1 26 17 16l8 4 14-10 12 8 9-3 11 10 M3 34h8V23h5v11h5V18h7v16h5V13h8v21h6V21h7v13h4v-8h7v8h6 M36 18v9m-12-6v5',
    'اصفهان': 'M1 32h70M3 26c18 0 21-1 34-4 10 3 20 4 32 4 M5 32v-8m6 8v-5q3-5 6 0v5m3 0v-6q3-6 6 0v6m4 0v-7q5-8 10 0v7m4 0v-6q3-6 6 0v6m4 0v-5q3-5 6 0v5m5 0v-8 M4 36q7-2 14 0t14 0 14 0 14 0 9 0',
  };
  function cityMark(name) {
    const namespace = 'http://www.w3.org/2000/svg';
    const icon = document.createElementNS(namespace, 'svg');
    icon.setAttribute('viewBox', '0 0 74 40');
    icon.setAttribute('class', 'gc-city');
    icon.setAttribute('aria-hidden', 'true');
    const line = document.createElementNS(namespace, 'path');
    line.setAttribute('d', cityMarks[name] || cityMarks['پونک']);
    icon.append(line);
    return icon;
  }
  function createCard(name, index) {
    const lane = node('article', 'gc-lane');
    lane.setAttribute('aria-label', name);
    lane.addEventListener('animationend', event => {
      if (event.animationName === 'gc-dispatch') lane.classList.remove('gc-arrival');
    });
    grid.append(lane);
    const button = node('button', 'gc-card');
    button.type = 'button';
    button.setAttribute('aria-controls', detail.id);
    button.style.setProperty('--gc-phase', (-1.6 * index) + 's');
    button.onclick = () => { selected = selected === name ? null : name; refresh(); };
    const head = node('span', 'gc-name', name);
    head.append(node('i', 'gc-chevron'));
    const identity = node('span', 'gc-identity');
    const pair = node('span', 'gc-pair');
    const registered = tank('registered', 'ثبت‌شده');
    const completed = tank('completed', 'انجام‌شده');
    pair.append(registered.face, completed.face);
    const devices = node('span', 'gc-device');
    const inventory = node('b', '');
    devices.append(node('span', '', 'دستگاه فعال'), inventory);
    const completion = node('span', 'gc-ratio');
    const meter = node('i', 'gc-ratio-meter');
    const ratio = node('bdi', '');
    completion.append(meter, ratio, node('span', '', 'انجام‌شده'));
    const presence = node('span', 'gc-presence');
    identity.append(cityMark(name), head, presence, devices, completion);
    button.append(identity, pair);
    const rail = node('section', 'gc-clinic');
    rail.setAttribute('aria-label', 'عملیات مطب ' + name);
    const sale = node('button', 'gc-sale');
    sale.type = 'button';
    const dial = document.createElementNS('http://www.w3.org/2000/svg','svg');
    dial.setAttribute('viewBox','0 0 110 62');
    dial.setAttribute('aria-hidden','true');
    // The needle and all three faces use the same monetary scale for today.
    dial.innerHTML = '<path d="M9 52a46 46 0 0 1 92 0" fill="none" stroke="#344b5a" stroke-width="9"/>' +
      '<path d="M9 52a46 46 0 0 1 92 0" fill="none" stroke="currentColor" stroke-width="3"/>' +
      Array.from({length:13}, (_,n)=>'<path d="M16 52h5" transform="rotate('+n*15+' 55 52)" stroke="#bfd1d5" stroke-width="1.4"/>').join('') +
      '<path class="gc-needle" d="m13 52 42-2.5v5z" fill="#e1f0f2"/><circle cx="55" cy="52" r="4.5" fill="#bfae89"/>';
    const amount = node('bdi','gc-money');
    const saleLabel = node('span','gc-sale-title','فروش امروز');
    const saleUnit = node('small','','میلیون تومان');
    sale.append(saleLabel, dial, amount, saleUnit);
    sale.onclick = () => { selected=name; refresh(); detail.scrollIntoView({block:'nearest'}); };
    lane.append(button, rail, sale);
    return {lane, rail, sale, amount, dial, presence, button, registered, completed, inventory, completion, meter, ratio};
  }
  function setGauge(gauge, value, scale) {
    gauge.amount.textContent = count(value);
    gauge.liquid.style.height = ((scale && value ? 100 * value / scale : 0)) + '%';
    gauge.liquid.hidden = !value;
  }
  function showDetails(card) {
    detail.replaceChildren();
    detail.hidden = !card;
    if (!card) return;
    detail.setAttribute('aria-label', 'جزئیات نوبت‌دهی ' + card.name);
    detail.append(node('h3', '', card.name + ' · ' + periods[period]));
    if (!card.available) {
      detail.append(node('p', '', 'اطلاعات این مرکز در محدودهٔ انتخابی در دسترس نیست.'));
      return;
    }
    const metrics = node('dl', 'gc-metrics');
    for (const [key, label] of Object.entries(statuses)) {
      const group = node('div', '');
      group.append(node('dt', '', label), node('dd', '', count(card[period][key])));
      metrics.append(group);
    }
    detail.append(metrics);
    const money = document.createElement('p');
    money.textContent = 'فروش امروز · ' + (Number.isFinite(card.salesToday)
      ? count(card.salesToday) + ' میلیون تومان، بر اساس دریافتی‌های تأییدشدهٔ امروز' : 'در دسترس نیست');
    detail.append(money);
    const links = node('div', 'gc-detail-foot');
    links.append(node('span', '', 'دستگاه فعال بر اساس فهرست تجهیزات مرکز' + (card.devices === null ? ' · موجودی ثبت نشده' : '')));
    for (const entry of card.schedules || []) {
      const link = node('a', '', 'تقویم ' + entry.label);
      link.href = entry.url;
      links.append(link);
    }
    detail.append(links);
  }
  function refresh() {
    const scale = Math.max(0, ...snapshot.filter(c => c.available).map(c => c[period].total));
    for (const [key, button] of switches) button.setAttribute('aria-pressed', String(key === period));
    const maximumSale = Math.max(1, ...snapshot.map(c=>c.salesToday ?? 0));
    const interval = 10 ** Math.floor(Math.log10(maximumSale));
    const saleScale = Math.ceil(maximumSale/interval)*interval;
    const names = new Set(snapshot.map(c => c.name));
    for (const [name, el] of cardsByName) {
      if (!names.has(name)) { el.lane.remove(); cardsByName.delete(name); }
    }
    if (!names.has(selected)) selected = null;
    snapshot.forEach((card, index) => {
      if (!cardsByName.has(card.name)) cardsByName.set(card.name, createCard(card.name, index));
      const el = cardsByName.get(card.name);
      const state = card.receptionPresent == null ? 'unknown' : card.receptionPresent > 0 ? 'present' : 'absent';
      const wasOn = el.lane.dataset.presence === 'present';
      el.lane.dataset.presence = state;
      el.presence.textContent = state === 'present' ? count(card.receptionPresent) + ' منشی حاضر'
        : state === 'absent' ? 'بدون منشی حاضر' : 'حضور منشی نامشخص';
      const transfer = Date.parse(card.lastReferral);
      if (state !== 'present') {
        el.lane.classList.remove('gc-arrival');
      } else if (wasOn && Number.isFinite(transfer) && el.watermark !== undefined && transfer > el.watermark && !host.closest('.motion-paused')) {
        el.lane.classList.add('gc-arrival');
      }
      el.watermark = Math.max(el.watermark || 0, transfer || 0);
      renderClinicRail(el.rail, card, operations);
      const knownSale = Number.isFinite(card.salesToday);
      el.amount.textContent = count(card.salesToday);
      el.sale.title = knownSale ? 'مقیاس مشترک عقربه‌ها از 0 تا ' + count(saleScale) + ' میلیون تومان' : 'آمار فروش در دسترس نیست';
      el.sale.setAttribute('aria-label', 'فروش امروز ' + card.name + ' · ' + (knownSale ? count(card.salesToday) + ' میلیون تومان' : 'نامشخص'));
      const needle = el.dial.querySelector('.gc-needle');
      needle.style.visibility = knownSale ? '' : 'hidden';
      needle.setAttribute('transform', 'rotate(' + (180 * (card.salesToday ?? 0) / saleScale) + ' 55 52)');
      el.button.setAttribute('aria-expanded', String(card.name === selected));
      el.button.classList.toggle('gc-unavailable', !card.available);
      setGauge(el.registered, card.available ? card[period].total : null, scale);
      setGauge(el.completed, card.available ? card[period].completed : null, scale);
      const cohort = card[period];
      const hasRate = card.available && cohort.total > 0;
      el.completion.hidden = !hasRate;
      if (hasRate) {
        const percent = Math.round(100 * cohort.completed / cohort.total) + '%';
        el.ratio.textContent = percent;
        el.meter.style.setProperty('--completion', percent);
      }
      el.inventory.textContent = Number.isFinite(card.devices) ? count(card.devices) : 'نامشخص';
    });
    note.textContent = !snapshot.length ? 'مرکزی در محدودهٔ دسترسی شما برای این گزارش ثبت نشده است.' :
      'مبنای هر دو مخزن، تاریخ ثبت نوبت است.' + (scale ? ' مقیاس مشترک این بازه از 0 تا ' + count(scale) + ' نوبت است.' : '');
    showDetails(snapshot.find(card => card.name === selected));
  }
  host.updateCentres = (next, nextStages) => {
    snapshot = next;
    operations = nextStages;
    refresh();
  };
  host.updateCentres(cards, clinic);
}
