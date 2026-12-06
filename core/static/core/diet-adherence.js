(() => {
  'use strict';
  const editor = document.querySelector('[data-adherence-editor]');
  if (!editor) return;

  const form = editor.querySelector('form');
  const mealSelect = editor.querySelector('[data-adherence-meal]');
  const percentInput = editor.querySelector('[data-adherence-value]');
  const status = editor.querySelector('[data-adherence-status]');
  const dayLabel = editor.querySelector('[data-adherence-day]');
  const retry = editor.querySelector('[data-adherence-retry]');
  const login = editor.querySelector('[data-adherence-login]');
  const formatNumber = new Intl.NumberFormat('fa-IR');
  const formatDay = new Intl.DateTimeFormat('fa-IR', {month: 'long', day: 'numeric', timeZone: 'Asia/Tehran'});
  let journal = null;
  let busy = false;

  function selectedMeal() {
    return journal?.meals.find(meal => meal.key === mealSelect.value);
  }

  function showPercent() {
    const percent = selectedMeal()?.report?.adherence_percent;
    percentInput.value = percent == null ? '' : formatNumber.format(percent);
    percentInput.setCustomValidity('');
    status.textContent = '';
  }

  function setBusy(value) {
    busy = value;
    for (const control of form.elements) control.disabled = value;
    retry.disabled = value;
    editor.setAttribute('aria-busy', String(value));
  }

  function showSnapshot(data, preferredKey) {
    form.hidden = true;
    dayLabel.textContent = '';
    journal = null;
    if (!data.authenticated || String(data.program?.id) !== editor.dataset.program) {
      status.textContent = 'ثبت درصد امروز برای این نسخه در دسترس نیست.';
      return;
    }
    if (!data.meals.length || data.day !== data.today) {
      status.textContent = 'برای امروز در این نسخه وعده‌ای ثبت نشده است.';
      return;
    }
    journal = data;
    dayLabel.textContent = 'وعده‌های ' + formatDay.format(new Date(data.day + 'T12:00:00Z'));
    mealSelect.replaceChildren();
    for (const meal of data.meals) {
      const percent = meal.report?.adherence_percent;
      const label = percent == null ? 'ثبت نشده' : formatNumber.format(percent) + '٪';
      mealSelect.add(new Option(meal.label + ' · ' + label, meal.key));
    }
    if (data.meals.some(meal => meal.key === preferredKey)) mealSelect.value = preferredKey;
    showPercent();
    form.hidden = false;
  }

  async function request(body) {
    const options = {credentials: 'same-origin', cache: 'no-store', headers: {Accept: 'application/json'}};
    if (body) {
      options.method = 'POST';
      options.headers['Content-Type'] = 'application/json';
      options.headers['X-CSRFToken'] = journal.csrf;
      options.body = JSON.stringify(body);
    }
    const response = await fetch(editor.dataset.endpoint, options);
    if (response.status === 401 || response.redirected) {
      throw Object.assign(new Error('برای ثبت گزارش دوباره وارد نسخه شوید.'), {status: 401});
    }
    const data = await response.json();
    if (!response.ok) {
      throw Object.assign(new Error(data.error || 'دریافت پاسخ ممکن نشد.'), {status: response.status});
    }
    return data;
  }

  function showFailure(error) {
    status.textContent = error.status ? error.message : 'پاسخ مرکز دریافت نشد. دوباره وضعیت ثبت را بررسی کنید.';
    login.hidden = error.status !== 401;
    retry.hidden = !login.hidden;
    if (!login.hidden) {
      form.hidden = true;
      journal = null;
      dayLabel.textContent = '';
    }
  }

  async function load() {
    if (busy) return;
    const previousKey = mealSelect.value;
    setBusy(true);
    retry.hidden = true;
    login.hidden = true;
    status.textContent = 'در حال دریافت گزارش امروز…';
    try {
      showSnapshot(await request(), previousKey);
    } catch (error) {
      showFailure(error);
    } finally {
      setBusy(false);
    }
  }

  editor.addEventListener('toggle', () => {
    if (editor.open && !journal) load();
  });
  mealSelect.addEventListener('change', showPercent);
  retry.addEventListener('click', load);
  percentInput.addEventListener('input', () => {
    percentInput.setCustomValidity('');
    status.textContent = '';
  });

  form.addEventListener('submit', async event => {
    event.preventDefault();
    const meal = selectedMeal();
    if (busy || !meal) return;
    const normalized = percentInput.value.trim()
      .replace(/[۰-۹]/g, digit => String('۰۱۲۳۴۵۶۷۸۹'.indexOf(digit)))
      .replace(/[٠-٩]/g, digit => String('٠١٢٣٤٥٦٧٨٩'.indexOf(digit)));
    const percent = Number(normalized);
    if (!/^\d{1,3}$/.test(normalized) || percent > 100) {
      percentInput.setCustomValidity('درصد را با یک عدد صحیح بین صفر و صد وارد کنید.');
      percentInput.reportValidity();
      return;
    }

    const date = journal.day;
    setBusy(true);
    retry.hidden = true;
    status.textContent = 'در حال ذخیره درصد…';
    try {
      // A prescription can change or midnight can pass while an editor stays open.
      const current = await request();
      if (String(current.program?.id) !== editor.dataset.program || current.day !== date) {
        showSnapshot(current, meal.key);
        if (journal) status.textContent = 'روز گزارش تغییر کرده است. وعده امروز را انتخاب کنید.';
        return;
      }
      const snapshot = await request({
        action: 'meal', day: date, key: meal.key, adherence_percent: percent,
        note: meal.report?.note || '', revision: meal.report?.revision || 0
      });
      showSnapshot(snapshot, meal.key);
      if (String(snapshot.program?.id) === editor.dataset.program && snapshot.day === date &&
          snapshot.meals.find(item => item.key === meal.key)?.report?.adherence_percent === percent) {
        status.textContent = 'رعایت ' + meal.label + '، ' + formatNumber.format(percent) + '٪ ثبت شد.';
        const meals = snapshot.meals.map(item => ({
          key: item.key, label: item.label, adherence_percent: item.report?.adherence_percent ?? null
        }));
        editor.dispatchEvent(new CustomEvent('diet-adherence-saved', {bubbles: true, detail: {day: date, meals}}));
      }
    } catch (error) {
      if (error.status === 409) {
        try {
          showSnapshot(await request(), meal.key);
          if (journal) status.textContent = 'این گزارش هم‌زمان تغییر کرد. مقدار تازه را بررسی کنید و در صورت نیاز دوباره ذخیره کنید.';
        } catch (reloadError) {
          form.hidden = true;
          journal = null;
          showFailure(reloadError);
        }
      } else {
        showFailure(error);
      }
    } finally {
      setBusy(false);
    }
  });
})();
