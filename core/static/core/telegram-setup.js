(() => {
  const status = document.getElementById('status');
  const section = document.getElementById('credentials');
  const field = document.getElementById('bot-token');
  const button = document.getElementById('activate');
  const retry = document.getElementById('retry');
  const endpoint = 'https://app.greenlifeclinics.com/integrations/telegram/consultation/';
  const api = (token, method, params = {}) => fetch('https://api.telegram.org/bot' + token + '/' + method, {
    method: 'POST', body: new URLSearchParams(params), credentials: 'omit', redirect: 'error',
    referrerPolicy: 'no-referrer', signal: AbortSignal.timeout(15000)
  });

  async function probe() {
    retry.hidden = true;
    status.textContent = 'در حال بررسی دسترسی این مرورگر به تلگرام…';
    try {
      // A deliberately invalid token produces a recognizable Bot API response without any credentials.
      const response = await api('0:probe', 'getMe');
      const answer = await response.json();
      if (![401, 404].includes(response.status) || answer.ok !== false || answer.error_code !== response.status) throw Error();
      status.textContent = 'ارتباط این مرورگر با تلگرام برقرار است.';
      section.hidden = false;
    } catch {
      status.textContent = 'این مرورگر به API تلگرام دسترسی پیدا نکرد. صفحه را با اتصال دیگری باز کنید و دوباره بررسی کنید.';
      retry.hidden = false;
    }
  }

  async function activate() {
    const token = field.value.trim();
    field.value = '';
    if (!/^[0-9]+:[A-Za-z0-9_-]+$/.test(token)) {
      status.textContent = 'توکن کامل BotFather را وارد کنید.'; field.focus(); return;
    }
    button.disabled = true;
    status.textContent = 'در حال بررسی ربات و ثبت آدرس استاف…';
    let registering = false;
    async function call(method, data) {
      const response = await api(token, method, data);
      const body = await response.json();
      if (!response.ok || body.ok !== true) throw new Error('telegram-' + response.status);
      return body.result;
    }
    try {
      const bot = await call('getMe');
      if (!bot.is_bot || bot.username?.toLowerCase() !== 'greenlifeclinicsbot') {
        status.textContent = 'این توکن مربوط به ربات گرین‌لایف نیست.'; return;
      }
      const before = await call('getWebhookInfo');
      if (typeof before?.url !== 'string') throw Error();
      if (before.url && before.url !== endpoint) {
        status.textContent = 'ربات هم‌اکنون پیام‌ها را به سامانهٔ دیگری می‌فرستد. اتصال فعلی حفظ شد.'; return;
      }
      const config = await fetch(location.pathname, {method: 'POST', cache: 'no-store', redirect: 'error',
        credentials: 'same-origin', headers: {'X-CSRFToken': document.querySelector('[name=csrfmiddlewaretoken]').value}});
      if (!config.ok) throw new Error('staff');
      const {secret} = await config.json();
      if (!secret) throw new Error('staff');
      registering = true;
      await call('setWebhook', {url:endpoint, secret_token:secret, allowed_updates:'["message"]', drop_pending_updates:'false'});
      const after = await call('getWebhookInfo');
      if (after.url !== endpoint) throw Error();
      section.hidden = true;
      status.textContent = 'تلگرام آدرس استاف را تأیید کرد. ربات را باز کنید و /start بفرستید.';
      document.getElementById('test').hidden = false;
    } catch (error) {
      if (error.message === 'telegram-401' || error.message === 'telegram-404') status.textContent = 'تلگرام توکن را نپذیرفت. توکن فعلی همین ربات را از BotFather کپی کنید.';
      else if (error.message === 'staff') status.textContent = 'تنظیمات امن استاف در دسترس نیست. دوباره با حساب مدیریت وارد شوید.';
      else if (registering) status.textContent = 'ثبت نهایی تأیید نشد. برای بررسی وضعیت در ربات /start بفرستید.';
      else status.textContent = 'بررسی اتصال کامل نشد. دسترسی مرورگر به تلگرام و ورود به استاف را بررسی کنید.';
    } finally { button.disabled = false; }
  }
  retry.onclick = probe; button.onclick = activate;
  field.onkeydown = e => { if (e.key === 'Enter' && !button.disabled) activate(); };
  window.addEventListener('pagehide', () => { field.value = ''; });
  if (window.isSecureContext && ['https://app.greenlifeclinics.com', 'https://staff.greenlifeclinics.com'].includes(location.origin)) {
    probe();
  } else {
    location.replace('https://app.greenlifeclinics.com/management/animated-agents/telegram/setup/');
  }
})();
