(function () {
  'use strict';

  const number = new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 });
  const clock = new Intl.DateTimeFormat('fa-IR-u-nu-latn', { timeZone: 'Asia/Tehran', hour: '2-digit', minute: '2-digit' });
  const instruments = {
    booked: '<ellipse cx="36" cy="51" rx="27" ry="5" fill="url(#op-steel)"/><path d="M13 46q1-23 23-24 19 0 23 24z" fill="url(#op-gold)"/><path d="M18 40q4-12 15-14" fill="none" stroke="#fff2ce" stroke-width="2.5"/><path d="M34 22v-6h4v6" fill="url(#op-gold)"/><ellipse cx="36" cy="15" rx="6.5" ry="3.5" fill="url(#op-gold)"/><path d="M10 46h52l-3 5H13z" fill="url(#op-gold)"/>',
    scan: '<path d="m13 47 36-5 14 8-39 6z" fill="url(#op-steel)"/><path d="M13 47v5l11 7 39-6v-3l-39 6z" fill="#385264"/><path d="M31 46l4-28 5 1-4 27z" fill="url(#op-steel)"/><g transform="rotate(6 38 18)"><rect x="26" y="8" width="27" height="21" rx="5" fill="url(#op-steel)"/><rect x="29" y="11" width="20" height="14" rx="2" fill="#09252f"/><path d="M31 19h4l2-4 3 8 2-5h5" stroke="#7bfce4" fill="none" stroke-width="1.6"/></g><path d="m19 47 9-1m13-2 9-1" stroke="#9fe9ea" stroke-width="2" stroke-linecap="round"/>',
    doctor: '<path d="M16 12c-8 18 1 26 11 27 13 0 18-12 18-23" fill="none" stroke="#213f49" stroke-width="6"/><path d="M17 11c-8 17 0 26 10 26 12 0 16-12 17-22m-17 22c-1 24 31 25 29 4" fill="none" stroke="url(#op-steel)" stroke-linecap="round" stroke-width="4.5"/><path d="M18 11l4-1m20 5 1-4" stroke="url(#op-gold)" stroke-width="5" stroke-linecap="round"/><ellipse cx="55" cy="37" rx="8" ry="7" fill="url(#op-gold)"/><ellipse cx="55" cy="36" rx="4.5" ry="4" fill="url(#op-teal)"/>',
    consultant: '<path d="M53 23c11 1 17 8 15 16-1 5-5 9-11 11l2 7-10-6c-10 0-18-7-19-15z" fill="url(#op-steel)"/><path d="M27 9C14 9 6 17 7 27c1 6 5 10 10 13l-2 8 13-7c14 0 25-8 24-17C51 14 41 8 27 9z" fill="url(#op-teal)"/><path d="M13 20c5-6 12-8 21-7" fill="none" stroke="#d3fff3" stroke-width="2" stroke-linecap="round"/><g fill="#eafffc"><circle cx="19" cy="25" r="2"/><circle cx="28" cy="25" r="2"/><circle cx="37" cy="25" r="2"/></g>',
    payment: '<g transform="rotate(-5 36 33)"><rect x="12" y="15" width="48" height="41" rx="6" fill="url(#op-steel)"/><rect x="16" y="19" width="39" height="31" rx="3" fill="#163a44"/><path d="M16 27h40" stroke="#9cd5cd" stroke-width="2"/><path d="M24 12v8m24-8v8" stroke="url(#op-gold)" stroke-width="5" stroke-linecap="round"/><path d="m25 39 7 6 13-13" stroke="url(#op-teal)" stroke-width="5" fill="none" stroke-linecap="round" stroke-linejoin="round"/></g>',
  };
  const finishes = {
    gold: ['#fff4c4','#e1b574','#826139','#443726'],
    teal: ['#e6fff7','#9ad6d3','#41989c','#28565c'],
    steel: ['#e0f2f5','#8fa6b2','#425564','#21323f'],
    ceramic: ['#fff9e6','#e0dbc8','#b8b6a8','#76817e'],
  };
  const svgNS = 'http://www.w3.org/2000/svg';

  function el(parent, tag, cls, text) {
    const child = document.createElement(tag);
    if (cls) child.className = cls;
    if (text != null) child.textContent = text;
    parent.append(child);
    return child;
  }

  function svg(parent, box, html, cls) {
    const icon = document.createElementNS(svgNS, 'svg');
    icon.setAttribute('aria-hidden', 'true');
    icon.setAttribute('viewBox', box);
    if (cls) icon.setAttribute('class', cls);
    icon.innerHTML = html; // Only trusted, constant instrument artwork is inserted here.
    parent.append(icon);
    return icon;
  }

  function rotor(parent) {
    const blade = '<path d="M16 6c4 0 7 2 7 5-3-1-5 0-7 3-2-1-2-5 0-8z"/>';
    let blades = '';
    for (let angle = 0; angle < 360; angle += 60) {
      blades += '<g transform="rotate(' + angle + ' 16 16)">' + blade + '</g>';
    }
    svg(parent, '0 0 32 32', '<circle cx="16" cy="16" r="13" fill="#101e28" stroke="#405562"/><g class="ops-impeller">' + blades + '</g><circle cx="16" cy="16" r="2.5" fill="#eaffff"/>', 'ops-rotor');
  }

  function installFinishes(root) {
    if (root.querySelector('.ops-definitions')) return;
    const definitions = Object.entries(finishes).map(([name, colors]) =>
      '<linearGradient id="op-' + name + '" x2=".8" y2="1">' + colors.map((color, i) =>
        '<stop offset="' + [0, .31, .72, 1][i] + '" stop-color="' + color + '"/>').join('') +
      '</linearGradient>').join('');
    svg(root.querySelector('#centre-floor'), '0 0 0 0', '<defs>' + definitions + '</defs>', 'ops-definitions');
  }

  function showStaff(ui, branches) {
    ui.staff.replaceChildren();
    let total = 0, recorded = 0, pending = 0;
    for (const branch of branches) {
      if (!branch.daya) continue;
      total += branch.daya.total;
      recorded += branch.daya.recorded;
      pending += branch.daya.pending;
    }
    if (!branches.length || !branches.some(branch => branch.daya)) {
      ui.staff.hidden = true;
      return;
    }
    ui.staff.hidden = false;
    el(ui.staff, 'strong', '', 'دایا و تیم مطب · امروز');
    el(ui.staff, 'p', 'ops-daya-total', number.format(recorded) + ' ثبت بررسی از ' +
      number.format(total) + ' ویزیت تکمیل‌شده · ' + number.format(pending) + ' در انتظار');
    const cards = el(ui.staff, 'div', 'ops-staff-grid');
    for (const branch of branches) {
      for (const person of branch.staff || []) {
        const card = el(cards, 'div', 'ops-staff-card');
        card.dataset.present = person.present ? 'yes' : 'no';
        el(card, 'b', '', person.name);
        el(card, 'small', '', person.role + (branches.length > 1 ? ' · ' + branch.name : ''));
        el(card, 'small', 'ops-staff-presence', person.present ? 'حاضر در شیفت' : 'حضور فعلی ثبت نشده');
        if (person.actions != null) el(card, 'small', '', number.format(person.actions) + ' ' + person.action_label);
      }
    }
    if (!cards.childElementCount) el(ui.staff, 'small', '', 'حضور یا عملیات ثبت‌شدهٔ پرسنل در این شیفت دیده نشد.');
  }

  function showDetail(ui) {
    const stage = ui.stops.get(ui.selected);
    ui.detail.hidden = !stage;
    for (const stop of ui.stops.values()) stop.button.setAttribute('aria-expanded', String(stop === stage));
    if (!stage) return;
    ui.detail.replaceChildren();
    el(ui.detail, 'strong', '', stage.info.label + ' · ' + ui.name);
    el(ui.detail, 'p', '', stage.info.detail);
    el(ui.detail, 'small', '', stage.count == null ? 'وضعیت صف نامشخص است.' : 'در صف این مرحله ' + number.format(stage.count) + ' نفر');
    if (stage.latest) el(ui.detail, 'small', '', 'آخرین تحویل ثبت‌شده · ' + clock.format(new Date(stage.latest)));
    for (const schedule of ui.schedules) {
      const url = new URL(schedule.url, location.href);
      url.searchParams.set('date', ui.day);
      const a = el(ui.detail, 'a', '', 'نوبت‌های امروز ' + schedule.label);
      a.href = url.href;
    }
  }

  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)');
  function canMove(ui) {
    return !document.hidden && !reduced.matches && ui.running && !ui.rail.closest('[data-stale]');
  }

  // Move between the two actual station anchors, also when an online visit skips scanning.
  function packet(ui, source, target, delay, demo) {
    const from = ui.stops.get(source), to = ui.stops.get(target);
    if (!from || !to || !canMove(ui)) return;
    const track = ui.track.getBoundingClientRect();
    const centre = stop => {
      const box = stop.button.getBoundingClientRect();
      return box.left + box.width / 2 - track.left;
    };
    const start = centre(from), end = centre(to);
    const bead = el(ui.track, 'i', 'cj-bead');
    bead.dataset.source = source;
    bead.dataset.target = target;
    bead.dataset.kind = demo ? 'guide' : 'handoff';
    const travel = bead.animate([
      {transform:'translateX(' + start + 'px)', opacity:0},
      {opacity:1, offset:0.12}, {opacity:1, offset:0.84},
      {transform:'translateX(' + end + 'px)', opacity:0},
    ], {duration:880, delay, easing:'ease-in-out', fill:'none'});
    travel.oncancel = () => bead.remove();
    travel.onfinish = () => {
      bead.remove();
      if (canMove(ui)) to.button.animate([{boxShadow:'inset 0 0 15px #8affdd62'}, {boxShadow:'inset 0 0 0 transparent'}], {duration:420});
    };
  }

  function stopMotion(ui) {
    ui.track.getAnimations({subtree:true}).forEach(animation => animation.cancel());
    ui.track.replaceChildren();
    clearTimeout(ui.timer);
    ui.guide.setAttribute('aria-pressed', 'false');
  }

  function initialize(host, card, stations) {
    installFinishes(host.getRootNode());
    const heading = el(host, 'div', 'gc-rail-heading');
    el(heading, 'strong', '', 'عملیات مطب');
    const guide = el(heading, 'button', 'gc-guide', 'نمایش مسیر');
    guide.type = 'button';
    guide.setAttribute('aria-label', 'نمایش مسیر ' + card.name);
    guide.setAttribute('aria-pressed','false');
    const rail = el(host, 'div', 'ops-rail');
    const track = el(host, 'div', 'cj-track');
    track.setAttribute('aria-hidden', 'true');
    const detail = el(host, 'section', 'ops-stage-panel');
    detail.id = 'clinic-stage-' + card.name;
    detail.hidden = true;
    const staff = el(host, 'section', 'ops-staff-board');
    const ui = {name:card.name, rail, track, guide, detail, staff, stops:new Map(), selected:null};
    for (const info of stations) {
      const wrap = el(rail, 'div', 'ops-stop');
      const button = el(wrap, 'button', 'ops-station');
      button.type = 'button';
      button.dataset.stage = info.key;
      button.setAttribute('aria-controls', detail.id);
      const object = el(button, 'span', 'ops-instrument');
      svg(object, '0 0 72 64', instruments[info.key]);
      const labels = el(button, 'span', 'ops-station-labels');
      el(labels, 'strong', '', info.label);
      const reading = el(labels, 'span', 'ops-reading');
      const value = el(reading, 'bdi');
      el(reading, 'span', '', ' در صف');
      rotor(button);
      ui.stops.set(info.key, {button, info, value});
      button.onclick = () => { ui.selected = ui.selected === info.key ? null : info.key; showDetail(ui); };
    }
    guide.onclick = () => {
      if (guide.getAttribute('aria-pressed') === 'true') { stopMotion(ui); return; }
      if (!canMove(ui)) return;
      guide.setAttribute('aria-pressed', 'true');
      const keys = [...ui.stops.keys()];
      keys.slice(1).forEach((key, i) => packet(ui, keys[i], key, i * 940, true));
      ui.timer = setTimeout(() => guide.setAttribute('aria-pressed','false'), 3900);
    };
    return ui;
  }

  window.renderClinicRail = function (host, card, clinic) {
    if (!clinic?.stations) return;
    const ui = host._clinicUI || (host._clinicUI = initialize(host, card, clinic.stations));
    const branches = clinic.branches.filter(branch => card.branchIds.includes(branch.id));
    const sameDay = ui.day === clinic.date;
    const start = ui.observed;
    const wasRunning = ui.running;
    ui.day = clinic.date;
    ui.schedules = card.schedules;
    showStaff(ui, branches);
    ui.running = card.receptionPresent > 0;
    ui.guide.disabled = !canMove(ui);
    if (!ui.running || !sameDay || reduced.matches) stopMotion(ui);
    for (const [key, view] of ui.stops) {
      const rows = branches.map(branch => branch.stages.find(stage => stage.key === key)).filter(Boolean);
      view.count = rows.length ? rows.reduce((total, row) => total + row.count, 0) : null;
      view.latest = rows.map(row => row.last_transfer).filter(Boolean).sort().at(-1);
      view.value.textContent = view.count == null ? '—' : number.format(view.count);
      view.button.classList.toggle('ops-occupied', view.count > 0);
      view.button.setAttribute('aria-label', ui.name + '، ' + view.info.label + '، ' + (view.count == null ? 'آمار نامشخص' : number.format(view.count) + ' نفر در صف'));
    }
    const observed = Date.parse(clinic.observed_at);
    if (start && observed > start && sameDay && wasRunning && canMove(ui)) {
      const events = branches.flatMap(branch => branch.events).filter(event => Date.parse(event.at) > start);
      events.sort((a,b) => Date.parse(a.at)-Date.parse(b.at));
      let index = 0;
      for (const event of events) {
        for (let n = 0; n < event.count; n++) packet(ui, event.source, event.target, Math.min(index++ * 180, 3600), false);
      }
    }
    ui.observed = observed;
    showDetail(ui);
  };
})();
