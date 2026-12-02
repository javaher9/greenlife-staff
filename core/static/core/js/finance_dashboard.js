(function () {
  'use strict';
  const form = document.getElementById('finance-report-filters');
  if (form) {
    const period = document.getElementById('finance-period');
    const comparison = document.getElementById('finance-comparison');
    const updateDates = function () {
      document.getElementById('finance-custom-range').hidden = period.value !== 'custom';
      document.getElementById('finance-comparison-range').hidden = comparison.value !== 'custom';
    };
    period.addEventListener('change', updateDates);
    comparison.addEventListener('change', updateDates);
    form.addEventListener('submit', function (event) {
      // Quick-period buttons share a name with the select for no-JS support.
      // Keep both values consistent without mutating a button across Back/Forward.
      const button = event.submitter;
      if (button && button.name === 'period') {
        period.value = button.value;
      }
      updateDates();
    });
    form.addEventListener('formdata', function (event) {
      event.formData.set('period', period.value);
    });
    updateDates();
  }

  const node = document.getElementById('fin44-branch-chart-data');
  const svg = document.getElementById('fin44BranchChart');
  const legend = document.getElementById('fin44BranchLegend');
  if (!node || !svg || !legend) return;
  let data;
  try { data = JSON.parse(node.textContent); } catch (error) { return; }
  const timeline = data.timeline || [];
  const branches = data.branches || [];
  const palette = {'نیاوران': '#a78bfa', 'پونک': '#60a5fa', 'اصفهان': '#34d399', 'ارومیه': '#fbbf24', 'افسریه': '#f472b6'};
  const fallback = ['#a78bfa', '#60a5fa', '#34d399', '#fbbf24', '#f472b6', '#67e8f9', '#bef264'];
  const names = branches.map(function (branch) { return branch.name; });
  const hidden = new Set();
  const colors = {};
  const ns = 'http://www.w3.org/2000/svg';
  const million = function (amount) {
    return (Number(amount || 0) / 10000000).toLocaleString('en-US', {maximumFractionDigits: 3});
  };
  names.forEach(function (name, index) {
    colors[name] = palette[name] || fallback[index % fallback.length];
    const button = document.createElement('button');
    button.type = 'button';
    button.setAttribute('aria-pressed', 'true');
    button.setAttribute('aria-label', 'نمایش دریافت‌های ' + name);
    const dot = document.createElement('i');
    dot.style.background = colors[name];
    dot.style.color = colors[name];
    dot.setAttribute('aria-hidden', 'true');
    button.appendChild(dot);
    button.appendChild(document.createTextNode(name));
    button.addEventListener('click', function () {
      if (hidden.has(name)) hidden.delete(name); else hidden.add(name);
      button.setAttribute('aria-pressed', String(!hidden.has(name)));
      draw();
    });
    legend.appendChild(button);
  });

  function draw() {
    const width = Math.max(320, Math.round(svg.getBoundingClientRect().width || 1000));
    const height = Math.max(210, Math.round(svg.getBoundingClientRect().height || 270));
    const left = 62, right = 14, top = 18, bottom = 38;
    const active = names.filter(function (name) { return !hidden.has(name); });
    svg.replaceChildren();
    svg.setAttribute('viewBox', '0 0 ' + width + ' ' + height);
    const add = function (tag, attributes, text) {
      const element = document.createElementNS(ns, tag);
      Object.entries(attributes || {}).forEach(function (entry) { element.setAttribute(entry[0], entry[1]); });
      if (text != null) element.textContent = text;
      svg.appendChild(element);
      return element;
    };
    let maximum = 0;
    timeline.forEach(function (day) {
      if (day.is_future) return;
      active.forEach(function (name) { maximum = Math.max(maximum, Number((day.values || {})[name] || 0)); });
    });
    maximum = maximum || 10000000;
    const x = function (index) { return timeline.length <= 1 ? (left + width - right) / 2 : left + index * (width - left - right) / (timeline.length - 1); };
    const y = function (value) { return top + (height - top - bottom) * (1 - Number(value || 0) / maximum); };
    for (let grid = 0; grid <= 4; grid++) {
      const gy = top + grid * (height - top - bottom) / 4;
      add('line', {x1: left, y1: gy, x2: width - right, y2: gy, stroke: 'rgba(148,180,203,.17)', 'stroke-width': 1});
      add('text', {x: left - 9, y: gy + 4, fill: '#b4cbdc', 'font-size': 11, 'text-anchor': 'end', direction: 'ltr'}, million(maximum * (4 - grid) / 4));
    }
    const tickCount = Math.max(2, Math.floor((width - left - right) / 85));
    const tickStep = Math.max(1, Math.ceil((timeline.length - 1) / tickCount));
    timeline.forEach(function (day, index) {
      if (index % tickStep === 0 || index === timeline.length - 1) {
        if (index !== timeline.length - 1 && timeline.length - 1 - index < tickStep * .55) return;
        add('text', {x: x(index), y: height - 12, fill: '#b4cbdc', 'font-size': 11, 'text-anchor': 'middle'}, day.label || '');
      }
    });
    active.forEach(function (name) {
      const points = timeline.map(function (day, index) { return day.is_future ? null : x(index) + ',' + y((day.values || {})[name] || 0); }).filter(Boolean).join(' ');
      add('polyline', {points: points, fill: 'none', stroke: colors[name], 'stroke-width': 2.5, 'stroke-linecap': 'round', 'stroke-linejoin': 'round'});
      timeline.forEach(function (day, index) {
        if (day.is_future) return;
        const value = Number((day.values || {})[name] || 0);
        const dot = add('circle', {cx: x(index), cy: y(value), r: timeline.length > 45 ? 2 : 3.4, fill: colors[name], stroke: '#0b1b28', 'stroke-width': 1.4});
        const title = document.createElementNS(ns, 'title');
        const recorded = Object.prototype.hasOwnProperty.call(day.values || {}, name);
        title.textContent = name + ' · ' + (recorded ? million(value) + ' میلیون تومان' : 'بدون ثبت تأییدشده') + ' · ' + (day.label || '');
        dot.appendChild(title);
      });
    });
    if (!active.length) add('text', {x: width / 2, y: height / 2, fill: '#d0e1ee', 'font-size': 13, 'text-anchor': 'middle'}, 'برای نمایش منحنی، یک شعبه را انتخاب کنید.');
  }
  draw();
  let resizeFrame;
  const resize = function () { cancelAnimationFrame(resizeFrame); resizeFrame = requestAnimationFrame(draw); };
  if (typeof ResizeObserver !== 'undefined') new ResizeObserver(resize).observe(svg.parentElement);
  else window.addEventListener('resize', resize);
})();
