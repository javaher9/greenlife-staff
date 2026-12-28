(function () {
  'use strict';
  // Keep filters and viewport on the same income report after saving.
  const tableWrap = document.querySelector('#finance-ledger .fin44-table-wrap');
  const flowerScrollKey = 'greenlife.finance.flowerScroll';
  try {
    const saved = JSON.parse(sessionStorage.getItem(flowerScrollKey) || 'null');
    sessionStorage.removeItem(flowerScrollKey);
    if (saved && saved.url === location.href) {
      const restore = () => {
        window.scrollTo(0, saved.y);
        if (tableWrap) tableWrap.scrollLeft = saved.x;
      };
      requestAnimationFrame(restore);
      window.addEventListener('load', restore, {once: true});
    }
  } catch (_) {}
  document.querySelectorAll('[data-flower-form]').forEach(form => {
    form.addEventListener('submit', async event => {
      event.preventDefault();
      const action = event.submitter?.value || 'save';
      if (form.dataset.busy === '1' || (action !== 'reject' && !form.reportValidity())) return;
      const buttons = form.querySelectorAll('button');
      const error = form.querySelector('.flower-error');
      form.dataset.busy = '1';
      buttons.forEach(b => {b.disabled = true;});
      error.hidden = true;
      try {
        const body = new FormData(form);
        body.set('action', action);
        const response = await fetch(form.getAttribute('action'), {
          method: 'POST', body, credentials: 'same-origin',
          headers: {'X-Requested-With': 'XMLHttpRequest'}
        });
        const data = await response.json().catch(() => null);
        if (response.redirected || !response.ok || data?.ok !== true)
          throw new Error(data?.error || 'ثبت تأیید نشد؛ صفحه را تازه‌سازی کنید.');
        try {
          sessionStorage.setItem(flowerScrollKey, JSON.stringify({
            url: location.href, y: window.scrollY, x: tableWrap?.scrollLeft || 0
          }));
        } catch (_) {}
        location.reload();
      } catch (e) {
        error.textContent = e.message;
        error.hidden = false;
        buttons.forEach(b => {b.disabled = false;});
        form.dataset.busy = '0';
      }
    });
  });
  // Only the presentation preference is persisted. Amounts stay in the report.
  const report = document.querySelector('.fin44[data-finance-report]');
  const fitAmount = function (element) {
    element.style.setProperty('--fin-chars', Math.max(1, element.textContent.trim().length));
  };
  if (report) report.querySelectorAll('.fin44-kpi > b').forEach(fitAmount);
  const motionButton = document.getElementById('finance-motion');
  if (report && motionButton && window.matchMedia) {
    const preference = 'greenlife.finance.motion';
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)');
    let enabled = true;
    try { enabled = localStorage.getItem(preference) !== 'off'; } catch (_) {}

    function syncMotion() {
      const active = enabled && !reduced.matches;
      report.dataset.motion = active ? 'on' : 'off';
      if (!active) report.querySelectorAll('.fin-updated').forEach(function (element) {
        element.classList.remove('fin-updated');
      });
      motionButton.hidden = reduced.matches;
      motionButton.setAttribute('aria-pressed', String(active));
      motionButton.title = active ? 'توقف انیمیشن‌های گزارش' : 'پخش انیمیشن‌های گزارش';
    }
    motionButton.addEventListener('click', function () {
      enabled = !enabled;
      try { localStorage.setItem(preference, enabled ? 'on' : 'off'); } catch (_) {}
      syncMotion();
    });
    if (reduced.addEventListener) reduced.addEventListener('change', syncMotion);
    else reduced.addListener(syncMotion);
    syncMotion();

    // Reveal each chart once. Looping decorations run only while in view.
    const panels = report.querySelectorAll(
      '.fin44-head, .fin50-summary-bar, .fin44-kpis, .fin50-breakdowns > section, ' +
      '.fin50-charts > section, .fin48-comparison, .finance-sales-funnel'
    );
    if ('IntersectionObserver' in window) {
      const observer = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          const panel = entry.target;
          if (entry.isIntersecting) panel.classList.add('fin-entered');
          panel.classList.toggle('fin-visible', entry.isIntersecting);
        });
      });
      panels.forEach(function (panel) { observer.observe(panel); });
    } else {
      panels.forEach(function (panel) { panel.classList.add('fin-entered', 'fin-visible'); });
    }
    const syncVisibility = function () { report.classList.toggle('fin-suspended', document.hidden); };
    document.addEventListener('visibilitychange', syncVisibility);
    syncVisibility();
    report.addEventListener('animationend', function (event) {
      if (event.animationName === 'fin-update') event.target.classList.remove('fin-updated');
    });
  }

  const form = document.getElementById('finance-report-filters');
  if (form) {
    const period = document.getElementById('finance-period');
    const comparison = document.getElementById('finance-comparison');
    const branch = document.getElementById('finance-branch');
    const date = document.getElementById('finance-date');
    const initialDate = date.value;
    const initialPeriod = period.value;
    const arrows = [...form.querySelectorAll('[data-fin-step]')];
    function updateDates() {
      document.getElementById('finance-custom-range').hidden = period.value !== 'custom';
      document.getElementById('finance-comparison-range').hidden = comparison.value !== 'custom';
      // Neighbour dates were calculated by the server from the visible
      // report. Never use the old arrow if an unsaved anchor/period changed.
      arrows.forEach(button => {
        button.disabled = !button.value || date.value !== initialDate || period.value !== initialPeriod;
      });
    }
    period.addEventListener('change', updateDates);
    date.addEventListener('input', updateDates);
    date.addEventListener('keydown', event => {
      if (event.key === 'Enter') { event.preventDefault(); form.requestSubmit(); }
    });
    comparison.addEventListener('change', () => {
      updateDates();
      if (comparison.value !== 'custom' && period.value !== 'custom') form.requestSubmit();
    });
    branch.addEventListener('change', () => {
      if (comparison.value !== 'custom' && period.value !== 'custom') form.requestSubmit();
    });
    form.addEventListener('submit', function (event) {
      const button = event.submitter;
      if (button && button.name === 'period') period.value = button.value;
      if (button && button.matches('[data-fin-step]')) {
        if (button.disabled || !button.value || date.value !== initialDate || period.value !== initialPeriod) {
          event.preventDefault(); return;
        }
        date.value = button.value;
      }
      updateDates();
    });
    form.addEventListener('formdata', function (event) {
      // There is exactly one authoritative date and period in the GET URL.
      event.formData.set('period', period.value);
      event.formData.set('date', date.value);
    });
    updateDates();
  }

  // Refresh only the small live summary. Keep the selected report and any
  // unsaved form input stable; changed detail rows can be opened explicitly.
  const liveSummary = document.getElementById('finance-live-summary');
  if (liveSummary && liveSummary.dataset.summaryUrl) {
    const endpoint = new URL(liveSummary.dataset.summaryUrl, window.location.origin);
    if (endpoint.origin === window.location.origin) {
      endpoint.search = window.location.search;
      if (!endpoint.searchParams.has('date') && liveSummary.dataset.reportDate) {
        endpoint.searchParams.set('date', liveSummary.dataset.reportDate);
      }
      // The duty dots reflect today's check-ins even for a historical report.
      // Empty, stale or unavailable data must never leave a green dot on screen.
      const badges = document.querySelectorAll('.fin44-real-row [data-duty]');
      if (badges.length) endpoint.searchParams.set('presence', '1');
      function showDuty(presence) {
        badges.forEach(function (badge) {
          const kind = badge.dataset.duty;
          let state, label, title;
          if (kind === 'desk') {
            const branch = badge.closest('[data-app-branch]').dataset.appBranch;
            state = presence?.desks?.[branch];
            label = state ? 'منشی حاضر' : 'منشی';
            title = state ? 'اکنون منشی در شعبه حضور دارد' : 'اکنون شیفت حضوری فعال برای منشی ثبت نشده است';
          } else if (kind === 'team') {
            const team = presence?.team;
            if (team && Number.isSafeInteger(team.present) && Number.isSafeInteger(team.total) &&
                team.present >= 0 && team.total > 0 && team.present <= team.total) {
              state = team.present > 0;
              label = team.present + ' از ' + team.total + ' حاضر';
              title = 'گل‌های حاضر از کل اعضای فعال کال‌سنتر، با احتساب دورکاری مجاز';
            }
          } else if (kind === 'control') {
            state = presence?.control;
            label = 'مرکز کنترل';
            title = state ? 'مسئول مرکز کنترل اکنون حاضر است' : 'مسئول مرکز کنترل شیفت فعال ندارد';
            if (state === null) {
              label = 'مرکز کنترل ؟';
              title = 'وضعیت فعلی مسئول مرکز کنترل مشخص نیست';
            }
          }
          badge.hidden = typeof state !== 'boolean' && !(kind === 'control' && state === null);
          badge.classList.toggle('is-present', state === true);
          if (badge.hidden) return;
          if (badge.textContent !== label) badge.textContent = label;
          badge.title = title;
          badge.setAttribute('aria-label', label + '، ' + title);
        });
      }

      const status = document.getElementById('finance-live-status');
      const refreshButton = document.getElementById('finance-live-refresh');
      const reportNotice = document.getElementById('finance-report-changed');
      const reloadButton = document.getElementById('finance-report-reload');
      const initialRevision = liveSummary.dataset.liveRevision || '';
      const moneyKeys = ['approved_amount', 'unapproved_amount', 'average_amount'];
      const countKeys = ['approved_count', 'unapproved_count', 'pending_count', 'correction_count'];
      let lastUpdated = liveSummary.dataset.generatedAt || '';
      let lastRevision = initialRevision;
      let timer = null;
      let controller = null;
      let inFlight = false;
      let suspended = false;
      let accessStopped = false;
      let failures = 0;
      let lastAttempt = 0;

      const clockText = function (value) {
        const parsed = new Date(value);
        if (!Number.isFinite(parsed.getTime())) return '';
        return new Intl.DateTimeFormat('en-GB', {
          timeZone: 'Asia/Tehran', hour: '2-digit', minute: '2-digit', second: '2-digit'
        }).format(parsed);
      };
      const showState = function (state, message) {
        if (state === 'offline' || state === 'error') showDuty(null);
        liveSummary.dataset.liveState = state;
        if (status) status.textContent = message;
      };
      const clearTimer = function () {
        window.clearTimeout(timer);
        timer = null;
      };
      const schedule = function () {
        clearTimer();
        if (suspended || document.hidden || navigator.onLine === false || accessStopped) return;
        timer = window.setTimeout(function () { refresh(false); }, Math.min(60000, 15000 * Math.pow(2, failures)));
      };
      const formatAmount = function (value) {
        const parts = value.split('.');
        parts[0] = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, ',');
        return parts.join('.');
      };
      const validPayload = function (data) {
        return data && data.ok === true && data.scope_valid === true &&
          typeof data.revision === 'string' && data.revision.length > 0 &&
          typeof data.generated_at === 'string' && Number.isFinite(new Date(data.generated_at).getTime()) &&
          data.totals && moneyKeys.every(function (key) {
            return typeof data.totals[key] === 'string' && /^-?\d+(?:\.\d{1,3})?$/.test(data.totals[key]);
          }) && countKeys.every(function (key) {
            return Number.isSafeInteger(data.totals[key]) && data.totals[key] >= 0;
          });
      };
      const render = function (data) {
        let changed = false;
        moneyKeys.concat(countKeys).forEach(function (key) {
          const value = key === 'average_amount' && data.totals.approved_count === 0 ? '—' :
            (moneyKeys.includes(key) ? formatAmount(data.totals[key]) : data.totals[key].toLocaleString('en-US'));
          document.querySelectorAll('[data-finance-value="' + key + '"]').forEach(function (element) {
            const previous = element.textContent.trim();
            if (previous !== value) {
              changed = true;
              element.textContent = value;
              if (element.matches('.fin44-kpi > b')) fitAmount(element);
              // Reveal the exact server value, never interpolate a financial figure.
              if (report && report.dataset.motion === 'on' &&
                  previous.replace(/,/g, '') !== value.replace(/,/g, '')) {
                element.classList.add('fin-updated');
              }
            }
            const action = element.closest('.fin48-action-item');
            if (action) action.classList.toggle('has-items', data.totals[key] > 0);
          });
        });
        if (reportNotice && ((initialRevision && data.revision !== initialRevision) || (!lastRevision && changed))) {
          reportNotice.hidden = false;
        }
        showDuty(data.presence);
        lastRevision = data.revision;
        lastUpdated = data.generated_at;
        liveSummary.dataset.liveRevision = data.revision;
        showState('current', 'به‌روز: ' + clockText(lastUpdated) + ' · هر ۱۵ ثانیه');
      };

      async function refresh(manual) {
        if (inFlight || suspended || document.hidden || (accessStopped && !manual)) return;
        if (!manual && Date.now() - lastAttempt < 2000) {
          schedule();
          return;
        }
        clearTimer();
        if (navigator.onLine === false) {
          showState('offline', 'ارتباط قطع است؛ آخرین اعداد نمایش داده می‌شوند.');
          return;
        }
        accessStopped = false;
        inFlight = true;
        lastAttempt = Date.now();
        controller = new AbortController();
        liveSummary.setAttribute('aria-busy', 'true');
        if (refreshButton) refreshButton.disabled = true;
        if (manual) showState('loading', 'در حال به‌روزرسانی…');
        const timeout = window.setTimeout(function () { if (controller) controller.abort(); }, 12000);
        try {
          const response = await fetch(endpoint.href, {
            method: 'GET', credentials: 'same-origin', cache: 'no-store',
            headers: {'Accept': 'application/json'}, signal: controller.signal
          });
          if (response.redirected || response.status === 401 || response.status === 403) {
            accessStopped = true;
            throw new Error('access');
          }
          if (response.status === 400) {
            accessStopped = true;
            throw new Error('scope');
          }
          if (!response.ok || !(response.headers.get('Content-Type') || '').includes('application/json')) {
            throw new Error('response');
          }
          const data = await response.json();
          if (!validPayload(data)) throw new Error('payload');
          if (suspended || document.hidden || navigator.onLine === false) return;
          failures = 0;
          render(data);
        } catch (error) {
          if (!suspended && !document.hidden) {
            failures = Math.min(failures + 1, 2);
            if (error.message === 'access') {
              showState('error', 'دسترسی را بررسی کنید؛ اعداد به‌روز نشده‌اند.');
            } else if (error.message === 'scope') {
              showState('error', 'فیلتر گزارش را بررسی کنید؛ اعداد به‌روز نشده‌اند.');
            } else {
              const last = clockText(lastUpdated);
              showState(navigator.onLine === false ? 'offline' : 'error',
                'به‌روزرسانی انجام نشد' + (last ? ' · آخرین بررسی: ' + last : '') + '؛ تلاش دوباره خودکار است.');
            }
          }
        } finally {
          window.clearTimeout(timeout);
          controller = null;
          inFlight = false;
          liveSummary.setAttribute('aria-busy', 'false');
          if (refreshButton) refreshButton.disabled = false;
          schedule();
        }
      }
      if (refreshButton) refreshButton.addEventListener('click', function () { refresh(true); });
      if (reloadButton) reloadButton.addEventListener('click', function (event) {
        event.preventDefault();
        window.location.reload();
      });
      document.addEventListener('visibilitychange', function () {
        if (document.hidden) {
          clearTimer();
          if (controller) controller.abort();
          showDuty(null);
          liveSummary.dataset.liveState = 'paused';
        } else refresh(false);
      });
      window.addEventListener('focus', function () { refresh(false); });
      window.addEventListener('online', function () { refresh(false); });
      window.addEventListener('offline', function () {
        clearTimer();
        if (controller) controller.abort();
        showState('offline', 'ارتباط قطع است؛ آخرین اعداد نمایش داده می‌شوند.');
      });
      window.addEventListener('pagehide', function () {
        suspended = true;
        showDuty(null);
        clearTimer();
        if (controller) controller.abort();
      });
      window.addEventListener('pageshow', function () {
        suspended = false;
        refresh(false);
      });
      refresh(false);
    }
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
    const bounds = svg.getBoundingClientRect();
    // Use the compact plot's actual size so SVG labels keep their readable
    // pixel size instead of scaling a taller viewBox into a smaller card.
    const width = Math.max(240, Math.round(bounds.width || 700));
    const height = Math.max(140, Math.round(bounds.height || 160));
    const active = names.filter(function (name) { return !hidden.has(name); });
    svg.replaceChildren();
    svg.setAttribute('viewBox', '0 0 ' + width + ' ' + height);
    const add = function (tag, attributes, text, parent = svg) {
      const element = document.createElementNS(ns, tag);
      Object.entries(attributes || {}).forEach(function (entry) { element.setAttribute(entry[0], entry[1]); });
      if (text != null) element.textContent = text;
      parent.appendChild(element);
      return element;
    };
    let maximum = 0;
    timeline.forEach(function (day) {
      if (day.is_future) return;
      active.forEach(function (name) { maximum = Math.max(maximum, Number((day.values || {})[name] || 0)); });
    });
    maximum = maximum || 10000000;
    const gridSteps = height < 180 ? 3 : 4;
    const tickLabels = Array.from({length: gridSteps + 1}, function (_, index) {
      return million(maximum * (gridSteps - index) / gridSteps);
    });
    const longestTick = Math.max.apply(null, tickLabels.map(function (label) { return label.length; }));
    const left = Math.min(90, Math.max(48, Math.ceil(longestTick * 6.3 + 12)));
    const right = 20, top = 12, bottom = 28;
    const x = function (index) { return timeline.length <= 1 ? (left + width - right) / 2 : left + index * (width - left - right) / (timeline.length - 1); };
    const y = function (value) { return top + (height - top - bottom) * (1 - Number(value || 0) / maximum); };
    for (let grid = 0; grid <= gridSteps; grid++) {
      const gy = top + grid * (height - top - bottom) / gridSteps;
      add('line', {x1: left, y1: gy, x2: width - right, y2: gy, stroke: 'rgba(148,180,203,.17)', 'stroke-width': 1});
      add('text', {x: left - 9, y: gy + 4, fill: '#b4cbdc', 'font-size': 11, 'text-anchor': 'end', direction: 'ltr'}, tickLabels[grid]);
    }
    const tickCount = Math.max(2, Math.floor((width - left - right) / 85));
    const tickStep = Math.max(1, Math.ceil((timeline.length - 1) / tickCount));
    timeline.forEach(function (day, index) {
      if (index % tickStep === 0 || index === timeline.length - 1) {
        if (index !== timeline.length - 1 && timeline.length - 1 - index < tickStep * .55) return;
        add('text', {x: x(index), y: height - 9, fill: '#b4cbdc', 'font-size': 11, 'text-anchor': 'middle'}, day.label || '');
      }
    });
    active.forEach(function (name) {
      const points = timeline.map(function (day, index) { return day.is_future ? null : x(index) + ',' + y((day.values || {})[name] || 0); }).filter(Boolean).join(' ');
      add('polyline', {points: points, pathLength: 1, fill: 'none', stroke: colors[name], 'stroke-width': 2.5, 'stroke-linecap': 'round', 'stroke-linejoin': 'round'});
      // A single opacity animation per series, including year-long reports.
      const dots = add('g', {class: 'fin-branch-points'});
      timeline.forEach(function (day, index) {
        if (day.is_future) return;
        const value = Number((day.values || {})[name] || 0);
        const dot = add('circle', {cx: x(index), cy: y(value), r: timeline.length > 45 ? 2 : 3.4, fill: colors[name], stroke: '#0b1b28', 'stroke-width': 1.4}, null, dots);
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
