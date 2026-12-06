/* One member-owned entry; only server-confirmed first saves trigger the award animation. */
(() => {
  'use strict';
  const box = document.querySelector('[data-diet-day]');
  if (!box) return;
  const form = box.querySelector('form'), range = form.elements.namedItem('percent');
  const value = box.querySelector('output'), status = box.querySelector('[role=status]');
  const weeks = box.querySelectorAll('[data-week-slot]'), count = box.querySelector('[data-week-count]');
  const button = form.querySelector('button'), fmt = new Intl.DateTimeFormat('fa-IR', {weekday:'long',timeZone:'Asia/Tehran'});
  const route = box.dataset.endpoint, image = box.dataset.heart;
  let state, dirty = false, saving = false;
  async function call(body) {
    const r = await fetch(route, {cache:'no-store',credentials:'same-origin',method:body?'POST':'GET',
      ...(body?{headers:{'Content-Type':'application/json','X-CSRFToken':state.csrf},body:JSON.stringify(body)}:{})});
    const data = await r.json().catch(() => ({}));
    if (!r.ok || data.authenticated!==true || !data.daily_adherence) throw new Error(data.error || 'گزارش دریافت یا ذخیره نشد.');
    return data;
  }
  function show(data, deferHeart) {
    state=data;
    const a=data.daily_adherence, record=a.record;
    box.hidden=a.program!==Number(box.dataset.program) || !a.can_record;
    if (box.hidden) return;
    dirty=false; range.value=String(record?.percent ?? 0);
    value.textContent=record ? record.percent+'%' : 'هنوز ثبت نشده';
    range.setAttribute('aria-valuetext',record ? record.percent+' درصد' : 'هنوز ثبت نشده');
    range.style.setProperty('--rate',(record?.percent ?? 0)+'%');
    button.disabled=true;
    button.textContent=record ? 'ثبت تغییر' : 'ثبت امروز';
    let earned=0;
    const today = a.week.findIndex(d => d.day===data.today);
    a.week.forEach((d,i)=>{
      const claimed=d.recorded && !(deferHeart && i===today);
      earned+=Number(claimed);
      weeks[i].classList.toggle('is-earned',claimed);
      weeks[i].classList.toggle('is-today',i===today);
      weeks[i].setAttribute('aria-label',fmt.format(new Date(d.day+'T12:00:00Z'))+'، '+(claimed?'ثبت شده':'ثبت نشده'));
    });
    count.textContent=earned+' / 7';
  }
  function choose(){
    if(!state || saving)return;
    dirty=true;const pct=Number(range.value), previous=state.daily_adherence.record?.percent;
    value.textContent=pct+'%';range.setAttribute('aria-valuetext',pct+' درصد');
    range.style.setProperty('--rate',pct+'%');button.disabled=previous===pct;
    status.textContent='';
  }
  range.addEventListener('input',choose);
  range.addEventListener('change',choose);
  range.addEventListener('pointerup',()=>{if(!dirty && !state?.daily_adherence.record)choose();});
  range.addEventListener('keydown',e=>{if(e.key==='Home' && !dirty && !state?.daily_adherence.record)requestAnimationFrame(choose);});
  async function animate(target){
    if(!target || !Element.prototype.animate || matchMedia('(prefers-reduced-motion: reduce)').matches)return;
    const src=button.getBoundingClientRect(), dst=target.querySelector('img').getBoundingClientRect();
    if (dst.bottom<=0 || dst.top>=innerHeight || src.bottom<=0 || src.top>=innerHeight)return;
    const x=(src.left+src.right)/2,y=src.top-14, dx=(dst.left+dst.right)/2-x, dy=(dst.top+dst.bottom)/2-y;
    const ghost=document.createElement('div');ghost.className='me-daily-flying';ghost.style.left=x+'px';ghost.style.top=y+'px';
    ghost.setAttribute('aria-hidden','true');const img=document.createElement('img');img.src=image;img.alt='';ghost.append(img);document.body.append(ghost);
    const anim=img.animate([
      {transform:'scale(.75)',filter:'grayscale(1)',opacity:.5},
      {transform:'scale(1.12)',filter:'grayscale(0)',opacity:1,offset:.28},
      {transform:'scale(.98)',offset:.48},{transform:'scale(1.08)',offset:.72},{transform:'scale(1)'}
    ],{duration:470,easing:'ease-out',fill:'forwards'});
    try {
      await anim.finished;
      for(let i=0;i<7;i++){
        const star=document.createElement('i');star.className='me-daily-spark';star.style.left=x+'px';star.style.top=y+'px';
        document.body.append(star);const angle=i*Math.PI*2/7;
        const a=star.animate([{opacity:0,transform:'translate(-50%,-50%) scale(.2)'},{opacity:1,transform:'translate('+Math.cos(angle)*34+'px,'+Math.sin(angle)*34+'px) scale(1.05)',offset:.32},{opacity:0,transform:'translate('+Math.cos(angle)*58+'px,'+Math.sin(angle)*58+'px) scale(.25)'}],
          {delay:i*15,duration:760,easing:'ease-out',fill:'both'});
        a.finished.then(()=>star.remove(),()=>star.remove());
      }
      await ghost.animate([
        {transform:'translate(-50%,-50%) scale(1)'},
        {transform:'translate(-50%,-50%) translate('+dx*.18+'px,'+dy*.33+'px) scale(.78)',offset:.35},
        {transform:'translate(-50%,-50%) translate('+dx+'px,'+dy+'px) scale('+(dst.width/62)+')'}
      ],{duration:670,easing:'cubic-bezier(.25,.53,.35,1)',fill:'forwards'}).finished;
    } finally { ghost.remove(); }
  }
  form.addEventListener('submit',async e=>{
    e.preventDefault();if(saving||!dirty||!state?.daily_adherence.can_record)return;
    saving=true;button.disabled=true;range.disabled=true;status.textContent='در حال ذخیره…';
    try {
      const s=state.daily_adherence, next=await call({action:'daily_adherence',program:s.program,day:state.today,revision:s.record?.revision??0,adherence_percent:Number(range.value)});
      if(!next.daily_adherence.record)throw new Error('ثبت موفق تأیید نشد.');
      if(next.daily_just_recorded){
        const target=weeks[next.daily_adherence.week.findIndex(d=>d.day===next.today)];
        try{await animate(target);}catch{/* Motion never determines save success. */}
      }
      show(next,false);
      status.textContent=next.daily_just_recorded?'آفرین! قلب امروز ثبت شد.':'درصد امروز به‌روز شد.';
    } catch(e) { status.textContent=e.message;button.disabled=false; }
    finally { range.disabled=false;saving=false; }
  });
  call().then(data=>show(data,false)).catch(()=>{box.hidden=false;form.hidden=true;status.textContent='پیگیری امروز دریافت نشد. صفحه را تازه‌سازی کن.';});
})();
