(() => {
  const invite = document.getElementById('gl-invite');
  if (invite) document.getElementById('gl-copy').onclick = async () => {
    const status = document.getElementById('gl-copy-status');
    try {
      await navigator.clipboard.writeText(invite.value);
      status.textContent = 'لینک کپی شد.';
    } catch {
      invite.select();
      status.textContent = 'لینک را کپی کنید.';
    }
  };
  // Only offer assistance on an idle, empty form. Never transfer typed
  // answers, campaign parameters or visitor identifiers to another form.
  const choices = document.getElementById('gl-choices');
  if (!choices) return;
  const form = document.getElementById('websiteLeadForm');
  const cancel = () => {clearTimeout(timer); choices.hidden = true};
  const timer = setTimeout(() => {
    if (!document.hidden && !form.matches(':focus-within') &&
        !['full_name','phone','interested_service'].some(k=>form.elements[k].value)) {
      choices.hidden = false;
    }
  }, 16000);
  form.addEventListener('input',cancel);
  form.addEventListener('submit',cancel);
})();
