(() => {
  const form = document.getElementById('intake-form');
  if (!form) return;
  const steps = Array.from(form.querySelectorAll('[data-step]'));
  const prev = document.getElementById('prev');
  const next = document.getElementById('next');
  const submit = document.getElementById('submit');
  const progress = document.getElementById('step-progress');
  const digits = new Intl.NumberFormat('fa-IR');
  const controls = name => Array.from(form.querySelectorAll('[name="' + name + '"]'));
  const groupRules = {conditions: ['conditions_none', 'conditions_unknown'], safety_flags: ['safety_none', 'safety_unknown']};
  const weight = Boolean(form.elements.goal);
  let current = Math.max(0, steps.findIndex(s => s.querySelector('.invalid')));

  function show(index, focus = true) {
    current = index;
    steps.forEach((node, i) => { node.hidden = i !== index; });
    prev.hidden = index === 0;
    next.hidden = index === steps.length - 1;
    submit.hidden = !next.hidden;
    progress.value = index + 1;
    document.getElementById('step-report').textContent =
      'مرحلهٔ ' + digits.format(index + 1) + ' از ' + digits.format(steps.length);
    if (focus) {
      steps[index].querySelector('h2').focus({preventScroll: true});
      document.querySelector('.form-header').scrollIntoView({block: 'start'});
    }
  }

  function syncConditions() {
    form.querySelectorAll('[data-controller]').forEach(box => {
      const active = controls(box.dataset.controller).some(el =>
        el.value === box.dataset.when && (el.type !== 'checkbox' || el.checked));
      box.hidden = !active;
      const input = box.querySelector('input,textarea');
      input.disabled = !active;
      input.required = active;
    });
  }

  function clearError(box) {
    box.classList.remove('invalid');
    box.querySelector('.error').hidden = true;
    box.querySelectorAll('[aria-invalid]').forEach(el => el.removeAttribute('aria-invalid'));
  }

  form.addEventListener('input', event => {
    const box = event.target.closest('[data-answer]');
    if (box) clearError(box);
  });
  form.addEventListener('change', ({target}) => {
    if (weight && target.checked) {
      for (const [name, specials] of Object.entries(groupRules)) {
        if (target.name === name || specials.includes(target.name)) {
          const others = target.name === name ? specials : [name, ...specials.filter(s => s !== target.name)];
          others.flatMap(controls).forEach(el => { el.checked = false; });
          clearError(form.querySelector('[data-answer="' + name + '"]'));
        }
      }
      if (target.name === 'eating_habits') {
        controls(target.name).filter(el => el !== target && (target.value === 'هیچ‌کدام' || el.value === 'هیچ‌کدام'))
          .forEach(el => { el.checked = false; });
      }
    }
    syncConditions();
  });

  function issue(box) {
    const name = box.dataset.answer;
    const checked = names => names.some(n => controls(n).some(el => el.checked));
    if (weight && groupRules[name] && !checked([name, ...groupRules[name]])) return 'یکی از موارد فهرست یا یکی از دو گزینهٔ انتهای آن را انتخاب کنید.';
    if (['eating_habits', 'reasons'].includes(name) && !checked([name])) return 'لطفاً دست‌کم یک گزینه را انتخاب کنید.';
    const input = box.querySelector('input,textarea,select');
    if (input.required && (input.type === 'checkbox' ? !input.checked : !input.value.trim())) {
      return input.type === 'checkbox' ? 'برای ادامه، این تأیید را علامت بزنید.' : 'لطفاً به این سؤال پاسخ دهید.';
    }
    if (name === 'current_weight' || name === 'target_weight') {
      const number = input.value.trim().replace(/[۰-۹]/g, c => String(c.charCodeAt(0) - 1776))
        .replace(/[٠-٩]/g, c => String(c.charCodeAt(0) - 1632)).replace(/[٫,]/g, '.');
      if (!/^\d+(\.\d+)?$/.test(number) || Number(number) < 20 || Number(number) > 350)
        return 'وزن را به کیلوگرم، بین ۲۰ تا ۳۵۰ وارد کنید.';
    }
    return '';
  }

  function validate(index) {
    for (const box of steps[index].querySelectorAll('[data-answer]:not([hidden])')) {
      const message = issue(box);
      if (!message) continue;
      if (current !== index) show(index);
      const error = box.querySelector('.error');
      const input = box.querySelector('input,textarea,select');
      error.textContent = message;
      error.hidden = false;
      box.classList.add('invalid');
      input.setAttribute('aria-invalid','true');
      const descriptions = new Set((input.getAttribute('aria-describedby') || '').split(' ').filter(Boolean));
      descriptions.add(error.id);
      input.setAttribute('aria-describedby', Array.from(descriptions).join(' '));
      input.focus();
      return false;
    }
    return true;
  }
  prev.addEventListener('click', () => show(current - 1));
  next.addEventListener('click', () => { if (validate(current)) show(current + 1); });
  form.addEventListener('submit', event => {
    if (current < steps.length - 1) {
      event.preventDefault();
      if (validate(current)) show(current + 1);
      return;
    }
    for (let i = 0; i < steps.length; i++) {
      if (!validate(i)) { event.preventDefault(); return; }
    }
    submit.disabled = true;
    submit.textContent = 'در حال ثبت…';
  });
  window.addEventListener('pageshow', () => { submit.disabled = false; submit.textContent = 'ثبت اطلاعات'; });
  progress.max = steps.length;
  progress.parentElement.hidden = false;
  syncConditions();
  show(current, false);
  const firstError = steps[current].querySelector('.invalid input,.invalid select,.invalid textarea');
  if (firstError) firstError.focus();
})();
