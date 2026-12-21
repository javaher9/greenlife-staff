(() => {
  'use strict';
  const host = document.getElementById('franchise-board');
  const root = host.attachShadow({mode:'open'});
  root.append(host.querySelector('template').content.cloneNode(true));
  const get = selector => root.querySelector(selector);
  const token = document.querySelector('#franchise-token input')?.value;
  const records = JSON.parse(document.getElementById('franchise-records').textContent);
  const stages = {
    new:'شناسایی شده', qualified:'واجد شرایط', approved:'متن تأیید شد', contacted:'تماس انجام شد',
    replied:'پاسخ دریافت شد', negotiation:'مذاکره', meeting:'جلسه برگزار شد', won:'قرارداد', closed:'توقف پیگیری'
  };
  const categories = {
    combined:['تغذیه و دستگاه',55], body:['لاغری موضعی',50], weight:['مدیریت وزن',45],
    diet:['تغذیه',37], skin:['پوست و زیبایی',22]
  };
  const number = value => value.toLocaleString('fa-IR',{maximumFractionDigits:2});
  const tehran = new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Tehran'});
  const date = value => new Date(value+'T12:00:00Z').toLocaleDateString('fa-IR');
  const today = tehran.format(new Date());
  const since = tehran.format(new Date(Date.now()-29*86400000));
  const normalize = value => value.toLowerCase().replace(/[يى]/g,'ی').replace(/ك/g,'ک')
    .replace(/[۰-۹]/g, digit => '۰۱۲۳۴۵۶۷۸۹'.indexOf(digit)).replace(/[‌\s-]/g,'');
  const due = row => row.follow_up && row.follow_up <= today;
  const score = row => categories[row.fit][1] + 15 + (row.area ? 10 : 0) + (row.map ? 20 : 10);
  const board = get('.board');
  const profile = get('.profile');
  const list = get('.list');
  let current;

  function add(parent, tag, text, className='') {
    const element = document.createElement(tag);
    element.textContent = text;
    element.className = className;
    parent.append(element);
    return element;
  }
  function notify(message) {
    get('#notice').textContent = message;
    get('#notice').hidden = false;
  }
  function options(selector, values) {
    for (const value of [...new Set(values)].sort()) {
      get(selector).add(new Option(value, value));
    }
  }
  function counts() {
    const goals = [['new',600],['qualified',100],['negotiation',30],['meeting',10],['won',1]];
    for (const [stage,target] of goals) {
      const actual = records.filter(row => stage === 'new' ? (!token || row.created >= since) :
        row.events?.some(item => item.stage === stage && item.day >= since)).length;
      const card = add(get('.metrics'),'div','');
      add(card,'span',stage === 'meeting' ? 'جلسه' : stages[stage]);
      add(card,'b',number(actual));
      add(card,'small','هدف '+(stage === 'won'?'۱ تا ۲':number(target)));
      const meter = add(card,'progress','');
      meter.max = target;
      meter.value = actual;
      meter.setAttribute('aria-label', stages[stage]);
    }
  }

  async function submit(payload) {
    const response = await fetch(location.pathname, {
      method:'POST', mode:'same-origin', headers:{'X-CSRFToken':token,'Content-Type':'application/json'},
      body:JSON.stringify(payload)
    });
    if (!response.headers.get('content-type')?.includes('application/json')) {
      throw Error('وضعیت ذخیره مشخص نیست. صفحه را دوباره باز کنید.');
    }
    const result = await response.json();
    if (!response.ok) throw Error(result.error || 'ذخیره انجام نشد.');
    return result;
  }
  async function loadFile(event) {
    const file = event.target.files[0];
    if (!file) return;
    event.target.value = '';
    get('#import').disabled = true;
    try {
      if (file.size > 1500000) throw Error('حجم فایل بیش از حد است.');
      const text = await file.text();
      // Read only the JSON data block of a private report. Never insert its HTML.
      const embedded = text.match(/<script id="franchise-records" type="application\/json">([\s\S]*?)<\/script>/);
      const rows = JSON.parse(embedded ? embedded[1] : text);
      if (!Array.isArray(rows)) throw Error('فهرست مراکز معتبر نیست.');
      if (!confirm('ورود '+number(rows.length)+' ردیف به استاف؟ مراکز تکراری رد می‌شوند.')) return;
      const result = await submit({action:'import', rows});
      sessionStorage.setItem('franchise-import',number(result.added)+' مرکز جدید · '+number(result.skipped)+' تکراری');
      location.reload();
    } catch (error) {
      notify(error instanceof SyntaxError ? 'فایل گزارش یا فهرست JSON را انتخاب کنید.' : error.message);
    } finally {
      get('#import').disabled = false;
    }
  }

  function calculator(row) {
    const fields = ['fee','months','cost','margin'].map(id => get('#'+id));
    function calculate() {
      const [fee,months,cost,margin] = fields.map(input => input.valueAsNumber);
      const result = get('#estimate');
      result.textContent = '';
      if (!(fee >= 0 && Number.isInteger(months) && months > 0 && months <= 120)) return;
      result.textContent = 'سهم ماهانه حق ورود با تقسیم ساده بر مدت قرارداد، '+number(fee/months)+' میلیون تومان.';
      if (cost >= 0 && margin > 0) {
        result.textContent += ' برای پوشش این مبلغ و هزینه ثابت، حداقل '+number(Math.ceil((fee/months+cost)/margin))+' دوره فروش در ماه لازم است.';
      }
    }
    if (row.fee && row.months) {
      fields[0].value = row.fee;
      fields[1].value = row.months;
    }
    fields.forEach(input => input.addEventListener('input',calculate));
    calculate();
  }
  function tracking(row) {
    const form = get('#track');
    if (!token) {
      form.remove();
      get('#history').remove();
      return;
    }
    const select = form.elements.stage;
    for (const [key,label] of Object.entries(stages)) {
      const option = new Option(label, key);
      if (key === 'approved') option.disabled = !['qualified','approved'].includes(row.stage);
      if (['contacted','replied','negotiation','meeting','won'].includes(key)) {
        option.disabled = ['new','qualified','closed'].includes(row.stage);
      }
      select.add(option);
    }
    select.value = row.stage;
    form.elements.follow_up.value = row.follow_up || '';
    for (const event of [...row.events].reverse()) {
      const line = add(get('#history'),'li',date(event.day)+' · '+stages[event.stage]);
      if (event.follow_up) add(line,'small','پیگیری '+date(event.follow_up));
      if (event.note) add(line,'p',event.note);
    }
    form.onsubmit = async event => {
      event.preventDefault();
      if (select.value === 'approved' && row.stage !== 'approved' &&
          !confirm('متن پیشنهادی برای '+row.name+' تأیید شود؟ پیام ارسال نمی‌شود.')) return;
      const button = form.querySelector('button');
      button.disabled = true;
      try {
        await submit({action:'update', id:row.id, version:row.version, ...Object.fromEntries(new FormData(form))});
        location.hash = 'record-'+row.id;
        location.reload();
      } catch (error) {
        form.querySelector('.error').textContent = error.message;
        button.disabled = false;
      }
    };
  }

  function display(row, expand) {
    current = row;
    profile.hidden = !row;
    for (const entry of list.children) entry.setAttribute('aria-pressed', String(entry.dataset.phone===row?.phone));
    if (!row) return;
    profile.replaceChildren(get('#detail').content.cloneNode(true));
    get('#area').textContent = [row.city,row.area,'بررسی '+date(row.checked)].filter(Boolean).join(' · ');
    get('h2').textContent = row.name;
    add(get('nav'),'bdi',row.phone).dir = 'ltr';
    for (const [url,label] of [[row.source,'منبع'],[row.map,'نقشه']]) {
      if (!url) continue;
      const link = add(get('nav'),'a',label+' ↗');
      link.href = url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
    }
    get('#reason').textContent = row.plan+' · '+row.topic;
    get('#ask').textContent = row.question;
    get('#draft').textContent = row.draft;
    get('#copy').onclick = async event => {
      const button = event.currentTarget;
      try {
        await navigator.clipboard.writeText(row.draft);
        button.textContent = 'کپی شد';
      } catch {
        const range = document.createRange();
        range.selectNodeContents(get('#draft'));
        window.getSelection().removeAllRanges();
        window.getSelection().addRange(range);
        button.textContent = 'متن را کپی کنید';
      }
    };
    calculator(row);
    tracking(row);
    get('#close').onclick = () => {
      board.classList.remove('open');
      list.querySelector('[aria-pressed=true]')?.scrollIntoView({block:'center'});
    };
    if (expand) {
      board.classList.add('open');
      if (get('#close').offsetWidth) profile.scrollIntoView({block:'start'});
    }
  }

  function filter() {
    board.classList.remove('open');
    const search = normalize(get('#search').value);
    const stage = get('#stage')?.value;
    const rows = records.filter(row =>
      (!get('#city').value || row.city === get('#city').value) &&
      (!get('#plan').value || row.plan === get('#plan').value) &&
      (!stage || (stage === 'due' ? due(row) : row.stage === stage)) &&
      normalize([row.name,row.city,row.area,row.phone,row.topic].join(' ')).includes(search)
    );
    get('#count').textContent = number(rows.length)+' مرکز به ترتیب اولویت';
    list.replaceChildren();
    for (const row of rows) {
      const button = add(list,'button','');
      button.dataset.phone = row.phone;
      const info = add(button,'div','');
      add(info,'strong',row.name);
      add(info,'small',[row.city,categories[row.fit][0],row.plan].join(' · '));
      if (token) add(info,'small',stages[row.stage]+(row.follow_up?' · '+date(row.follow_up):''),due(row)?'late':'');
      add(button,'b',number(score(row)),'score');
      button.onclick = () => display(row,true);
    }
    if (!rows.length) add(list,'p',records.length?'موردی با این مشخصات پیدا نشد.':'برای شروع، فایل خصوصی مراکز را وارد کنید.');
    display(rows.includes(current) ? current : rows[0], false);
  }

  records.sort((a,b)=>score(b)-score(a) || a.name.localeCompare(b.name,'fa'));
  options('#city',records.map(row=>row.city));
  options('#plan',records.map(row=>row.plan));
  if (token) {
    for (const [value,label] of Object.entries(stages)) get('#stage').add(new Option(label,value));
    get('#scope').textContent = 'عملکرد ۳۰ روز اخیر · '+number(records.filter(due).length)+' پیگیری سررسیده';
    get('#import').onclick = () => get('#file').click();
    get('#file').onchange = loadFile;
    const status = sessionStorage.getItem('franchise-import');
    if (status) notify(status);
    sessionStorage.removeItem('franchise-import');
    current = records.find(row => location.hash === '#record-'+row.id);
  } else {
    get('.actions').remove();
    get('#stage').remove();
    get('#scope').textContent = 'فهرست اولیه · شماره‌های عمومی، پیش از تماس · برای ثبت پیگیری همین فایل را در بخش جذب نمایندگی استاف وارد کنید.';
  }
  counts();
  get('.toolbar').addEventListener('input',filter);
  const selected = current;
  filter();
  if (selected) display(selected,true);
})();
