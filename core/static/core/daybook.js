/* The live dashboard is an isolated visual surface inside the Staff navigation. */
import {district, cityColor, region} from './daybook-stage.js?v=2';

(() => {
  'use strict';
  const host = document.getElementById('daily-view');
  if (!host || !host.attachShadow) return;
  const root = host.attachShadow({mode:'open'});
  root.append(document.getElementById('daily-content').content.cloneNode(true));
  const $ = id => root.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c =>
    ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const num = n => n == null ? '—' : Number(n).toLocaleString('fa-IR',{maximumFractionDigits:6});
  const sum = a => Math.round(a.reduce((x,y)=>x+y,0)*1e6)/1e6;
  const pct = (x,total) => total ? num(Math.round(1000*x/total)/10)+'٪' : '—';
  const diff = (a,b) => Math.round((a-b)*1e6)/1e6;
  const signed = n => n < 0 ? num(-n)+' کمتر' : n > 0 ? num(n)+' بیشتر' : 'بدون تغییر';
  const paths = {
    expand:'M9 4H4v5m11-5h5v5M4 15v5h5m6 0h5v-5',collapse:'M4 9h5V4m6 0v5h5M4 15h5v5m6 0v-5h5',
    folder:'M3 6V4h7l3 3h8v13H3z M3 10h18',
    calendar:'M3 5h18v16H3z M3 10h18 M8 3v4m8-4v4 M8 14h2m4 0h2m-8 3h2',
    pause:'M8 5v14m8-14v14',play:'M6 4l13 8L6 20z',x:'M5 5l14 14M5 19L19 5',
    refresh:'M20 5v6h-6 M20 11a8 8 0 1 0-2 7',
    arrow:'M20 12H4m7-7l-7 7 7 7',
    money:'M3 7l13-4 1 4M3 7h17v13H3zM21 12h-6v4h6z',
    leads:'M9 12a4 4 0 1 0 0-8 4 4 0 1 0 0 8M2 21a7 6 0 0 1 14 0M19 6v6m-3-3h6',
    team:'M5 4h14v16H5z M9 9h6m-6 4h6m-6 4h3'
  };
  const icon = key => `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[key]}"/></svg>`;
  root.querySelectorAll('i[data-icon]').forEach(i=>i.innerHTML=icon(i.dataset.icon));
  const menu=document.getElementById('db-menu');
  function toggleMenu(on){
    document.body.classList.toggle('db-menu-on',on);
    menu.setAttribute('aria-expanded',on);
    if(on)document.querySelector('.app-sidebar summary')?.focus();
    else menu.focus({preventScroll:true});
  }
  menu.onclick=()=>toggleMenu(true);
  document.getElementById('db-shade').onclick=()=>toggleMenu(false);
  document.addEventListener('keydown',e=>{
    if(e.key==='Escape' && document.body.classList.contains('db-menu-on'))toggleMenu(false);
  });
  const page = root.querySelector('.page');
  let d = JSON.parse(document.getElementById('daybook-data').textContent);
  let mode=host.dataset.mode, days=7, metric='money', focused=new URLSearchParams(location.search).get('branch') || '';
  const theme=['#64efb0','#7bcaff','#c9a7ff','#ffcf77','#ff94a0','#77e4f6'];
  const issues=[], labels={money:'دریافتی',leads:'لید ورودی',visits:'نوبت مراجعه',team:'پرسنل',flowers:'عملکرد گل‌ها',issues:'پیگیری‌ها',archive:'آرشیو گزارش‌ها'};
  let t, branch, chartKey='money', answering=false, busy=false;
  const add = (key,field) => sum(d.branches.map(b=>field !== undefined ? b[key][field]||0 : b[key]||0));
  const totalSeries = key => d.dates.map((_,i)=>add(key,i));
  const latest = series => series.at(-1);
  const active = b => b.id || b.present || b.reporters || latest(b.income) || b.expense || b.pending || b.created || latest(b.due) || b.tomorrow || Object.keys(b.devices).length;
  function compute(){
    t={income:totalSeries('income'),counts:totalSeries('counts'),due:totalSeries('due'),
       arrived:totalSeries('arrived'),present:d.people.filter(p=>p.entered),
       open:d.people.filter(p=>p.open),late:d.people.filter(p=>p.late),
       reports:d.people.filter(p=>p.reports),attempts:sum(d.flowers.map(f=>f.attempts)),
       calls:d.flowers.filter(f=>f.calls!=null), pending:add('pending'),
       waiting:add('visits','booked'), new:d.leads.new||0};
    issues.length=0;
    function issue(title,count,who,what,target,level='warn'){
      if(count) issues.push({title,count,who,what,target,level});
    }
    issue('سند مالی در انتظار بررسی',t.pending,'حسابداری','مبلغ و وضعیت تأیید را با سند تطبیق دهید.','money','hot');
    issue('لید بدون مسئول',d.unassigned,'سرپرست کال‌سنتر','برای لیدهای ورودی مسئول تعیین کنید.','leads','hot');
    issue('نوبت با وضعیت باز',t.waiting,'پذیرش شعب',d.branches.filter(b=>b.visits.booked).map(b=>b.name+' '+num(b.visits.booked)).join('، ')+'؛ پس از موعد، نتیجه را ثبت کنید.','visits');
    for(const f of d.flowers){
      if(f.claimed!=null && f.claimed!==f.bookings)
        issue('اختلاف رزرو '+f.name,Math.abs(f.claimed-f.bookings),'کال‌سنتر',
          'اعلامی '+num(f.claimed)+'، ثبت سامانه '+num(f.bookings)+'؛ تاریخ ایجاد و لغو را بررسی کنید.','flowers');
    }
    issue('لید جدیدِ دارای مسئول',Math.max(0,t.new-d.newFree),'کال‌سنتر','نتیجهٔ تماس اول را بررسی کنید.','leads');
    issue('پیگیری گذشته از موعد',d.openItems?.backlog,'کال‌سنتر','موعدهای گذشته در کل صف را بازبینی کنید.','leads');
    issue('گزارش پزشک پس از مهلت',d.people.filter(p=>p.doctor==='missing').length,'مدیریت داخلی','تکلیف و ثبت آخرین گزارش را بازبینی کنید.','team');
    issue('خروج باز',t.open.length,'مدیریت داخلی','فقط پس از پایان شیفت کنترل شود.','team');
    issue('ورود بدون گزارش',t.present.filter(p=>!p.reports).length,'مدیریت داخلی','مهلت ارسال و الزام هر فرد را بررسی کنید.','team');
    issue('خرابی باز',d.openItems?.faults,'مسئول فنی','وضعیت رفع خرابی را پیگیری کنید.','/device-issues/manage/');
    issue('وظیفهٔ عقب‌افتاده',d.openItems?.tasks,'مدیریت','مسئول و مهلت انجام را بازبینی کنید.','/tasks/');
  }
  const dot = color => `<i class="dot" style="--dot:${color}"></i>`;
  function poly(points,w,h,max=Math.max(...points,1)){
    return points.map((n,i)=>[+(i*(w-2)/(points.length-1)+1).toFixed(2),+(h-3-n/max*(h-7)).toFixed(2)]);
  }
  function mini(series,color){
    const coords=poly(series.slice(-7),100,52);
    return `<svg class="mini" aria-hidden="true" viewBox="0 0 100 52" fill="none"><path fill="${color}" opacity=".12" d="M${coords.join('L')}V52H1Z"/><path class="trace" pathLength="1" stroke="${color}" stroke-width="2.4" stroke-linejoin="round" d="M${coords.join('L')}"/><circle cx="99" cy="${coords.at(-1)[1]}" r="3" fill="${color}"/></svg>`;
  }
  function cards(){
    const items=[
      ['money','دریافتی تأییدشده',latest(t.income),`میلیون تومان · ${num(latest(t.counts))} تراکنش`,t.income,'#0b442f'],
      ['leads','لید ورودی',latest(d.leadTrend),`${num(d.unassigned)} بدون مسئول · ${num(t.new)} جدید`,d.leadTrend,'#0c426d'],
      ['visits','نوبت مراجعه',latest(t.due),`${num(latest(t.arrived))} مراجعه · ${num(t.waiting)} باز · فردا ${num(add('tomorrow'))}`,t.due,'#3b2467'],
      ['team','ورود پرسنل',t.present.length,`${num(t.late.length)} تأخیر · ${num(t.reports.length)} گزارش‌دهنده`,null,'#463518']
    ];
    $('cards').innerHTML=items.map(([key,title,value,sub,series,wash],i)=>
      `<button class="tile" data-card="${key}" style="--accent:${theme[i]};--wash:${wash}" aria-pressed="${metric===key}">
        <span class="flex label"><i data-icon>${icon(key==='visits'?'calendar':key)}</i>${title}</span>
        <strong>${num(value)}</strong><small>${sub}</small>
        ${series?mini(series,theme[i]):`<svg class="mini" viewBox="0 0 100 52" aria-hidden="true">${[t.present.length,t.reports.length,t.open.length].map((n,j)=>{
          const height=46*n/Math.max(1,t.present.length,t.reports.length);
          return `<rect x="${15+j*25}" y="${50-height}" width="15" rx="4" height="${height}" fill="${theme[i]}" opacity="${1-j*.25}"/>`;
        }).join('')}</svg>`}
      </button>`).join('');
  }
  function graph(){
    branch=d.branches.find(b=>String(b.id)===focused);
    if(!branch) focused='';
    const global=chartKey==='leads', sales=chartKey==='money';
    const series=global?d.leadTrend:(branch||t)[sales?'income':'due'];
    const current=sum(series.slice(-days)), previous=sum(series.slice(-2*days,-days));
    const delta=diff(current,previous);
    $('metric').textContent='روند '+labels[chartKey];
    $('unit').textContent=sales?'میلیون تومان':'تعداد';
    $('branch').hidden=global;
    $('branch').innerHTML='<option value="">کل مجموعه</option>'+d.branches.map(b=>`<option value="${b.id}">${esc(b.name)}</option>`).join('');
    $('branch').value=focused;
    root.querySelectorAll('[data-days]').forEach(b=>b.setAttribute('aria-pressed', Number(b.dataset.days)===days));
    $('compare').innerHTML=`<strong>${num(current)}</strong> در برابر ${num(previous)} دورهٔ قبل · <b class="${delta>0?'up':delta<0?'down':''}">${signed(delta)}</b>${previous?' ('+pct(Math.abs(delta),previous)+')':''}`;
    const points=series.slice(-Math.max(2,days)), dates=d.dates.slice(-points.length);
    const prior=days===1?[]:series.slice(-2*days,-days);
    const scale=Math.max(...points,...prior,1);
    const coords=poly(points,600,148,scale), line='M'+coords.join('L');
    const before=prior.length?'M'+poly(prior,600,148,scale).join('L'):'';
    const color=theme[global?1:sales?0:2];
    $('plot').innerHTML=`<svg viewBox="0 0 600 148" preserveAspectRatio="none" aria-hidden="true">
      <defs><linearGradient id="tint" x1="0" x2="0" y1="0" y2="1"><stop stop-color="${color}" stop-opacity=".35"/><stop offset="1" stop-color="${color}" stop-opacity="0"/></linearGradient></defs>
      ${[5,40,75,110,145].map(y=>`<path d="M0 ${y}H600" stroke="#7195aa40" stroke-dasharray="3 5"/>`).join('')}
      <path d="${line}V148H1Z" fill="url(#tint)"/>
      ${before?`<path d="${before}" stroke="#c3daed" stroke-opacity=".62" stroke-width="1.7" fill="none" stroke-dasharray="6 6" stroke-linejoin="round"/>`:''}
      <path d="${line}" stroke="${color}" opacity=".125" stroke-width="10" fill="none" stroke-linejoin="round"/>
      <path class="trace" d="${line}"  pathLength="1" stroke="${color}" stroke-width="3" fill="none" stroke-linejoin="round"/>
      ${coords.map(([x,y],i)=>`<circle data-point="${i}" cx="${x}" cy="${y}" r="${days===30?2.3:4}" fill="#07131d" stroke="${color}" stroke-width="2"/>${i===coords.length-1?`<circle cx="${x}" cy="${y}" r="9" fill="${color}" opacity=".22"/>`:''}`).join('')}
      </svg><output hidden></output>`;
    const tooltip=$('plot').querySelector('output');
    points.forEach((value,i)=>{
      const x=100*i/(points.length-1), half=50/(points.length-1);
      const button=document.createElement('button');
      button.className='point';
      button.style.left=Math.max(0,x-half)+'%';
      button.style.right=Math.max(0,100-x-half)+'%';
      button.setAttribute('aria-label',dates[i]+' · '+num(value)+(prior.length?' | قبل '+num(prior[i]):''));
      const marker=$('plot').querySelector('[data-point="'+i+'"]');
      const show=()=>{
        $('plot').querySelector('.lit')?.classList.remove('lit');
        marker.classList.add('lit');
        tooltip.textContent=button.getAttribute('aria-label');
        tooltip.hidden=false;
        tooltip.style.left=Math.max(0,Math.min($('plot').clientWidth-tooltip.offsetWidth,$('plot').clientWidth*x/100-tooltip.offsetWidth/2))+'px';
      };
      button.onpointerenter=button.onfocus=button.onclick=show;
      button.onpointerleave=button.onblur=()=>{marker.classList.remove('lit');tooltip.hidden=true;};
      $('plot').append(button);
    });
    $('unit').textContent+=(prior.length?' · خط‌چین دورهٔ قبل':'');
    $('legend').innerHTML=`<span>${dates[0].slice(5)}</span><button data-open="${chartKey}">جزئیات روز گزارش ←</button><span>${dates.at(-1).slice(5)}</span>`;
  }
  // Replay only changes the branch scene. The rest of the report remains at
  // extraction time, so that bookings, visits and approvals cannot be conflated.
  let layer='money', hour=0, timer=null, locations=[], canReplay=false, mix='branch';
  const clock=h=>String(h).replace(/\d/g,v=>'۰۱۲۳۴۵۶۷۸۹'[v]);
  const through=h=>clock(h===d.lastHour ? d.through : String(h+1).padStart(2,'0')+':00');
  const expand=$('expand');
  function focusPage(on){
    document.body.classList.toggle('daybook-focus',on);
    expand.setAttribute('aria-pressed',on);
    expand.title=on?'بازگشت به منوی استاف':'نمای تمام‌صفحه';
    expand.setAttribute('aria-label',expand.title);
    expand.innerHTML=icon(on?'collapse':'expand');
    if(on)window.scrollTo(0,0);
  }
  expand.onclick=()=>focusPage(expand.getAttribute('aria-pressed')!=='true');
  document.addEventListener('keydown',e=>{
    if(e.key==='Escape' && !$('panel').open && expand.getAttribute('aria-pressed')==='true')focusPage(false);
  });
  function cityReading(b){
    if(layer==='visits')return [latest(b.arrived),latest(b.due),b.visits.booked||0];
    if(layer==='tomorrow')return [b.tomorrow,latest(b.due)-(b.visits.cancelled||0),0];
    if(!canReplay||hour===d.lastHour)return [latest(b.income),latest(b.counts),0];
    return [sum(b.hourly.slice(0,hour+1)),sum(b.receipts.slice(0,hour+1)),0];
  }
  function showCities(){
    const money=layer==='money',visits=layer==='visits',playing=timer!==null;
    const past=money && canReplay && hour<d.lastHour;
    const readings=locations.map(cityReading), total=sum(readings.map(r=>r[0]));
    $('citySum').textContent=money?num(total)+' میلیون تومان':num(total)+(visits?' مراجعه':' نوبت فردا');
    root.querySelectorAll('[data-layer]').forEach(x=>x.setAttribute('aria-pressed',x.dataset.layer===layer));
    $('cities').querySelectorAll('button').forEach((el,i)=>{
      const [value,n,open]=readings[i], b=locations[i];
      const percent=total?Math.min(100,Math.max(0,100*value/total)):0;
      const desc=money?num(n)+' تراکنش':visits?'از '+num(n)+' نوبت · '+num(open)+' باز':'بدون لغوها';
      const last=money?num(b.hourly?.[hour]||0):'';
      const foot=money?(past||playing?'در این ساعت '+last:'سهم '+pct(value,total)):
        visits?num(b.visits.no_show||0)+' عدم مراجعه':signed(value-n)+(value===n?'':' از روز گزارش');
      const field=el.querySelector('.reading');
      if(field.textContent!==num(value)){
        field.textContent=num(value);
        field.classList.remove('tick');
        void field.offsetWidth;
        field.classList.add('tick');
      }
      el.querySelector('.city-unit').textContent=money?'میلیون':visits?'مراجعه':'نوبت';
      el.querySelector('.city-break').textContent=desc;
      el.querySelector('.city-foot').textContent=foot;
      const portions=el.querySelectorAll('.portion i');
      const split=[value,open,b.visits.no_show||0,b.visits.cancelled||0];
      portions.forEach((bar,j)=>{
        const width=visits?(n?100*split[j]/n:0):(j===0?percent:0);
        bar.style.width=width+'%';
      });
      el.classList.toggle('outcomes',visits);
      const gain=el.querySelector('.gain');
      const showGain=money && (past||playing) && b.hourly?.[hour]>0;
      gain.hidden=!showGain;
      if(showGain && gain.dataset.hour!==String(hour)){
        gain.dataset.hour=hour;
        const tag=document.createElement('span');
        tag.textContent='+'+last;
        gain.replaceChildren(tag);
      }
      el.setAttribute('aria-pressed',String(b.id)===focused);
      el.style.setProperty('--daylight',money && canReplay ? Math.max(.15,Math.sin((hour-6)*Math.PI/13)) : .65);
      el.style.setProperty('--sun-y',(money && canReplay ? Math.abs(13-hour)*2.1 : 0)+'px');
    });
    $('replay').hidden=!money||!canReplay;
    if(money && canReplay){
      $('hour').value=hour;
      $('hourText').textContent='تا '+through(hour);
      $('hour').setAttribute('aria-valuetext','تا ساعت '+through(hour)+' تهران');
      $('histogram').querySelectorAll('i').forEach((e,i)=>{
        e.classList.toggle('elapsed',i<=hour);
        e.classList.toggle('cursor',i===hour);
      });
      $('playDay').innerHTML=icon(playing?'pause':'play')+(playing?'توقف':'بازپخش روز');
      $('playDay').setAttribute('aria-pressed',playing);
      $('playDay').disabled=!d.lastHour;
      $('latest').disabled=!past&&!playing;
    }
    const note=money ? (canReplay?'زمان وقوع تراکنش‌های تأییدشده · تهران':'جمع روزانه · دادهٔ ساعتی در دسترس نیست') :
      'مقایسه با نوبت‌های روز گزارش، بدون لغوها';
    const intro=past||playing?'بازپخش فقط در این بخش':'نمای شماتیک شعب';
    const outcomeKey=['مراجعه','باز','عدم مراجعه','لغو'].map((l,i)=>
      `<span>${dot(['#65edb7','#ffc977','#ff899b','#829ab2'][i])}${l}</span>`).join('');
    $('caption').innerHTML=(visits?`<span class="outcome-key">${outcomeKey}</span>`:`<span>${intro} · ${note}</span>`)+
      `<button data-open="${money?'money':'visits'}">${money?'جزئیات مالی':'وضعیت نوبت‌ها'} ←</button>`;
  }
  function stopDay(){
    if(timer!==null){clearInterval(timer);timer=null;}
  }
  function makeCities(){
    stopDay();
    locations=d.branches.filter(b=>b.id||b.counts.at(-1)||latest(b.due)||b.tomorrow||b.expense||b.pending);
    locations.sort((a,b)=>region(a.name)-region(b.name)||a.id-b.id);
    const busyLocations=locations.filter(b=>latest(b.counts)||latest(b.due)||b.tomorrow);
    const quiet=busyLocations.length ? locations.filter(b=>!busyLocations.includes(b)) : [];
    if(busyLocations.length)locations=busyLocations;
    $('quiet').hidden=!quiet.length;
    $('quiet').innerHTML=quiet.map(b=>`<button data-focus="${b.id}">${esc(b.name)} ↖</button>`).join(' · ')+
      ' · بدون دریافتی تأییدشده و نوبت در این نما';
    $('cities').classList.toggle('many',locations.length>3);
    $('panorama').hidden=locations.length===0;
    canReplay=Number.isInteger(d.lastHour) && d.lastHour>=0 && d.lastHour<=23 &&
      d.branches.every(b=>b.hourly?.length===24 && b.receipts?.length===24);
    hour=canReplay?d.lastHour:0;
    const key=JSON.stringify(locations.map(b=>[b.id,b.name]));
    if($('cities').dataset.list!==key){
      $('cities').dataset.list=key;
      $('cities').innerHTML=locations.map((b,i)=>{
        const kind=region(b.name);
        return `<button class="city" data-city="${b.id}" style="--city:${cityColor(kind)};--index:${i}" title="مشاهدهٔ تحلیل ${esc(b.name)}">
          <span class="city-text"><span class="city-title">${esc(b.name)} <span aria-hidden="true">↖</span></span>
          <span class="city-amount"><strong class="reading"></strong><small class="city-unit"></small></span>
          <span class="city-break"></span><span class="portion"><i></i><i></i><i></i><i></i></span><span class="city-foot"></span></span>
          ${district(kind,i)}<span class="gain" dir="ltr" hidden></span></button>`;
      }).join('');
    }
    if(canReplay){
      const hourly=Array.from({length:hour+1},(_,h)=>sum(locations.map(b=>b.hourly[h])));
      const max=Math.max(...hourly,.001);
      $('histogram').innerHTML=hourly.map((v,h)=>{
        const slices=v?locations.map(b=>`<span style="height:${100*b.hourly[h]/v}%;background:${cityColor(region(b.name))}"></span>`).join(''):'';
        return `<i style="height:${v?Math.max(3,100*v/max):0}%">${slices}</i>`;
      }).join('');
      $('hourLabels').innerHTML=hourly.map((_,h)=>`<span>${h%4===0?clock(String(h).padStart(2,'0')):''}</span>`).join('');
      $('hour').max=hour;
      $('ruler').style.setProperty('--slots',hour+1);
    }
    showCities();
  }
  $('hour').oninput=()=>{stopDay();hour=Number($('hour').value);showCities();};
  $('latest').onclick=()=>{stopDay();hour=d.lastHour;showCities();};
  $('playDay').onclick=()=>{
    if(timer!==null){stopDay();showCities();return;}
    if(hour===d.lastHour){
      const first=Array.from({length:d.lastHour+1},(_,h)=>h).find(h=>locations.some(b=>b.receipts[h]));
      hour=Math.max(0,(first??0)-1);
    }
    timer=setInterval(()=>{
      hour=Math.min(d.lastHour,hour+1);
      if(hour===d.lastHour)stopDay();
      showCities();
    },720);
    showCities();
  };
  function pauseDay(){
    if(timer!==null){stopDay();showCities();}
  }
  document.addEventListener('visibilitychange',()=>{if(document.hidden)pauseDay();});
  function pickCity(id){
    stopDay();
    focused=id===focused?'':id;
    const b=locations.find(x=>String(x.id)===focused);
    chartKey=metric=layer==='money'?'money':'visits';
    cards();graph();showCities();
    if(!b){reply(summary());return;}
    if(layer==='money' && canReplay && hour<d.lastHour){
      const [amount,n]=cityReading(b);
      reply(`${b.name} تا ${through(hour)} · ${num(amount)} میلیون در ${num(n)} تراکنش. در همین ساعت ${num(b.hourly[hour])} میلیون تومان ثبت شده است.`,'بازپخش دریافتی · '+d.date);
    }else if(layer==='money'){
      reply(answer('فروش '+b.name),'تحلیل شعبه · '+d.date);
    }else{
      reply(`${b.name} · از ${num(latest(b.due))} نوبت روز گزارش، ${num(latest(b.arrived))} مراجعه، ${num(b.visits.no_show||0)} عدم مراجعه، ${num(b.visits.cancelled||0)} لغو و ${num(b.visits.booked||0)} نوبت باز داریم. برای ${d.tomorrow} هم ${num(b.tomorrow)} نوبت ثبت شده است.`,'وضعیت شعبه · '+d.date);
    }
    root.querySelector('.twins').scrollIntoView({block:'nearest',behavior:stopped?'instant':'smooth'});
  }

  function shares(){
    const total=latest(t.income), parts=[];
    if(mix==='branch'){
      d.branches.filter(b=>latest(b.income)>0).forEach(b=>parts.push({name:b.name,id:b.id,value:latest(b.income),color:cityColor(region(b.name))}));
    }else{
      const categories=new Map();
      for(const b of d.branches)for(const [name,item] of Object.entries(b[mix])){
        categories.set(name,(categories.get(name)||0)+item.amount);
      }
      [...categories].sort((a,b)=>b[1]-a[1]).forEach(([name,value],i)=>parts.push({name,value,color:theme[i%theme.length]}));
    }
    let offset=0;
    const arcs=parts.map(({color,value},i)=>{
      const size=total?100*value/total:0;
      const arc=`<circle data-arc="${i}" cx="60" cy="60" r="48" stroke="${color}" stroke-width="12" pathLength="100" stroke-dasharray="${size} 100" stroke-dashoffset="${-offset}"/>`;
      offset+=size;
      return arc;
    });
    root.querySelectorAll('[data-mix]').forEach(x=>x.setAttribute('aria-pressed',x.dataset.mix===mix));
    $('share').innerHTML=`<button data-open="money" class="donut" aria-label="جزئیات دریافتی"><svg viewBox="0 0 120 120" fill="none"><circle cx="60" cy="60" r="48" stroke="#253948" stroke-width="12"/>${arcs.join('')}</svg><span><b>${num(total)}</b><small>میلیون تومان</small></span></button>
      <div class="partners">${parts.map((p,i)=>`<button ${mix==='branch'?'data-focus="'+p.id+'"':'data-open="money"'} data-part="${i}" title="${num(p.value)} میلیون تومان">${dot(p.color)}${esc(p.name)}<b>${pct(p.value,total)}</b></button>`).join('')||'<small>هنوز دریافتی تأیید نشده است.</small>'}</div>`;
    $('share').querySelectorAll('[data-part]').forEach((el,i)=>{
      const arc=$('share').querySelector('[data-arc="'+i+'"]');
      const highlight=on=>{
        arc.style.strokeWidth=on?'17':'12';
        $('share').querySelector('.donut b').textContent=num(on?parts[i].value:total);
      };
      el.onpointerenter=el.onfocus=()=>highlight(true);
      el.onpointerleave=el.onblur=()=>highlight(false);
    });
  }
  function flowerArt(i){
    const c=['#d0a6ff','#79deff','#ff939e','#ffd580','#66efbe'][i%5];
    const petals=Array.from({length:7},(_,k)=>`<ellipse cx="16" cy="8" rx="4" ry="7" transform="rotate(${k*360/7} 16 16)" fill="${c}" opacity=".79"/>`);
    return `<svg class="bloom" viewBox="0 0 32 32" aria-hidden="true" style="--delay:${.15*i}s">${petals.join('')}<circle cx="16" cy="16" r="5" fill="#192d3c"/><circle cx="16" cy="16" r="3" fill="#ffe4ab"/></svg>`;
  }

  function panels(){
    const top=Math.max(1,...d.flowers.map(f=>f.attempts));
    $('flowers').innerHTML=`<div class="flex row muted"><span>تلاش پیگیری</span><span>رزرو</span></div>`+
      d.flowers.slice(0,5).map((f,i)=>`<button class="flower" data-open="flowers"><span>${flowerArt(i)}${esc(f.name)}</span><div class="track"><i style="width:${100*f.attempts/top}%"></i></div>${num(f.attempts)}<b>${num(f.bookings)}</b></button>`).join('')+
      `<small>مجموع ${num(t.attempts)} تلاش و ${num(d.sources.call_center||0)} رزرو</small>`;
    $('issueCount').textContent='همه ('+num(issues.length)+')';
    $('issues').innerHTML=issues.slice(0,4).map(x=>`<button class="issue" data-open="issues"><b class="${x.level}">${num(x.count)}</b><span>${esc(x.title)}</span>‹</button>`).join('')||'<small>در شاخص‌های بررسی‌شده مورد بازی دیده نشد.</small>';
    const office=d.openItems;
    const items=[['نوبت ایجادشده',latest(d.bookingTrend),'visits'],['جلسات دستگاه',sum(d.branches.flatMap(b=>Object.values(b.devices))),'visits'],['خروج باز',t.open.length,'team'],['گزارش پزشکان',d.people.filter(p=>p.doctor==='sent').length,'team']];
    if(office) items.push(['خرابی باز',office.faults,'/device-issues/manage/'],['درخواست باز',office.requests,'/service-requests/'],['کار عقب‌افتاده',office.tasks,'/tasks/'],['مصوبه معوق',office.minutes,'/meeting-minutes/dashboard/']);
    $('shelf').innerHTML=items.map(([title,n,dest])=>dest.startsWith('/')?`<a href="${dest}">${title}<b>${num(n)}</b></a>`:`<button data-open="${dest}">${title}<b>${num(n)}</b></button>`).join('');
  }


  // Only templates and numeric data may supply markup. Escape all labels.
  function table(header, rows){
    if(!rows.length) return '<p class="muted">موردی ثبت نشده است.</p>';
    return `<div class="scroll"><table><thead><tr>${header.map(h=>'<th>'+h+'</th>').join('')}</tr></thead><tbody>${rows.map(r=>'<tr>'+r.map(v=>`<td class="${String(v).length>24?'wrap':''}">${typeof v==='number'?num(v):esc(v??'—')}</td>`).join('')+'</tr>').join('')}</tbody></table></div>`;
  }
  function detail(key){
    const units=d.branches.filter(active);
    if(key==='money'){
      const groups=type=>units.flatMap(b=>Object.entries(b[type]).map(([name,item])=>[b.name,name,item.count,item.amount]));
      return `<p>دریافتی تأییدشده <b class="up">${num(latest(t.income))}</b> · هزینهٔ ثبت‌شده ${num(add('expense'))} میلیون تومان</p>`+
        table(['شعبه','دریافتی','تراکنش دریافتی','هزینه','معلق / اصلاح'],units.map(b=>[b.name,latest(b.income),latest(b.counts),b.expense,b.pending]))+
        '<h3>روش پرداخت</h3>'+table(['شعبه','روش','تعداد','میلیون تومان'],groups('payments'))+
        '<h3>نوع خدمت</h3>'+table(['شعبه','خدمت','تعداد','میلیون تومان'],groups('services'))+
        '<h3>اسناد خارج از جمع تأییدشده</h3>'+table(['وضعیت','نوع','تعداد','میلیون تومان'],d.review.map(r=>[r.state==='pending'?'در انتظار':'نیازمند اصلاح',r.kind==='income'?'درآمد':'هزینه',r.count,r.amount]))+
        '<a class="detail-link" href="/finance/">بررسی اسناد مالی ←</a>';
    }
    if(key==='leads'){
      const types={new:'جدید',contacted:'تماس گرفته شده',appointment:'نوبت گرفته',visited:'مراجعه کرده',won:'فروش موفق',lost:'از دست رفته'};
      return `<p>ورودی ${num(latest(d.leadTrend))} · بدون مسئول ${num(d.unassigned)} · جدید بدون مسئول ${num(d.newFree)}</p>
      <p class="muted">وضعیت فعلی لیدهایی که در روز گزارش وارد شده‌اند.</p>`+
        table(['وضعیت لیدهای ورودی','تعداد','سهم'],Object.entries(types).map(([k,v])=>[v,d.leads[k]||0,pct(d.leads[k]||0,latest(d.leadTrend))]))+
        '<p>«تماس گرفته شده» وضعیت لید است. تعداد تماس واقعی از این آمار مشخص نمی‌شود.</p><a class="detail-link" href="/lead-management/">مدیریت لیدها ←</a>';
    }
    if(key==='visits'){
      const sources={call_center:'کال‌سنتر',receptionist:'پذیرش',admin:'مدیریت',independent:'مستقل'};
      const booking=Object.entries(d.sources).map(([k,n])=>(sources[k]||'سایر')+' '+num(n)).join('، ');
      return `<p>ایجادشده در روز گزارش، شامل لغوها <b>${num(latest(d.bookingTrend))}</b> · ${booking}</p>
         <h3>بر اساس تاریخ مراجعه</h3><p class="muted">مراجعه شامل وضعیت‌های «مراجعه کرده» و «انجام شد» است. فردا ${d.tomorrow}، بدون لغوها.</p>`+
        table(['شعبه','کل','مراجعه','عدم مراجعه','لغو','باز','فردا'],units.map(b=>[b.name,latest(b.due),latest(b.arrived),b.visits.no_show||0,b.visits.cancelled||0,b.visits.booked||0,b.tomorrow]).concat([['مجموع',latest(t.due),latest(t.arrived),add('visits','no_show'),add('visits','cancelled'),t.waiting,add('tomorrow')]]))+
        '<h3>جلسات دستگاه</h3>'+table(['شعبه','کل ثبت‌ها','انجام شد','رزرو','لغو'],units.map(b=>[b.name,sum(Object.values(b.devices)),b.devices.completed||0,b.devices.booked||0,b.devices.cancelled||0]))+
        '<a class="detail-link" href="/appointments/">نوبت‌ها ←</a> · <a class="detail-link" href="/device-bookings/">برنامه دستگاه‌ها ←</a>';
    }
    if(key==='flowers'){
      return `<p>${t.calls.length?num(sum(t.calls.map(f=>f.calls)))+' تماس اعلامی از '+num(t.calls.length)+' حساب':'تعداد تماس اعلامی مشخص نیست'} · ${num(t.attempts)} تلاش پیگیری · ${num(d.sources.call_center||0)} رزرو سیستمی</p>`+
        table(['گل','تماس اعلامی','تلاش ثبت‌شده','رزرو اعلامی','رزرو ثبت‌شده','اختلاف ثبت'],d.flowers.map(f=>[f.name,f.calls,f.attempts,f.claimed,f.bookings,f.claimed==null?'—':f.bookings-f.claimed]))+
        '<p class="muted">خوداظهاری از عبارت عددی روشن در متن یا رونویسی صوت استخراج می‌شود. خط تیره یعنی مقدار قابل استخراج نیست. تلاش پیگیری تماس قطعی نیست. رزرو بر اساس زمان ایجاد است.</p>';
    }
    if(key==='team'){
      const names=people=>people.map(p=>esc(p.name)).join('، ')||'—';
      const states={sent:'ثبت کرده',missing:'موظف، پس از مهلت بدون گزارش',open:'شیفت یا مهلت باز',unknown:'الزام نامشخص',exempt:'معاف، تعطیل یا مرخصی تأییدشده'};
      const docs=d.people.filter(p=>p.doctor);
      return `<p>${num(t.present.length)} ورود · ${num(t.late.length)} تأخیر · ${num(t.open.length)} خروج باز · ${num(d.referrers)} حساب معرف جدا شد</p>`+
        table(['شعبه','ورود','تأخیر','گزارش‌دهنده'],units.map(b=>[b.name,b.present,b.late,b.reporters]))+
        '<h3>پوشش گزارش پزشکان</h3>'+table(['وضعیت','تعداد','پزشک'],Object.entries(states).map(([k,v])=>{
          const people=docs.filter(p=>p.doctor===k);
          return [v,people.length,people.map(p=>p.name).join('، ')||'—'];
        }))+
        `<p class="muted">بر اساس شناسهٔ حساب فعال، تاریخ شروع، برنامه شخصی یا گروه شیفت و مرخصی تأییدشده. تا پایان روز، مهلت را باز در نظر می‌گیریم. برنامهٔ شعبه به‌تنهایی ملاک نیست.</p>
         <h3>تأخیرهای ثبت‌شده</h3>`+table(['نام','شعبه','ورود'],t.late.map(p=>[p.name,p.branch,p.entered]))+
        `<p>خروج باز · ${names(t.open)}</p><p>ورود بدون گزارش · ${names(t.present.filter(p=>!p.reports))}</p>
         <p class="muted">تردد یا گزارش ناقص به‌تنهایی غیبت یا تخلف محسوب نمی‌شود.</p>
         <h3>${num(sum(t.reports.map(p=>p.reports)))} گزارش از ${num(t.reports.length)} نفر · ${num(sum(t.reports.map(p=>p.audio)))} صوت در صف</h3>`+
         table(['نام','شعبه','موضوع‌های گزارش'],t.reports.map(p=>[p.name,p.branch,p.topics]))+
         '<a class="detail-link" href="/reports/">گزارش‌های پرسنل ←</a> · <a class="detail-link" href="/attendance/team/">کنترل تردد ←</a>';
    }
    if(key==='issues'){
      return issues.map((x,i)=>`<div class="note"><b class="${x.level}">${num(i+1)}. ${esc(x.title)} · ${num(x.count)}</b>
        <p>${esc(x.what)}</p><div class="flex row"><small>پیشنهاد پیگیری با ${esc(x.who)}</small>
        ${x.target.startsWith('/')?`<a class="detail-link" href="${x.target}">بررسی</a>`:`<button data-open="${x.target}">بررسی</button>`}
        <a class="btn" href="/my-office/?focus=${encodeURIComponent(x.target.replaceAll('/',''))}#my-office">پیش‌نویس کار</a></div></div>`).join('')||'<p>مورد بازی در شاخص‌های بررسی‌شده پیدا نشد.</p>';
    }
    if(key==='archive'){
      return `<a class="btn" href="${host.dataset.home}">بازگشت به امروز</a>
        <h3>نسخه‌های شبانه</h3><p class="muted">اولین ثبت موفق پس از ساعت ۲۰:۳۰ تهران. حداکثر ۹۰ نسخهٔ اخیر نمایش داده می‌شود.</p>
        <div class="archive-links">${archive.map(([v,label])=>`<a class="btn" href="?edition=night&amp;day=${esc(v)}">${esc(label)}</a>`).join('')||'<small>هنوز نسخهٔ شبانه ثبت نشده است.</small>'}</div>
        <h3>بازخوانی یک روز از روی ثبت‌های فعلی</h3>
        <form method="get" id="daypick"><input required type="date" lang="fa" min="2000-01-01" max="${today}" name="day" value="${d.day}"><button type="submit" class="btn">نمایش</button></form>
        <p class="muted">این نما وضعیت فعلی رکوردها و حساب‌های فعال را نشان می‌دهد و ممکن است با نسخهٔ شبانه تفاوت داشته باشد.</p>`;
    }
  }
  function openPanel(key){
    pauseDay();
    $('modalName').textContent=labels[key]+' · '+d.date;
    $('details').innerHTML=detail(key);
    if(!$('panel').open) $('panel').showModal();
    $('panel').scrollTop=0;
    $('close').focus({preventScroll:true});
  }
  function summary(){
    const leading=d.branches[0], amount=latest(t.income);
    const head=amount && leading ? `${leading.name} با ${num(latest(leading.income))} میلیون تومان، ${pct(latest(leading.income),amount)} از دریافتی را دارد.` : 'دریافتی تأییدشده‌ای وجود ندارد.';
    const next=issues[0];
    const leads=latest(d.leadTrend), prior=d.leadTrend.at(-2);
    const gap=leads!==prior?' ورودی لید '+num(leads)+' مورد است، '+signed(leads-prior)+' از روز قبل.':'';
    return head+gap+' '+(next?`اولویت اول، ${num(next.count)} مورد «${next.title}» است. ${next.what}`:'در شاخص‌های بررسی‌شده مورد باز پیدا نشد.');
  }
  const norm=s=>s.toLowerCase().replace(/ي/g,'ی').replace(/ك/g,'ک').replace(/[\s\u200c؟?،.]/g,'');
  function answer(raw){
    const q=norm(raw);
    const matches=d.branches.filter(b=>b.id && q.includes(norm(b.name)));
    const who=d.flowers.find(f=>q.includes(norm(f.name)));
    const count=/ماه|۳۰روز|30روز/.test(q)?30:/هفته|۷روز|7روز/.test(q)?7:1;
    const rank=[...d.branches].sort((a,b)=>sum(b.income.slice(-count))-sum(a.income.slice(-count)));
    const nameList=ps=>ps.map(p=>p.name).join('، ')||'موردی ثبت نشده';
    if(/بیمار|مریض|پرونده|شمارهتلفن|اطلاعاتشخصی/.test(q))return 'پاسخ‌ها محدود به آمار مدیریتی هستند. مشخصات بیمار در دسترس این بخش نیست.';
    if(/اوج|بهترینساعت|شلوغترینساعت|بیشترینفروشدرساعت|ساعتی|چهساعت|کدامساعت|کدومساعت/.test(q)){
      if(!canReplay||count!==1||/دیروز|لید|مراجعه|پیگیری|تماس|نوبت/.test(q))return 'مقایسهٔ ساعتی برای دریافتی تأییدشدهٔ روز گزارش در دسترس است.';
      const bins=Array.from({length:d.lastHour+1},(_,h)=>sum((matches.length?matches:locations).map(b=>b.hourly[h])));
      const max=Math.max(...bins);
      if(!max)return 'در محدودهٔ انتخابی دریافتی تأییدشده‌ای وجود ندارد.';
      const at=bins.flatMap((v,h)=>v===max?[clock(String(h).padStart(2,'0')+':00')+' تا '+through(h)]:[]);
      return (matches.map(b=>b.name).join(' و ')||'کل مجموعه')+' · بیشترین دریافتی در بازهٔ '+at.join(' و ')+'، '+num(max)+' میلیون تومان برای هر بازه. مبنا ساعت تراکنش است.';
    }
    if(/دستگاه|خدمت|پکیج|لیپولیتیک|روشپرداخت|کارتخوان|دایا|اسکینکر/.test(q)){
      const bs=matches.length?matches:d.branches;
      if(/جلسه|جلسات|انجام|نوبت|رزرو/.test(q))
        return 'جلسات دستگاه در روز گزارش · '+bs.filter(active).map(b=>b.name+' '+num(sum(Object.values(b.devices)))+' ثبت، '+num(b.devices.completed||0)+' انجام شده').join('، ');
      const group=/پرداخت|کارتخوان/.test(q)?'payments':'services';
      const totals=new Map();
      for(const b of bs)for(const [key,item] of Object.entries(b[group])){
        totals.set(key,(totals.get(key)||0)+item.amount);
      }
      return 'دریافتی روز گزارش به میلیون تومان · '+([...totals].sort((a,b)=>b[1]-a[1]).map(([k,v])=>k+' '+num(v)).join('، ')||'بدون ثبت تأییدشده');
    }
    if(/پزشک|دکتر/.test(q)){
      return ['ثبت کرده','بعد از مهلت بدون گزارش','مهلت باز','نامشخص','معاف'].map((l,i)=>
        l+' '+num(d.people.filter(p=>p.doctor===['sent','missing','open','unknown','exempt'][i]).length)).join(' · ');
    }
    if(/تاخیر|تأخیر|دیر/.test(q))return t.late.map(p=>p.name+' ('+p.branch+'، '+p.entered+')').join('، ')||'تأخیری ثبت نشده است.';
    if(/خروج/.test(q))return 'خروج باز تا زمان ثبت · '+nameList(t.open);
    if(/گزارش|پرسنل|حضور/.test(q))return `${num(t.present.length)} ورود و ${num(t.reports.length)} گزارش‌دهنده. ورود بدون گزارش · ${nameList(t.present.filter(p=>!p.reports))}. الزام ارسال را جداگانه بررسی کنید.`;
    if(/فردا/.test(q))return 'نوبت‌های روز بعد بدون لغو · '+num(add('tomorrow'))+' مورد. '+d.branches.filter(b=>b.tomorrow).map(b=>b.name+' '+num(b.tomorrow)).join('، ');
    if(/معلق|تاییدنشده|تأییدنشده|اصلاح/.test(q))return 'اسناد در انتظار بررسی یا اصلاح · '+num(t.pending)+' مورد. این ارقام در دریافتی تأییدشده نیستند.';
    if(/هزینه/.test(q))return 'هزینهٔ ثبت‌شده و تأییدشده در روز گزارش · '+num(sum((matches.length?matches:d.branches).map(b=>b.expense)))+' میلیون تومان.';
    if(/اولویت|مغایرت|مشکل|چهکار|چی.?کار|پیگیریکن|هشدار/.test(q))return issues.slice(0,3).map(x=>num(x.count)+' '+x.title+' · '+x.who).join('\n')||'مورد باز مشخصی پیدا نشد.';
    if(!who && /گلبرتر|بهترینگل|بیشترینرزرو|بیشتریننوبت/.test(q)){
      const best=d.flowers[0]?.bookings||0;
      return best?nameList(d.flowers.filter(f=>f.bookings===best))+' با '+num(best)+' رزرو در روز گزارش. مبنا، نوبت‌های ایجادشده توسط کال‌سنتر است.':'هنوز رزروی از کال‌سنتر ثبت نشده است.';
    }
    if(who||(!/لید|سرنخ/.test(q) && /گل|کالسنتر|تماس|پیگیری/.test(q))){
      const team=who?[who]:[...d.flowers].sort((a,b)=>/پیگیری/.test(q)?b.attempts-a.attempts:b.bookings-a.bookings);
      return 'روز گزارش، به ترتیب رزرو، تلاش پیگیری و تماس اعلامی\n'+team.map(f=>f.name+' · '+[f.bookings,f.attempts,f.calls].map(num).join(' / ')).join('\n');
    }
    if(/لید|سرنخ/.test(q)){
      if(matches.length)return 'در این گزارش لیدها شعبهٔ قطعی ندارند. آمار نوبت‌های هر شعبه در دسترس است.';
      return `${num(sum(d.leadTrend.slice(-count)))} ورودی طی ${num(count)} روز. روز گزارش · ${num(d.unassigned)} بدون مسئول، ${num(t.new)} جدید، ${num(d.leads.contacted||0)} در وضعیت «تماس گرفته شده».`;
    }
    if(/نوبت|مراجع|رزرو/.test(q)){
      const bs=matches.length?matches:d.branches;
      return `طی ${num(count)} روز، ${num(sum(bs.map(b=>sum(b.due.slice(-count)))))} نوبت با تاریخ مراجعه در این بازه و ${num(sum(bs.map(b=>sum(b.arrived.slice(-count)))))} مراجعه ثبت شده. روز گزارش ${num(sum(bs.map(b=>b.created)))} نوبت ایجاد شده است. برای همان روز ${num(sum(bs.map(b=>b.visits.no_show||0)))} عدم مراجعه، ${num(sum(bs.map(b=>b.visits.cancelled||0)))} لغو و ${num(sum(bs.map(b=>b.visits.booked||0)))} نوبت باز داریم.`;
    }
    if(matches.length || /فروش|درآمد|درامد|دریافت|شعب|مالی|تراکنش/.test(q)){
      if(/دیروز/.test(q) && !/مقایسه|تغییر|نسبت|فرق|افت|چرا/.test(q)){
        const bs=matches.length?matches:d.branches;
        return d.dates.at(-2)+' · '+num(sum(bs.map(b=>b.income.at(-2))))+' میلیون تومان دریافتی تأییدشده در '+num(sum(bs.map(b=>b.counts.at(-2))))+' تراکنش.';
      }
      if(!matches.length && /مقایسه.*شعب|کدامشعب|کدومشعب/.test(q))
        return 'دریافتی '+num(count)+' روزه به میلیون تومان · '+rank.filter(active).map(b=>b.name+' '+num(sum(b.income.slice(-count)))).join('، ');
      return (matches.length?matches:[t]).map(b=>{
        const values=key=>[sum(b[key].slice(-count)),sum(b[key].slice(-2*count,-count))];
        const [cur,prev]=values('income'), [n,m]=values('counts'), [a,z]=values('arrived');
        return `${b.name||'کل مجموعه'}، ${num(count)} روز اخیر در برابر بازهٔ قبل · ${num(cur)} در برابر ${num(prev)} میلیون تومان (${signed(diff(cur,prev))}). تعداد تراکنش ${num(n)} در برابر ${num(m)} و مراجعه ${num(a)} در برابر ${num(z)}.`+
          (n&&m?` میانگین تراکنش ${num(Math.round(cur/n*100)/100)} در برابر ${num(Math.round(prev/m*100)/100)} میلیون است.`:'');
      }).join('\n')+' این اعداد علت قطعی را مشخص نمی‌کنند.';
    }
    return 'از داده‌های این صفحه می‌توانم دربارهٔ دریافتی شعب، نوبت، گل‌ها، لیدها، تردد، پزشکان و اولویت‌های پیگیری پاسخ بدهم. مثلاً «فروش این هفته چقدر تغییر کرد؟»';
  }


  const today=host.dataset.today;
  let archive=JSON.parse(document.getElementById('daybook-nights').textContent);
  function reply(text,kind){
    answering=!!kind;
    const body=document.createElement('span');
    body.textContent=text;
    $('answer').replaceChildren(body);
    $('answer').scrollTop=0;
    $('engine').textContent=kind||'بر پایهٔ آمار ثبت‌شده در استاف';
    $('reset').hidden=!kind;
  }
  function paint(){
    compute();
    $('status').textContent={live:'زنده',night:'نسخهٔ شبانه',past:'بازخوانی'}[mode];
    $('status').classList.toggle('live',mode==='live');
    $('stamp').textContent=mode==='past'?d.date:d.captured;
    cards(); graph(); makeCities(); shares(); panels();
    if(!answering)reply(summary());
  }
  function navigate(url){location.assign(url);}
  root.addEventListener('click',e=>{
    const button=e.target.closest('button');
    if(!button)return;
    const a=button.dataset;
    if(a.open)openPanel(a.open);
    if(a.layer){stopDay();layer=a.layer;hour=d.lastHour;showCities();}
    if(a.city)pickCity(a.city);
    if(a.mix){mix=a.mix;shares();}
    if(a.card){
      if(a.card===metric || a.card==='team')openPanel(a.card);
      else {
        metric=chartKey=a.card;
        cards(); graph();
        if(host.clientWidth<771)root.querySelector('.graph').scrollIntoView({block:'nearest'});
      }
    }
    if(a.days){days=Number(a.days);graph();}
    if(a.query)reply(answer(a.query),'پاسخ محلی · '+d.date);
    if(a.focus){
      focused=a.focus;metric=chartKey='money';cards();graph();showCities();
      root.querySelector('.graph').scrollIntoView({block:'nearest'});
      reply(answer('فروش '+branch.name),'تحلیل شعبه · '+d.date);
    }
  });
  $('branch').onchange=()=>{focused=$('branch').value;graph();showCities();};
  $('close').onclick=()=>$('panel').close();
  $('archive').onclick=()=>openPanel('archive');
  $('reset').onclick=()=>reply(summary());
  $('question').onsubmit=e=>{
    e.preventDefault();
    const question=$('ask').value.trim();
    if(question){
      reply(answer(question),'پاسخ محلی · '+d.date);
      $('ask').value='';
    }
  };
  if($('deep'))$('deep').onclick=async()=>{
    if(busy||!confirm('فقط اعداد تجمیعی هفت روز برای تحلیل به OpenAI ارسال شوند؟ نام، متن گزارش، پرسش و مشخصات بیماران ارسال نمی‌شود.'))return;
    busy=true;
    $('deep').disabled=true;
    reply('در حال بررسی روند هفت روزه…','تحلیل تکمیلی');
    try{
      const data=new FormData($('question'));
      data.set('consent','aggregate');
      const response=await fetch(location.href,{method:'POST',body:data,redirect:'error'});
      const body=await response.json();
      if(body.busy) reply('چند ثانیه بعد دوباره امتحان کنید.','تحلیل تکمیلی');
      else if(body.text)reply(body.text,'پیشنهاد مدل · نیازمند بررسی');
      else throw Error();
    }catch{reply(summary(),'مدل در دسترس نیست · تحلیل محلی');}
    finally{busy=false;$('deep').disabled=false;}
  };
  async function refresh(manual=false){
    if(busy||(!manual&&(mode!=='live'||timer!==null||document.hidden||$('panel').open)))return;
    if(manual && mode!=='live'){navigate(host.dataset.home);return;}
    const url=new URL(location.href);
    url.searchParams.set('format','json');
    busy=true;
    $('reload').disabled=true;
    try{
      const response=await fetch(url,{cache:'no-store',redirect:'follow',signal:AbortSignal.timeout(20000)});
      if(response.status===403 || response.redirected){location.reload();return;}
      if(!response.ok)throw Error();
      const next=await response.json();
      if(next.digest.day!==d.day){location.reload();return;}
      d=next.digest;
      archive=next.archive;
      $('banner').hidden=true;
      if(manual)answering=false;
      else if(answering)$('engine').textContent='پاسخ پیش از تازه‌سازی · برای محاسبه دوباره بپرسید';
      paint();
    }catch{
      $('status').textContent='به‌روز نشد';
      $('status').classList.remove('live');
      $('banner').textContent='اتصال برقرار نشد. آخرین ثبت موفق نمایش داده می‌شود. برای بررسی نشست، صفحه را دوباره باز کنید.';
      $('banner').hidden=false;
    }finally{busy=false;$('reload').disabled=false;}
  }
  $('reload').onclick=()=>refresh(true);
  if(mode==='live')setInterval(()=>refresh(),120000);
  else{
    $('reload').title='بازگشت به امروز';
    $('reload').setAttribute('aria-label','بازگشت به امروز');
    $('banner').textContent=(mode==='night'?'نسخهٔ ثابت شبانه':'بازخوانی با وضعیت فعلی رکوردها و حساب‌ها')+' · '+d.date+' — ';
    const back=document.createElement('a');
    back.href=host.dataset.home;back.textContent='بازگشت به امروز ←';
    $('banner').append(back);$('banner').hidden=false;
  }
  // Procedural translucent meridians. One low-frequency canvas, suspended off screen.
  const canvas=$('orb'),ctx=canvas.getContext('2d');
  const media=matchMedia('(prefers-reduced-motion: reduce)');
  let stopped=media.matches, visible=true, frame=0, last=0;
  try{stopped ||= localStorage.getItem('gl:daybook:motion')==='off';}catch{}
  function draw(ms){
    if(!ctx)return;
    const phase=ms/2000;
    ctx.clearRect(0,0,200,200);
    ctx.save();ctx.translate(100,100);
    const glow=ctx.createRadialGradient(-12,-25,3,0,0,88);
    glow.addColorStop(0,'#87dfff66');glow.addColorStop(.58,'#8653fc55');glow.addColorStop(1,'#3717c000');
    ctx.fillStyle=glow;ctx.fillRect(-100,-100,200,200);
    ctx.globalCompositeOperation='lighter';
    for(let i=0;i<34;i++){
      const tilt=i*Math.PI/34+phase*.47, hue=185+86*(.5+.5*Math.cos(tilt*2+phase));
      ctx.beginPath();
      for(let j=0;j<=96;j++){
        const a=j*Math.PI/48, wave=1+.088*Math.cos(3*a+phase*1.6+i*.16);
        const x=74*wave*Math.cos(a),y=(48+22*Math.sin(tilt*3-phase))*Math.sin(a)*wave;
        ctx.lineTo(x*Math.cos(tilt)-y*Math.sin(tilt),x*Math.sin(tilt)+y*Math.cos(tilt));
      }
      ctx.strokeStyle=`hsla(${hue},94%,68%,.31)`;
      ctx.lineWidth=1.35;ctx.stroke();
    }
    for(let i=0;i<3;i++){
      ctx.rotate(2.094);const a=phase*(i+1)*.86;
      ctx.fillStyle='#befff8';ctx.beginPath();ctx.arc(81*Math.cos(a),58*Math.sin(a),3,0,Math.PI*2);ctx.fill();
    }
    ctx.restore();
  }
  function loop(ms){
    if(stopped||!visible||document.hidden)return;
    if(ms-last>48){draw(ms);last=ms;}
    frame=requestAnimationFrame(loop);
  }
  function motion(){
    cancelAnimationFrame(frame);
    page.classList.toggle('still',stopped);
    $('motion').innerHTML=`<i data-icon>${icon(stopped?'play':'pause')}</i>`;
    $('motion').title=stopped?'پخش حرکت':'توقف حرکت';
    $('motion').setAttribute('aria-label',$('motion').title);
    if(stopped)draw(0);else loop(performance.now());
  }
  $('motion').onclick=()=>{
    pauseDay();stopped=!stopped;motion();
    try{localStorage.setItem('gl:daybook:motion',stopped?'off':'on');}catch{}
  };
  media.addEventListener('change',e=>{if(e.matches){pauseDay();stopped=true;motion();}});
  document.addEventListener('visibilitychange',motion);
  new IntersectionObserver(([entry])=>{visible=entry.isIntersecting;motion();}).observe(canvas);
  window.addEventListener('pageshow',e=>{if(e.persisted)location.reload();});
  paint();motion();
})();
