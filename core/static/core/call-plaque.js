(function(){
  'use strict';
  const dialog=document.getElementById('glCallPlaque');
  if(!dialog||dialog.dataset.ready)return;
  dialog.dataset.ready='true';
  const $=s=>dialog.querySelector(s), $$=s=>Array.from(dialog.querySelectorAll(s));
  const guide=window.GreenLifeCallPlaqueGuide||{profiles:{},defaults:{before:[],opening:'سلام، وقت‌تون بخیر. من از گرین‌لایف تماس می‌گیرم. الان فرصت معرفی کوتاه خدمات رو دارین؟',intro:'چه اطلاعاتی برای شما مفیدتر است؟'},nodes:{}};
  const STATES={unasked:'پرسیده نشد',answered:'پاسخ داد',declined:'نخواست پاسخ بدهد',not_applicable:'مرتبط نیست'};
  const STYLES={unknown:'هنوز مشخص نیست',direct:'مستقیم و نتیجه‌محور (D)',details:'جزئیات‌محور (C)',social:'گفت‌وگومحور (I)',support:'آرام و مرحله‌ای (S)',mixed:'ترکیبی'};
  const STYLE_ADVICE={unknown:'با سؤال کوتاه شروع کن و اجازه بده مخاطب شیوه توضیح را انتخاب کند.',direct:'اصل موضوع و قدم بعدی را کوتاه بگو. از توضیح طولانی بدون درخواست او پرهیز کن.',details:'روش کار، حدود نتیجه، هزینه و شواهد تأییدشده را روشن و مرحله‌به‌مرحله توضیح بده؛ پاسخ نامعلوم را حدس نزن.',social:'گفت‌وگوی گرم داشته باش و با مثال واقعیِ تأییدشده، روند مراجعه را توضیح بده. تجربه فرد دیگری تضمین نتیجه نیست.',support:'آرام و قدم‌به‌قدم صحبت کن؛ فرصت سؤال و تصمیم بده. فوریت ساختگی یا فشار ایجاد نکن.',mixed:'ترکیبی از توضیح کوتاه و جزئیات درخواستی بده؛ ترجیح مخاطب را دوباره بررسی کن.'};
  const CONSENTS={unknown:'مطرح نشد / مشخص نیست',yes:'صریحاً اجازه داد',no:'اجازه نداد'};
  const OUTCOMES={answered:'گفت‌وگو انجام شد',no_answer:'پاسخ نداد',follow_up:'پیگیری با اجازه',not_interested:'تمایل ندارد',wrong_number:'شماره اشتباه',do_not_contact:'درخواست عدم تماس'};
  const QUESTIONS=[
    {key:'priority',title:'چه چیزی براتون از همه چیز مهم‌تره؟',kind:'text',presets:['نتیجه مورد انتظار','روش کار و جزئیات','زمان مراجعه','هزینه','اطمینان و پاسخ به نگرانی‌ها'],hint:'عبارت واقعی مخاطب را بنویس؛ برداشت خودت را جای جواب او نگذار.'},
    {key:'goal',title:'هدف یا موضوع مورد علاقه',kind:'text',hint:'مخاطب دوست دارد درباره چه موضوع یا خدمتی بداند؟ نیاز درمانی را فرض نکن.'},
    {key:'timing',title:'زمان احتمالی تصمیم',kind:'select',options:{exploring:'فعلاً فقط آشنایی',later:'بعدتر',soon:'در آینده نزدیک',now:'آماده بررسی قدم بعدی'}},
    {key:'barrier',title:'موضوعی که مانع ادامه است',kind:'select',options:{none:'مانع مشخصی بیان نکرد',cost:'هزینه',time:'زمان',distance:'فاصله و رفت‌وآمد',uncertainty:'ابهام درباره خدمات یا نتیجه',consult:'نیاز به مشورت',other:'موضوع دیگر'}},
    {key:'interest',title:'اشتیاق و علاقه',kind:'stars',hint:'چقدر دوست دارید وزن کم کنید؟ تصمیمتان برای شروع چقدر جدی است؟'},
    {key:'budget_fit',title:'توان پرداخت',kind:'stars',hint:'چه بازهٔ هزینه‌ای برایتان مناسب است؟'},
    {key:'height_cm',title:'قد · سانتی‌متر',kind:'number',hint:'اختیاری و فقط با اجازه و در صورت ارتباط با خدمت؛ اظهار خود مخاطب، بدون اثر بر امتیاز فروش.'},
    {key:'weight_kg',title:'وزن · کیلوگرم',kind:'number',hint:'اختیاری و فقط با اجازه و در صورت ارتباط با خدمت؛ اظهار خود مخاطب، بدون اثر بر امتیاز فروش.'}
  ];
  let payload=null,data=null,baseline='',endpoint='',opener=null,phone='',callStartURL='',busy=false,loaded=false,completed=false,current='opening',trail=[],openTicket=0,pendingRequest=null,confirmMode='close',draftExists=false;
  const tabs=$$('[data-cp-tab]');
  const clone=value=>JSON.parse(JSON.stringify(value));
  const normalize=s=>String(s||'').replace(/ي/g,'ی').replace(/ك/g,'ک').trim();
  const latin=s=>String(s||'').replace(/[۰-۹٠-٩]/g,c=>String(c.charCodeAt(0)>=1776?c.charCodeAt(0)-1776:c.charCodeAt(0)-1632));
  function dialable(value){
    const number=latin(value).replace(/[\s()-]/g,'');
    return /^\+?\d{7,15}$/.test(number)?number:'';
  }
  function element(tag,text,attrs){const el=document.createElement(tag);if(text!==null&&text!==undefined)el.textContent=text;Object.entries(attrs||{}).forEach(([k,v])=>el.setAttribute(k,String(v)));return el;}
  function emptyData(){return {answers:Object.fromEntries(QUESTIONS.map(q=>[q.key,{state:'unasked',value:''}])),outcome:'',whatsapp_consent:'unknown',followup_consent:'unknown',followup_at:null,operator_rating:null,operator_reason:'',communication_style:'unknown',communication_evidence:'',notes:'',do_not_contact:!!payload?.profile?.do_not_contact};}
  function dirty(){return loaded&&payload?.editable&&!completed&&JSON.stringify(data)!==baseline;}
  function dateLabel(value){if(!value)return '—';try{return new Intl.DateTimeFormat('fa-IR',{timeZone:'Asia/Tehran',dateStyle:'medium',timeStyle:'short'}).format(new Date(value));}catch(e){return String(value);}}
  function localTehran(value){if(!value)return '';try{const p=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Tehran',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(new Date(value));const get=t=>p.find(x=>x.type===t).value;return get('year')+'-'+get('month')+'-'+get('day')+'T'+get('hour')+':'+get('minute');}catch(e){return '';}}
  function alertText(text,error){const box=$('[data-cp-alert]');box.textContent=text||'';box.hidden=!text;box.classList.toggle('cp-error',!!error);}
  function setBusy(value){busy=value;dialog.setAttribute('aria-busy',String(value));$$('[data-cp-draft],[data-cp-finalize],[data-cp-discard],[data-cp-new],[data-cp-save-close],[data-cp-reload]').forEach(b=>b.disabled=value||!loaded);$$('input:not([name=csrfmiddlewaretoken]),select,textarea,[data-cp-questions] button,[data-cp-rating-action],[data-disc-letter]').forEach(el=>{el.disabled=value||!payload?.editable||completed||el.dataset.cpField==='do_not_contact'&&!!payload?.profile?.do_not_contact;});}
  function profileGuide(){return guide.profiles[normalize(payload?.lead?.group)]||guide.defaults;}
  function consentBlocked(){return !!payload?.profile?.do_not_contact||!!data?.do_not_contact||data?.outcome==='do_not_contact';}
  function pilotPhone(value){let n=dialable(value);if(n.startsWith('+98'))n='0'+n.slice(3);else if(n.startsWith('0098'))n='0'+n.slice(4);else if(/^989\d{9}$/.test(n))n='0'+n.slice(2);else if(/^9\d{9}$/.test(n))n='0'+n;return n;}
  function eligiblePilot(){return !!payload?.oneclick?.url&&pilotPhone(phone)===payload.oneclick.phone;}
  function syncDial(){const a=$('[data-cp-dial]');a.hidden=!payload?.editable||completed||!phone||consentBlocked();const pilot=eligiblePilot();a.textContent=pilot?'تماس با ویپ':'شماره‌گیری';if(!a.hidden){if(pilot)a.href='#';else a.href='tel:'+phone;}else a.removeAttribute('href');$('[data-cp-dnc]').hidden=!payload?.profile?.do_not_contact;}
  function showContact(){
    const op=payload.operational||{};
    const contact=$('[data-cp-contact]');
    const leadLink=$('[data-cp-lead-link]');
    contact.hidden=!payload.editable||!(phone||op.lead_url);
    $('[data-cp-contact-number]').hidden=contact.hidden||!phone;
    $('[data-cp-phone]').textContent=contact.hidden?'':phone;
    $('[data-cp-contact-feedback]').textContent='';
    if(payload.editable&&op.lead_url) leadLink.href=op.lead_url;
    else leadLink.removeAttribute('href');
    leadLink.hidden=!leadLink.hasAttribute('href');
  }
  function markDirty(){if(!loaded||!payload?.editable||completed)return;pendingRequest=null;$('[data-cp-save-state]').textContent=dirty()?'تغییرات این تماس هنوز ذخیره نشده‌اند':draftExists?'پیش‌نویس ذخیره‌شده':'آماده ثبت تماس تازه';$('[data-cp-footer-status]').textContent=dirty()?'تغییرات ذخیره نشده · برای ادامه بعدی پیش‌نویس را ذخیره کنید':'پلاک متصل به پرونده';renderReview();syncDial();}
  function showTab(name,focus){
    if(name==='after'||name==='during'){
      const slot = name==='after' ? '[data-cp-assessment-after]' : '[data-cp-assessment-during]';
      $(slot).append($('[data-cp-assessment]'));
    }
    tabs.forEach(t=>{const yes=t.dataset.cpTab===name;t.setAttribute('aria-selected',String(yes));t.tabIndex=yes?0:-1;document.getElementById(t.getAttribute('aria-controls')).hidden=!yes;});$('.cp-scroll').scrollTop=0;if(name==='after')renderReview();if(focus)tabs.find(t=>t.dataset.cpTab===name)?.focus();}
  function valueLabel(key,answer){if(!answer)return 'هنوز ثبت نشده';if(answer.state!=='answered')return STATES[answer.state]||'هنوز ثبت نشده';const q=QUESTIONS.find(x=>x.key===key);if(q?.kind==='stars'){
      const value=answer.value, label=payload?.labels?.answers?.[key]?.[value]||value;
      return /^[1-5]$/.test(value) ? '★'.repeat(Number(value))+' · '+Number(value).toLocaleString('fa-IR')+' از ۵ · '+label : label;
    }
    return q?.options?.[answer.value]||String(answer.value??'');}
  function addFact(list,title,value,meta){const row=element('div',null,{class:'cp-fact'});row.append(element('dt',title),element('dd',value||'—'));if(meta)row.append(element('small',meta));list.append(row);}
  function factsFromData(source,opts){const list=element('dl',null,{class:'cp-facts'}),answers=source?.answers||{};QUESTIONS.forEach(q=>{const a=answers[q.key];if(!a||(opts?.onlyKnown&&a.state==='unasked'))return;if(opts?.excludeStars&&q.kind==='stars')return;const evidence=opts?.evidence?.[q.key];addFact(list,q.title,valueLabel(q.key,a),evidence?[dateLabel(evidence.at),evidence.actor].filter(Boolean).join(' · '):'');});return list;}
  function renderReadiness(){const p=payload?.profile||{},r=p.readiness||{};const score=Number.isFinite(r.score)?r.score:null;const colors={unknown:'#81939f',red:'#c45c70',low:'#c45c70',yellow:'#c39a31',exploring:'#c39a31',green:'#2c9973',engaged:'#2c9973',blue:'#3b82bb',planned:'#3b82bb',stop:'#9b344e',purple:'#8863b4',ready:'#8863b4',blocked:'#9b344e'};const color=colors[r.band]||'#81939f';$('[data-cp-score]').textContent=score===null?'—':score+' / 100';$('[data-cp-score-label]').textContent=r.label||'اطلاعات ناکافی';$('[data-cp-meter]').style.width=score===null?'0%':Math.max(0,Math.min(100,score))+'%';$('[data-cp-meter]').style.background=color;const meter=$('.cp-meter');if(score===null)meter.removeAttribute('aria-valuenow');else meter.setAttribute('aria-valuenow',String(score));meter.setAttribute('aria-valuetext',r.label||'اطلاعات ناکافی');$('[data-cp-confidence]').textContent='آخرین امتیاز ثبت‌شده · '+(r.confidence||'اطلاعات ناکافی')+' · درصد خرید نیست';const interest=p.answers?.interest;
    const summary=$('[data-cp-rating]');
    summary.hidden=!p.operator_rating&&interest?.state!=='answered';
    summary.textContent=interest?.state==='answered'?'اشتیاق: '+Number(interest.value).toLocaleString('fa-IR')+' از ۵':'برداشت کلی: '+p.operator_rating+' از ۵';$('[data-cp-style]').textContent='سبک توضیح: '+(styleLabel(p.communication_style)||STYLES.unknown);}
  function managerAnswer(source,key){const answer=source?.answers?.[key];return answer?.state==='answered'?valueLabel(key,answer):'';}
  function managerCard(title,wide){const card=element('section',null,{class:'cp-manager-card'+(wide?' cp-manager-wide':'')});card.append(element('h4',title));return card;}
  function nextAction(profile){
    const op = payload.operational;
    if (!profile.do_not_contact && op?.due) return 'پیگیری در '+[op.due,op.time].filter(Boolean).join(' · ');
    if(profile.do_not_contact||profile.outcome==='do_not_contact')return 'عدم تماس؛ درخواست مخاطب ثبت شده است.';
    if(profile.outcome==='wrong_number')return 'بررسی و اصلاح شماره تماس.';
    if(!op && profile.followup_consent==='yes'&&profile.followup_at)return 'پیگیری توافق‌شده در '+dateLabel(profile.followup_at)+'.';
    if(profile.whatsapp_consent==='yes')return 'ارسال معرفی در واتساپ مجاز است؛ تماس بعدی اجازه جداگانه می‌خواهد.';
    if(profile.followup_consent==='no')return 'برای تماس بعدی اجازه نداده است.';
    return 'اقدام بعدی مشخصی ثبت نشده است.';
  }
  function renderManagerSummary(){
    const p=payload?.profile||{},host=$('[data-cp-prior]'),answers=p.answers||{},latest=payload?.history?.[0]||{};
    host.replaceChildren();
    if(!p.outcome&&!payload?.history_total){host.append(element('div','هنوز گزارشی از طریق پلاک تماس ثبت نشده است.',{class:'cp-empty'}));return;}

    const lead=[];
    if(p.outcome)lead.push('آخرین نتیجه: '+(OUTCOMES[p.outcome]||p.outcome)+'.');
    const goal=managerAnswer(p,'goal'),priority=managerAnswer(p,'priority'),barrier=managerAnswer(p,'barrier');
    if(goal)lead.push('موضوع مورد علاقه: '+goal+'.');
    if(priority)lead.push('اولویت مخاطب: '+priority+'.');
    if(barrier)lead.push('مانع اصلی: '+barrier+'.');
    lead.push('قدم بعدی: '+nextAction(p));
    host.append(element('p',lead.join(' '),{class:'cp-manager-lead'}));

    const grid=element('div',null,{class:'cp-manager-grid'});
    const contact=managerCard('وضعیت تماس و اقدام بعدی');
    const contactFacts=element('dl',null,{class:'cp-facts'});
    addFact(contactFacts,'نتیجه آخرین تماس',OUTCOMES[p.outcome]||'هنوز ثبت نشده',p.updated_at?dateLabel(p.updated_at):'');
    addFact(contactFacts,'تعداد تماس‌های ثبت‌شده',String(payload?.history_total??payload?.history?.length??0),latest.actor?'آخرین ثبت‌کننده: '+latest.actor:'');
    addFact(contactFacts,'اقدام بعدی',nextAction(p));
    contact.append(contactFacts);grid.append(contact);

    const known=managerCard('اطلاعات ثبت‌شده از گفت‌وگو');
    const knownFacts=factsFromData(p,{onlyKnown:true,evidence:p.evidence,excludeStars:true});
    if(knownFacts.children.length)known.append(knownFacts);else known.append(element('div','هنوز نیاز، اولویت یا مانع مشخصی ثبت نشده است.',{class:'cp-empty'}));
    grid.append(known);

    const communication=managerCard('سبک ارتباط و اجازه‌ها');
    const communicationFacts=element('dl',null,{class:'cp-facts'});
    if(p.communication_style&&p.communication_style!=='unknown')addFact(communicationFacts,'سبک ارتباط',styleLabel(p.communication_style),p.communication_evidence);
    addFact(communicationFacts,'اجازه واتساپ',CONSENTS[p.whatsapp_consent]||CONSENTS.unknown);
    addFact(communicationFacts,'اجازه تماس بعدی',CONSENTS[p.followup_consent]||CONSENTS.unknown);
    if(p.followup_at)addFact(communicationFacts,'زمان پیگیری',dateLabel(p.followup_at));
    communication.append(communicationFacts);grid.append(communication);

    const assessment=managerCard('برداشت و امتیاز کارشناس');
    const assessmentFacts=element('dl',null,{class:'cp-facts'});
    if(!payload.restricted){
      for(const q of QUESTIONS.filter(q=>q.kind==='stars')){
        const meta = p.evidence?.[q.key];
        addFact(assessmentFacts,q.title,valueLabel(q.key,answers[q.key]),meta ? dateLabel(meta.at)+' · '+meta.actor : '');
      }
    }
    if(p.operator_rating)addFact(assessmentFacts,'برداشت کلی کارشناس',p.operator_rating+' از ۵',p.operator_reason||'');
    addFact(assessmentFacts,'امتیاز آمادگی',Number.isFinite(p.readiness?.score)?p.readiness.score+' از ۱۰۰':'اطلاعات ناکافی',p.readiness?.confidence||'');
    assessment.append(assessmentFacts);grid.append(assessment);

    if(p.notes){const notes=managerCard('نکته مهم ثبت‌شده در تماس',true);notes.append(element('p',p.notes,{class:'cp-manager-note'}));grid.append(notes);}
    const reasons=p.readiness?.reasons||[];
    if(reasons.length){const reasonCard=managerCard('چرا این امتیاز ثبت شده؟',true);const ul=element('ul',null,{class:'cp-checklist'});reasons.forEach(item=>ul.append(element('li',typeof item==='string'?item:(item.label||item.reason||''))));reasonCard.append(ul);grid.append(reasonCard);}

    const coreKeys=payload.restricted?['timing','barrier']:['priority','goal','timing','barrier'];
    const missing=coreKeys.filter(key=>!answers[key]||answers[key].state==='unasked').map(key=>QUESTIONS.find(q=>q.key===key)?.title).filter(Boolean);
    if((p.whatsapp_consent||'unknown')==='unknown')missing.push('اجازه واتساپ');
    if((p.followup_consent||'unknown')==='unknown')missing.push('اجازه تماس بعدی');
    if(missing.length){const missingCard=managerCard('اطلاعات تکمیل‌نشده',true),list=element('div',null,{class:'cp-missing-list'});missing.forEach(label=>list.append(element('span',label)));missingCard.append(list);grid.append(missingCard);}
    host.append(grid);
    if(payload.restricted)host.append(element('p','این خلاصه متناسب با سطح دسترسی شما نمایش داده می‌شود.',{class:'cp-muted cp-gap'}));
  }
  function renderPrior(){if(!payload?.editable){renderManagerSummary();return;}const p=payload?.profile||{},host=$('[data-cp-prior]');host.replaceChildren();const facts=factsFromData(p,{onlyKnown:true,evidence:p.evidence});if(p.communication_style&&p.communication_style!=='unknown')addFact(facts,'سبک ارتباط در تماس قبلی',styleLabel(p.communication_style),p.communication_evidence);if(p.outcome)addFact(facts,'آخرین نتیجه',OUTCOMES[p.outcome]||p.outcome,dateLabel(p.updated_at));if(p.followup_at)addFact(facts,'زمان پیگیری توافق‌شده',dateLabel(p.followup_at));if(facts.children.length)host.append(facts);else host.append(element('div','هنوز پلاک تماس نهایی برای این مخاطب ثبت نشده است.',{class:'cp-empty'}));const reasons=p.readiness?.reasons||[];if(reasons.length){host.append(element('h4','دلیل امتیاز فعلی'));const ul=element('ul',null,{class:'cp-checklist'});reasons.forEach(x=>ul.append(element('li',typeof x==='string'?x:(x.label||x.reason||''))));host.append(ul);}if(payload.restricted)host.append(element('p','سوابق متناسب با دسترسی شما نمایش داده می‌شود.',{class:'cp-muted cp-gap'}));}
  function renderHistory(){const host=$('[data-cp-history]');host.replaceChildren();$('[data-cp-history-count]').textContent=String(payload?.history_total??payload?.history?.length??0);(payload?.history||[]).forEach(item=>{const box=element('details',null,{class:'cp-history-item'});const score=Number.isFinite(item.readiness?.score)?' · آمادگی '+item.readiness.score+'/100':'';box.append(element('summary',dateLabel(item.at)+' · '+(item.actor||'کارشناس')+' · '+(item.outcome_label||OUTCOMES[item.outcome]||'ثبت تماس')+score));const facts=factsFromData(item.data,{onlyKnown:false});const d=item.data||{};if(d.whatsapp_consent)addFact(facts,'اجازه واتساپ',CONSENTS[d.whatsapp_consent]);if(d.followup_consent)addFact(facts,'اجازه تماس بعدی',CONSENTS[d.followup_consent]);if(d.followup_at)addFact(facts,'موعد توافق‌شده',dateLabel(d.followup_at));if(d.communication_style&&d.communication_style!=='unknown')addFact(facts,'سبک ارتباط · برداشت همان تماس',styleLabel(d.communication_style),d.communication_evidence);if(d.operator_rating)addFact(facts,'برداشت کارشناس از آمادگی',d.operator_rating+' از ۵',d.operator_reason);if(d.notes)addFact(facts,'یادداشت',d.notes);if(d.do_not_contact)addFact(facts,'درخواست مخاطب','عدم تماس');box.append(facts);host.append(box);});if(!host.children.length)host.append(element('div','هنوز تماسی از این پلاک به‌صورت نهایی ثبت نشده است.',{class:'cp-empty'}));if((payload?.history_total||0)>30)host.append(element('p','۳۰ تماس اخیر در این پنجره نمایش داده می‌شود.',{class:'cp-muted'}));}
  function renderQuestions(){const host=$('[data-cp-questions]');host.replaceChildren();if(!payload?.editable)return;QUESTIONS.filter(q=>q.kind!=='stars').forEach(q=>{const box=element('details',null,{class:'cp-question','data-cp-question':q.key});if(q.key==='priority')box.open=true;box.append(element('summary',q.title));const stateLabel=element('label','وضعیت سؤال');const state=element('select',null,{'aria-label':'وضعیت سؤال '+q.title});Object.entries(STATES).forEach(([v,t])=>state.append(element('option',t,{value:v})));state.value=data.answers[q.key]?.state||'unasked';stateLabel.append(state);box.append(stateLabel);const valueWrap=element('label','پاسخ مخاطب');let input;if(q.kind==='select'){input=element('select',null,{'aria-label':q.title});input.append(element('option','انتخاب پاسخ',{value:''}));Object.entries(q.options).forEach(([v,t])=>input.append(element('option',t,{value:v})));}else{input=element(q.kind==='text'?'textarea':'input',null,{'aria-label':q.title});if(q.kind==='text'){input.rows=2;input.maxLength=400;}else{input.type='number';input.step='0.1';input.min='0';input.inputMode='decimal';}}input.value=data.answers[q.key]?.value??'';valueWrap.append(input);valueWrap.hidden=state.value!=='answered';box.append(valueWrap);const onChange=()=>{if(busy||completed||!payload?.editable)return;data.answers[q.key]={state:state.value,value:state.value==='answered'?input.value:''};valueWrap.hidden=state.value!=='answered';markDirty();};state.addEventListener('change',onChange);input.addEventListener('input',onChange);if(q.presets){const presets=element('div',null,{class:'cp-presets'});q.presets.forEach(t=>{const b=element('button',t,{type:'button'});b.addEventListener('click',()=>{state.value='answered';input.value=t;onChange();});presets.append(b);});box.append(presets);}if(q.hint)box.append(element('p',q.hint,{class:'cp-muted cp-gap'}));const previous=payload.profile?.answers?.[q.key];if(previous&&previous.state==='answered'){const prior=element('div','پاسخ قبلی: '+valueLabel(q.key,previous),{class:'cp-answer-prior'});const meta=payload.profile.evidence?.[q.key];if(meta)prior.append(element('div',dateLabel(meta.at)+' · '+(meta.actor||'')));const confirm=element('button','تأیید پاسخ قبلی',{type:'button'});confirm.addEventListener('click',()=>{state.value='answered';input.value=previous.value;onChange();});prior.append(confirm);box.append(prior);}host.append(box);});$$('[data-cp-questions] input,[data-cp-questions] select,[data-cp-questions] textarea,[data-cp-questions] button').forEach(el=>el.disabled=busy||completed);}
  function renderRatingFields(){
    const host=$('[data-cp-stars]');
    host.replaceChildren();
    $('[data-cp-legacy-rating]').hidden=!data.operator_rating&&!data.operator_reason;
    if(!payload.editable)return;
    for(const q of QUESTIONS.filter(question=>question.kind==='stars')){
      const group=element('fieldset',null,{class:'cp-rating-group','data-cp-scale':q.key});
      group.append(element('legend',q.title));
      const choices=element('div',null,{class:'cp-star-choices'});
      const inputs=[];
      function paint(){
        const answer=data.answers[q.key];
        const selected=answer?.state==='answered'?answer.value:'';
        inputs.forEach(input=>{
          input.checked=selected===input.value;
          input.parentElement.classList.toggle('cp-filled',Number(input.value)<=Number(selected));
        });
      }
      function update(state,value){
        if(busy||completed||!payload.editable)return;
        data.answers[q.key]={state,value};
        paint();
        markDirty();
      }
      for(let n=1;n<=5;n++){
        const value=String(n);
        const label=n.toLocaleString('fa-IR')+' از ۵ · '+payload.labels.answers[q.key][value];
        const option=element('label',null,{class:'cp-star',title:label});
        const input=element('input',null,{type:'radio',name:'cp-rating-'+q.key,value,'aria-label':label});
        input.addEventListener('change',()=>update('answered',value));
        option.append(input,element('span','★',{'aria-hidden':'true'}),element('small',n.toLocaleString('fa-IR'),{'aria-hidden':'true'}));
        inputs.push(input);
        choices.append(option);
      }
      group.append(choices);
      host.append(group);
      paint();
    }
  }
  function syncFields(){if(!data)return;$$('[data-cp-field]').forEach(el=>{const key=el.dataset.cpField;if(el.type==='checkbox')el.checked=!!data[key];else el.value=data[key]??'';el.disabled=busy||!payload?.editable||completed||key==='do_not_contact'&&!!payload?.profile?.do_not_contact;});calendar.sync(localTehran(data.followup_at), payload.server_now);$('[data-cp-followup-wrap]').hidden=data.followup_consent!=='yes';$('[data-cp-followup-preview]').textContent=data.followup_at?'نمایش شمسی: '+dateLabel(data.followup_at):'روز و ساعت را طبق توافق واقعی وارد کنید.';renderDisc();syncDial();}
  function renderReview(){const host=$('[data-cp-review]');host.replaceChildren();if(!data)return;const list=factsFromData(data,{onlyKnown:true});addFact(list,'نتیجه تماس',OUTCOMES[data.outcome]||'هنوز انتخاب نشده');addFact(list,'اجازه واتساپ',CONSENTS[data.whatsapp_consent]);addFact(list,'اجازه تماس بعدی',CONSENTS[data.followup_consent]);if(data.followup_consent==='yes')addFact(list,'زمان توافق‌شده',data.followup_at?dateLabel(data.followup_at):'هنوز مشخص نشده');if(data.communication_style!=='unknown')addFact(list,'سبک ارتباط · برداشت این تماس',styleLabel(data.communication_style),data.communication_evidence);if(data.operator_rating)addFact(list,'برداشت کارشناس',data.operator_rating+' از ۵',data.operator_reason);if(data.notes)addFact(list,'یادداشت',data.notes);if(consentBlocked())addFact(list,'درخواست مخاطب','عدم تماس');host.append(list);}
  function substitute(text){return String(text||'').replaceAll('[نام شما]',dialog.dataset.operator||'[نام شما]').replaceAll('[نام مخاطب]',payload?.lead?.name||'[نام مخاطب]').replaceAll('[نام گالری]',payload?.lead?.name||'[نام گالری]');}
  function step(id){const g=profileGuide();const extra={
    opening:{title:'شروع · اجازه گفت‌وگو',say:g.opening,tip:'خودت و مجموعه را روشن معرفی کن؛ هویت پاسخ‌دهنده را بررسی و برای ادامه اجازه بگیر.',choices:[['اجازه ادامه داد','intro'],['وقت ندارد','busy'],['تمایل ندارد','decline'],['شماره اشتباه','wrong']]},
    intro:{title:'معرفی کوتاه',say:g.intro,tip:'بعد از پاسخ او، فقط سؤال مرتبط را بپرس. همه سؤال‌ها برای همه تماس‌ها لازم نیستند.',choices:[['اولویت مخاطب را بپرسم','priority'],['موضوع مورد علاقه را بپرسم','goal'],['فقط اطلاعات می‌خواهد','whatsapp'],['تمایلی ندارد','decline']]},
    priority:{title:'سؤال اصلی · اولویت مخاطب',say:'برای اینکه توضیحم به دردتون بخوره، چه چیزی براتون از همه چیز مهم‌تره؟',tip:'با پاسخ باز شروع کن. بعد از شنیدن، عبارت او را در کادر «چه چیزی براتون از همه چیز مهم‌تره؟» ثبت کن؛ لازم نیست او را به انتخاب‌های ما محدود کنی.',choices:[['روش و جزئیات برایش مهم است','details'],['هزینه برایش مهم است','price'],['زمان برایش مهم است','timing'],['اطمینان می‌خواهد','support'],['ترجیح توضیح را بپرسم','preference']]},
    goal:{title:'موضوع مورد علاقه',say:'دوست دارین درباره چه موضوع یا خدمتی بیشتر بدونین؟',tip:'هدف گفته‌شده را در بخش «هدف یا موضوع مورد علاقه» بنویس. نیاز درمانی، بیماری یا اضافه‌وزن را فرض نکن.',choices:[['اولویت او را بپرسم','priority'],['زمان بررسی را بپرسم','timing'],['اجازه ارسال معرفی بگیرم','whatsapp']]},
    preference:{title:'شیوه توضیح مناسب این مکالمه',say:'ترجیح می‌دین مستقیم اصل مطلب رو بگم، روش کار رو با جزئیات توضیح بدم، یا اول روند یک مراجعه رو با هم مرور کنیم؟',tip:'ترجیح بیان‌شده و شاهدش را در «سبک ارتباط در این تماس» ثبت کن. D/C/I/S اینجا فقط نشانه کوتاه سبک ارتباط است؛ نتیجه آزمون شخصیت نیست.',choices:[['مستقیم و کوتاه','direct'],['با جزئیات و شواهد','details'],['با مثال و گفت‌وگو','social'],['آرام و مرحله‌ای','support']]},
    direct:{title:'توضیح مستقیم و کوتاه',say:'حتماً. خلاصه و روشن توضیح می‌دم: [خدمت مرتبط و تأییدشده]، [هزینه و شرایط فعلی] و [قدم بعدی در صورت تمایل شما]. کدوم بخش رو بیشتر توضیح بدم؟',tip:STYLE_ADVICE.direct+' ترجیح را با شاهد در کنار صفحه ثبت کن.',choices:[['سؤال درباره هزینه','price'],['سؤال درباره روش','details'],['آماده قدم بعدی است','next'],['فعلاً نمی‌خواهد','not_now']]},
    details:{title:'توضیح با جزئیات و شواهد',say:'حتماً. درباره روش کار، محدودیت‌ها، هزینه و شرایطش توضیح می‌دم. کدوم بخش رو دوست دارین اول بررسی کنیم؟',tip:STYLE_ADVICE.details+' اگر سؤال تخصصی است از مسیر همکار درمانی استفاده کن.',choices:[['پرسش پزشکی دارد','medical'],['درباره قیمت می‌پرسد','price'],['اطلاعات مکتوب می‌خواهد','whatsapp'],['قدم بعدی','next']]},
    social:{title:'توضیح با گفت‌وگو و مثال',say:'حتماً. می‌تونم روند یک مراجعه معمولی رو کوتاه براتون توضیح بدم تا تصویر روشن‌تری داشته باشین. اول کدوم قسمت براتون جالب‌تره؟',tip:STYLE_ADVICE.social,choices:[['عکس و فیلم می‌خواهد','whatsapp'],['زمان مراجعه را می‌پرسد','timing'],['اطمینان بیشتری می‌خواهد','support'],['قدم بعدی','next']]},
    support:{title:'توضیح آرام و مرحله‌ای',say:'حتماً، با آرامش بررسی می‌کنیم. کدوم بخش هنوز براتون روشن نیست تا اول همون رو توضیح بدم؟ لازم نیست الان تصمیم بگیرین.',tip:STYLE_ADVICE.support,choices:[['پرسش پزشکی دارد','medical'],['می‌خواهد بیشتر بررسی کند','whatsapp'],['زمان دیگری مناسب است','followup'],['تمایلی ندارد','decline']]},
    timing:{title:'زمان تصمیم یا مراجعه',say:'اگر اطلاعات خدمات براتون مناسب بود، چه زمانی دوست دارین قدم بعدی رو بررسی کنین؟',tip:'پاسخ را در «زمان احتمالی تصمیم» ثبت کن. آماده‌بودن برای بررسی، به معنی رزرو یا خرید نیست.',choices:[['اکنون آماده بررسی است','next'],['بعداً مناسب است','followup'],['فقط اطلاعات می‌خواهد','whatsapp'],['مانعی دارد','barrier']]},
    barrier:{title:'روشن‌کردن مانع',say:'برای اینکه بتونین موضوع رو بررسی کنین، کدوم مورد باید اول روشن بشه: هزینه، زمان مراجعه یا توضیح بیشتر درباره خدمات؟',tip:'مانع واقعی را ثبت کن. برای رفع نگرانی از قول نتیجه قطعی، تخفیف حدسی یا فشار استفاده نکن.',choices:[['هزینه','price'],['زمان یا رفت‌وآمد','followup'],['ابهام درباره خدمات','details'],['نیاز به مشورت دارد','not_now']]},
    next:{title:'انتخاب قدم بعدی با اجازه',say:'دوست دارین ابتدا معرفی کوتاهی در واتساپ ببینین، یا زمانی برای ادامه گفت‌وگو هماهنگ کنیم؟',tip:'اگر نوبت می‌خواهد، از مسیر واقعی نوبت‌دهی استفاده کن. در این پلاک نوبت یا فروش صوری ثبت نکن.',choices:[['اجازه واتساپ بگیرم','whatsapp'],['اجازه پیگیری بگیرم','followup'],['مکالمه تمام شد','after']]}
  };if(extra[id])return extra[id];if(id==='source'&&normalize(payload?.lead?.group)!=='طلا و جواهر فروشی')return {title:'منبع شماره',say:'اجازه بدین منبع ثبت شماره رو در پرونده بررسی کنم تا دقیق پاسخ بدم. اگر تمایلی ندارین، ادامه نمی‌دم.',tip:'فقط منبع واقعی ثبت‌شده را بیان کن. نام گروه، مدرک درخواست یا رضایت قبلی نیست.',choices:[['اجازه ادامه داد','intro'],['نمی‌خواهد ادامه بدهد','decline']]};return guide.nodes[id];}
  function renderStep(focus){const n=step(current)||step('opening');$('[data-cp-step-title]').textContent=n.title;$('[data-cp-script]').textContent=substitute(n.say);$('[data-cp-tip]').textContent=n.tip;$('[data-cp-choices]').replaceChildren();n.choices.forEach(([text,target])=>{const b=element('button',text,{type:'button'});b.addEventListener('click',()=>go(target));$('[data-cp-choices]').append(b);});$('[data-cp-back]').disabled=!trail.length;if(focus)$('[data-cp-step-title]').focus({preventScroll:true});}
  function go(id){if(id==='after'){showTab('after',true);return;}if(!step(id))return;trail.push(current);current=id;showTab('during');renderStep(true);}
  function renderQuick(){const quick=[['اولویت مخاطب','priority'],['سبک توضیح','preference'],['وقت ندارم','busy'],['فعلاً نه','not_now'],['قیمت چقدر است؟','price'],['شماره از کجا؟','source'],['سؤال پزشکی','medical'],['اجازه واتساپ','whatsapp'],['اجازه پیگیری','followup'],['نمی‌خواهم / عدم تماس','decline']];const host=$('[data-cp-quick]');host.replaceChildren();quick.forEach(([label,target])=>{const b=element('button',label,{type:'button'});if(target==='decline')b.className='cp-danger';b.addEventListener('click',()=>go(target));host.append(b);});}
  const intakeStatus = {
    qr_ready: 'کد QR فرم در مطب آماده است', qr_started: 'تکمیل فرم در مطب شروع شده',
    link_ready: 'لینک آماده؛ پیامک ارسال نشده', ready: 'آمادهٔ ارسال', pending: 'در حال ارسال پیامک', sent: 'درگاه پیامک لینک را پذیرفت', started: 'تکمیل فرم شروع شده',
    complete: 'فرم تکمیل شد', expired: 'لینک قبلی منقضی شد', failed: 'ارسال ناموفق',
  };
  let intakeRefreshTimer, intakeRefreshing=false, intakeRevision=0, intakeMutation=false;
  function renderIntake() {
    clearTimeout(intakeRefreshTimer);
    const panel = $('[data-cp-intake]');
    const items = payload?.operational?.intake_appointments || [];
    panel.hidden = !payload?.editable || !items.length;
    const list = $('[data-cp-intake-list]');
    list.replaceChildren();
    if (panel.hidden) return;
    if (items.some(item => !['complete','expired'].includes(item.status))) intakeRefreshTimer = setTimeout(refreshIntake, items.some(item => item.status === 'pending') ? 4000 : 15000);
    for (const item of items) {
      const row = element('div', null, {class: 'cp-intake-row'});
      const description = element('div');
      description.append(element('strong', [item.branch, item.date, item.time].join(' · ')),
                         element('small', intakeStatus[item.status] || ''));
      row.append(description);
      if (item.send_url && item.status !== 'pending') {
        const resend = ['sent', 'started'].includes(item.status);
        const button = element('button', resend ? 'ارسال مجدد فرم اولیه' : 'ارسال فرم اولیه', {type:'button'});
        button.addEventListener('click', async () => {
          if (button.disabled || intakeMutation) return;
          intakeMutation=true;intakeRevision++;
          button.disabled = true;
          const message = $('[data-cp-intake-message]');
          const leadId = payload.lead.id;
          message.textContent = 'در حال ارسال…';
          try {
            const body = new FormData();
            if (resend) body.set('resend', '1');
            const result = await request(item.send_url, {
              method:'POST', body, headers:{'X-CSRFToken': csrf(), 'X-Requested-With':'XMLHttpRequest'}
            });
            if (payload?.lead?.id !== leadId || !dialog.open) return;
            item.status = result.status;
            if (item.status === 'complete') item.send_url = item.copy_url = '';
            message.textContent = result.message;
            renderIntake();
          } catch (error) {
            if (payload?.lead?.id === leadId) {
              message.textContent = error.message;
              refreshIntake();
            }
          } finally { button.disabled = false;intakeMutation=false;if(dialog.open)renderIntake(); }
        });
        row.append(button);
      }
      if (item.copy_url && !['pending','complete'].includes(item.status)) {
        const copy = element('button', 'کپی لینک خصوصی فرم', {type:'button'});
        copy.addEventListener('click', async () => {
          if (copy.disabled || intakeMutation) return;
          intakeMutation=true;intakeRevision++;
          const leadId = payload.lead.id;
          const message = $('[data-cp-intake-message]');
          copy.disabled = true;
          try {
            const result = await request(item.copy_url, {method:'POST', body:new FormData(), headers:{'X-CSRFToken':csrf(),'X-Requested-With':'XMLHttpRequest'}});
            if (!dialog.open || payload?.lead?.id!==leadId) return;
            item.status=result.status;
            if (item.status==='complete') item.send_url=item.copy_url='';
            message.textContent=result.message || '';
            if (result.link) {
              try {
                await navigator.clipboard.writeText(result.link);
                if (dialog.open && payload?.lead?.id===leadId) message.textContent='لینک خصوصی کپی شد؛ فقط برای همان مراجعه‌کننده ارسال کنید.';
              } catch (_) {
                if (dialog.open && payload?.lead?.id===leadId) {
                  const input=element('input',null,{type:'text',readonly:'readonly','aria-label':'لینک خصوصی فرم'});input.value=result.link;
                  message.textContent='لینک را برای همان مراجعه‌کننده کپی کنید:';
                  message.append(input);input.select();
                }
              }
            }
            if(dialog.open && payload?.lead?.id===leadId) renderIntake();
          } catch(error) {
            if(dialog.open && payload?.lead?.id===leadId) message.textContent=error.message;
          } finally { copy.disabled=false;intakeMutation=false;if(dialog.open)renderIntake(); }
        });
        row.append(copy);
      }
      list.append(row);
    }
  }
  async function refreshIntake() {
    if (!dialog.open || !payload?.editable || !endpoint) return;
    if(intakeRefreshing || intakeMutation){ clearTimeout(intakeRefreshTimer);intakeRefreshTimer=setTimeout(refreshIntake,4000);return; }
    intakeRefreshing=true;
    const activeEndpoint = endpoint, revision=intakeRevision;
    try {
      const fresh = await request(activeEndpoint);
      if (dialog.open && endpoint === activeEndpoint && revision===intakeRevision && !intakeMutation && payload?.lead?.id === fresh.lead?.id) {
        payload.operational.intake_appointments = fresh.operational.intake_appointments;
        renderIntake();
      }
    } catch (_) { /* Keep the current plaque and its unsaved answers. */
      if(dialog.open && endpoint===activeEndpoint) intakeRefreshTimer=setTimeout(refreshIntake,15000);
    } finally { intakeRefreshing=false; }
  }
  window.addEventListener('focus', refreshIntake);
  function showOperational() {
    $('[data-cp-intake-message]').textContent = '';
    renderIntake();
    const op = payload.operational || {}, host = $('[data-cp-operational]');
    const facts = element('dl', null, {class:'cp-facts'});
    if (op.result) addFact(facts, 'وضعیت ثبت‌شده در پرونده', op.result);
    if (op.due) addFact(facts, 'موعد فعلی در صف پیگیری', [op.due,op.time].filter(Boolean).join(' · '));
    if (op.notes) addFact(facts, 'یادداشت پرونده', op.notes);
    if (payload.editable && payload.profile?.notes) addFact(facts, 'یادداشت پلاک قبلی', payload.profile.notes);
    host.replaceChildren(facts);
    const book = $('[data-cp-book]');
    if (op.appointment_url) book.href = op.appointment_url;
    else book.removeAttribute('href');
    const deposit = $('[data-cp-deposit]');
    if (deposit) {
      if (op.deposit_url) deposit.href = op.deposit_url;
      else deposit.removeAttribute('href');
    }
  }
  function renderAll(){showOperational();const g=profileGuide(),management=!payload.editable;$('#cpTitle').textContent=(payload.editable?'پلاک تماس · ':'سوابق تماس · ')+payload.lead.name;$('#cpSubtitle').textContent=management?'خلاصه مدیریتی تماس‌ها':'پلاک تماس · پرونده و راهنمای مکالمه';$('[data-cp-identity]').textContent=[payload.lead.group||'گروه عمومی',payload.lead.owner?'مسئول: '+payload.lead.owner:''].filter(Boolean).join(' · ');dialog.classList.toggle('cp-management',management);$$('[data-cp-edit-only]').forEach(el=>el.hidden=management);showContact();$$('[data-cp-operator-only]').forEach(el=>el.hidden=management);tabs.filter(t=>['during','after'].includes(t.dataset.cpTab)).forEach(t=>t.hidden=management);$('#cpBeforeTab').textContent=management?'خلاصه مدیریتی':'قبل از تماس';$('[data-cp-prior-title]').textContent=management?'خلاصه مدیریتی تماس‌ها':'از تماس‌های قبل چه می‌دانیم؟';$('[data-cp-purpose]').hidden=management;$('[data-cp-purpose]').textContent=g.purpose||'پیش از تماس، منبع و آخرین توافق پرونده را مرور کنید.';$('[data-cp-checklist]').replaceChildren();(g.before||[]).forEach(t=>$('[data-cp-checklist]').append(element('li',t)));renderReadiness();renderPrior();renderHistory();renderQuestions();renderRatingFields();syncFields();renderStep(false);renderReview();$('[data-cp-followup]').disabled=busy||management||completed;$('[data-cp-discard]').hidden=!draftExists||management;$('[data-cp-new]').hidden=!completed||management;$$('[data-cp-draft],[data-cp-finalize]').forEach(b=>b.hidden=management||completed);markDirty();if(management){$('[data-cp-save-state]').textContent='نمای فقط‌خواندنی';$('[data-cp-footer-status]').textContent='نمای فقط‌خواندنی · سوابق پرونده';}syncDial();}
  async function request(url,options){const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),25000);try{const response=await fetch(url,{credentials:'same-origin',cache:'no-store',signal:controller.signal,...options});const result=await response.json().catch(()=>null);if(response.redirected&&options?.method==='POST'){const error=new Error('ثبت تأیید نشد؛ نشست یا تأیید امنیتی صفحه نیازمند بررسی است. نوشته‌های شما حفظ شده‌اند.');error.status=403;throw error;}if(!response.ok||!result?.ok){const error=new Error(result?.error||'پاسخ معتبر از سامانه دریافت نشد.');error.status=response.status;error.code=result?.code;throw error;}return result;}catch(e){if(e.name==='AbortError')throw new Error('پاسخ سرور نرسید؛ نوشته‌ها حفظ شده‌اند. دوباره ذخیره را بزنید تا وضعیت ثبت بررسی شود.');throw e;}finally{clearTimeout(timeout);}}
  function csrf(){return dialog.querySelector('[name=csrfmiddlewaretoken]')?.value||document.querySelector('[name=csrfmiddlewaretoken]')?.value||'';}
  async function open(trigger){if(dialog.open){alertText('ابتدا پلاک فعلی را ببندید.');return;}opener=trigger;endpoint=trigger.dataset.callPlaqueUrl;const scope=trigger.closest('.cc-work-row,.cc-card,[data-call-scope]');const selected=scope?.querySelector('[data-contact-select]');const raw=selected?.value||trigger.dataset.callPhone||'';phone=dialable(raw);callStartURL=trigger.dataset.callStartUrl||scope?.dataset.callUrl||'';loaded=false;completed=false;payload=null;data=null;baseline='';pendingRequest=null;current='opening';trail=[];draftExists=false;$('#cpTitle').textContent='پلاک تماس · '+(trigger.dataset.leadName||'در حال دریافت');$('[data-cp-identity]').textContent=trigger.dataset.leadGroup||'';$('[data-cp-recovery]').hidden=true;alertText('در حال دریافت پرونده…');dialog.classList.remove('cp-management');$$('[data-cp-edit-only]').forEach(el=>el.hidden=true);$$('[data-cp-dial],[data-cp-dnc]').forEach(el=>el.hidden=true);$('[data-cp-operational]').replaceChildren();$('[data-cp-book]').hidden=true;$('[data-cp-prior]').replaceChildren();$('[data-cp-history]').replaceChildren();$('[data-cp-checklist]').replaceChildren();$('[data-cp-purpose]').textContent='';$('[data-cp-score]').textContent='—';$('[data-cp-score-label]').textContent='در حال دریافت';$('[data-cp-meter]').style.width='0%';$('[data-cp-rating]').textContent='';$('[data-cp-style]').textContent='';$('[data-cp-save-state]').textContent='در حال دریافت…';tabs.forEach(t=>t.hidden=false);showTab('before');dialog.showModal();setBusy(true);const ticket=++openTicket;try{const result=await request(endpoint);if(ticket!==openTicket)return;payload=result;loaded=true;draftExists=!!result.draft;data=clone(result.draft?.data||emptyData());if(result.profile?.do_not_contact)data.do_not_contact=true;baseline=JSON.stringify(data);renderAll();alertText(draftExists?'پیش‌نویس ذخیره‌شده بازیابی شد؛ می‌توانید ادامه دهید.':!result.editable?'نمای مشاهده سوابق؛ ثبت تماس با کارشناس مسئول پرونده است.':'');tabs[0].focus();}catch(e){if(ticket===openTicket){alertText(e.message,true);$('[data-cp-footer-status]').textContent='پرونده دریافت نشد؛ پنجره را ببندید و دوباره باز کنید.';}}finally{if(ticket===openTicket)setBusy(false);}}
  function validateFinal(){if(!data.outcome)return 'نتیجه واقعی تماس را انتخاب کنید.';if(data.operator_rating&&!data.operator_reason.trim())return 'برای برداشت کارشناس، یک دلیل کوتاه بنویسید.';if(data.communication_style!=='unknown'&&!data.communication_evidence.trim())return 'برای سبک توضیح انتخاب‌شده، پاسخ یا شاهد واقعی را بنویسید.';if(consentBlocked()&&(data.followup_consent==='yes'||data.whatsapp_consent==='yes'||data.followup_at))return 'درخواست عدم تماس با اجازه ارسال یا پیگیری تازه سازگار نیست؛ پاسخ واقعی مخاطب را بررسی کنید.';if(data.outcome==='follow_up'&&(data.followup_consent!=='yes'||!data.followup_at))return 'برای پیگیری، اجازه صریح و زمان توافق‌شده لازم است.';for(const q of QUESTIONS){const a=data.answers[q.key];if(a?.state==='answered'&&!String(a.value??'').trim())return 'پاسخ سؤال «'+q.title+'» خالی است؛ جواب را وارد یا وضعیت سؤال را اصلاح کنید.';}return '';}
  function uniqueId(){if(window.crypto?.randomUUID)return window.crypto.randomUUID();return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g,c=>{const r=Math.floor(Math.random()*16);return(c==='x'?r:(r&3|8)).toString(16);});}
  async function save(action,closeAfter){if(busy||!loaded||!payload?.editable||completed&&action!=='discard_draft')return false;if(action==='finalize'){const problem=validateFinal();if(problem){alertText(problem,true);showTab('after');return false;}}const body={version:payload.version,action,data:clone(data)};const signature=JSON.stringify(body);if(!pendingRequest||pendingRequest.signature!==signature)pendingRequest={signature,body:{...body,request_id:uniqueId()}};setBusy(true);alertText(action==='finalize'?'در حال ثبت نهایی تماس…':action==='discard_draft'?'در حال کنار گذاشتن پیش‌نویس…':'در حال ذخیره پیش‌نویس…');try{const result=await request(endpoint,{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':csrf()},body:JSON.stringify(pendingRequest.body)});const expected={save_draft:'draft',finalize:'final',discard_draft:'discard'}[action];if(result.saved!==expected){const error=new Error('سرور ثبت این تغییر را تأیید نکرد. نوشته‌ها حفظ شده‌اند؛ نسخه پرونده را بررسی کنید.');error.status=403;throw error;}payload=result;pendingRequest=null;draftExists=!!result.draft;completed=action==='finalize';if(action==='discard_draft'){data=emptyData();completed=false;}else if(result.draft?.data)data=clone(result.draft.data);baseline=JSON.stringify(data);renderAll();$('[data-cp-recovery]').hidden=true;alertText(action==='finalize'?'نتیجه تماس و پاسخ‌ها در پرونده ثبت شد.':action==='discard_draft'?'پیش‌نویس کنار گذاشته شد؛ سوابق نهایی تغییری نکرد.':'پیش‌نویس ذخیره شد و با باز کردن دوباره همین پرونده قابل ادامه است.');$('[data-cp-save-state]').textContent=completed?'تماس ثبت شد · '+dateLabel(new Date().toISOString()):draftExists?'پیش‌نویس ذخیره‌شده':'آماده تماس تازه';$('[data-cp-footer-status]').textContent=completed?'ثبت نهایی انجام شد':draftExists?'پیش‌نویس در پرونده ذخیره است':'پلاک متصل به پرونده';document.dispatchEvent(new CustomEvent('call-plaque-saved',{detail:{leadId:result.lead.id,leadName:result.lead.name,leadUrl:result.operational?.lead_url,phone:phone,profile:result.profile,label:OUTCOMES[result.profile.outcome],due:[result.operational?.due,result.operational?.time].filter(Boolean).join(" · "),action}}));if(closeAfter){hideConfirm();dialog.close();}else if(completed)showTab('history',true);return true;}catch(e){alertText(e.message,true);if(e.status===409||e.status===403)$('[data-cp-recovery]').hidden=false;return false;}finally{setBusy(false);}}
  function showConfirm(mode){confirmMode=mode||'close';$('.cp-shell').inert=true;$('[data-cp-close-confirm]').hidden=false;$('#cpConfirmTitle').textContent=mode==='discard'?'پیش‌نویس این تماس کنار گذاشته شود؟':'تغییرات هنوز ذخیره نشده‌اند';$('[data-cp-confirm-text]').textContent=mode==='discard'?'فقط پیش‌نویس ناتمام حذف می‌شود؛ سوابق تماس‌های نهایی حفظ می‌شوند.':'پیش‌نویس را ذخیره کنید تا بعداً قابل ادامه باشد.';$('[data-cp-save-close]').hidden=mode==='discard';$('[data-cp-leave]').textContent=mode==='discard'?'کنار گذاشتن پیش‌نویس':'بستن بدون ذخیره تغییرات جدید';$('[data-cp-continue]').focus();}
  function hideConfirm(){$('.cp-shell').inert=false;$('[data-cp-close-confirm]').hidden=true;}
  function requestClose(){if(busy){alertText('ذخیره در حال انجام است؛ لطفاً تا دریافت نتیجه صبر کنید.');return;}if(dirty())showConfirm('close');else dialog.close();}
  document.addEventListener('click',e=>{const trigger=e.target.closest('[data-call-plaque-url]');if(!trigger)return;e.preventDefault();e.stopPropagation();open(trigger);});
  tabs.forEach(t=>{t.addEventListener('click',()=>{if(!loaded)return;showTab(t.dataset.cpTab);});t.addEventListener('keydown',e=>{const visible=tabs.filter(x=>!x.hidden),i=visible.indexOf(t);let n=i;if(e.key==='ArrowLeft')n=(i+1)%visible.length;else if(e.key==='ArrowRight')n=(i+visible.length-1)%visible.length;else if(e.key==='Home')n=0;else if(e.key==='End')n=visible.length-1;else return;e.preventDefault();showTab(visible[n].dataset.cpTab,true);});});
  $$('[data-cp-close]').forEach(b=>b.addEventListener('click',requestClose));dialog.addEventListener('cancel',e=>{e.preventDefault();if(!$('[data-cp-close-confirm]').hidden)hideConfirm();else requestClose();});dialog.addEventListener('close',()=>{intakeRevision++;clearTimeout(intakeRefreshTimer);$('[data-cp-intake-message]').textContent='';openTicket++;hideConfirm();loaded=false;payload=null;data=null;phone='';pendingRequest=null;opener?.focus();});
  window.addEventListener('beforeunload',e=>{if(dirty()||busy&&loaded){e.preventDefault();e.returnValue='';}});
  $('[data-cp-begin]').addEventListener('click',()=>{showTab('during',true);});$('[data-cp-go-after]').addEventListener('click',()=>showTab('after',true));$('[data-cp-back]').addEventListener('click',()=>{if(trail.length){current=trail.pop();renderStep(true);}});$('[data-cp-restart]').addEventListener('click',()=>{current='opening';trail=[];renderStep(true);});
  $('[data-cp-font]').addEventListener('click',e=>{const large=dialog.classList.toggle('cp-large');e.currentTarget.setAttribute('aria-pressed',String(large));e.currentTarget.textContent=large?'اندازه معمولی':'متن درشت‌تر';});
  $$('[data-cp-field]').forEach(el=>el.addEventListener('input',()=>{if(busy||!loaded||!payload.editable||completed)return;const key=el.dataset.cpField;data[key]=el.type==='checkbox'?el.checked:key==='operator_rating'?(el.value?Number(el.value):null):el.value;if(key==='followup_consent'&&el.value!=='yes')data.followup_at=null;if(key==='outcome'&&el.value==='do_not_contact')data.do_not_contact=true;if(payload.profile.do_not_contact)data.do_not_contact=true;syncFields();markDirty();}));
  const calendar = window.createPlaqueCalendar(dialog);
  $('[data-cp-followup]').addEventListener('input',e=>{if(busy||!loaded||!payload.editable||completed)return;const value=e.target.value;const parsed=value?new Date(value+(value.length===16?':00':'')+'+03:30'):null;data.followup_at=parsed&&Number.isFinite(parsed.getTime())?parsed.toISOString():null;if(data.followup_at && ['', 'answered'].includes(data.outcome)){data.outcome='follow_up';$('[data-cp-field="outcome"]').value='follow_up';}$('[data-cp-followup-preview]').textContent=data.followup_at?'نمایش شمسی: '+dateLabel(data.followup_at):'روز و ساعت را طبق توافق واقعی وارد کنید.';markDirty();});
  $$('[data-cp-draft]').forEach(b=>b.addEventListener('click',()=>save('save_draft')));$('[data-cp-finalize]').addEventListener('click',()=>save('finalize'));$('[data-cp-discard]').addEventListener('click',()=>showConfirm('discard'));$('[data-cp-save-close]').addEventListener('click',()=>save('save_draft',true));$('[data-cp-continue]').addEventListener('click',()=>{hideConfirm();tabs.find(t=>t.getAttribute('aria-selected')==='true')?.focus();});$('[data-cp-leave]').addEventListener('click',async()=>{if(confirmMode==='discard'){hideConfirm();await save('discard_draft');}else{hideConfirm();dialog.close();}});
  $('[data-cp-new]').addEventListener('click',()=>{completed=false;data=emptyData();baseline=JSON.stringify(data);current='opening';trail=[];renderAll();alertText('پلاک تازه آماده است؛ سوابق قبلی در بخش سوابق باقی مانده‌اند.');showTab('before',true);});
  $('[data-cp-copy-local]').addEventListener('click',async()=>{try{const lines=['پلاک تماس: '+(payload?.lead?.name||''),$('[data-cp-review]').innerText];await navigator.clipboard.writeText(lines.join('\n'));alertText('نوشته‌های فعلی کپی شد. با دریافت نسخه تازه، ابتدا پیش‌نویس همکار را بررسی کنید.');}catch(e){alertText('کپی خودکار ممکن نشد؛ متن جمع‌بندی را انتخاب و با گزینه کپی دستگاه بردارید.',true);}});
  $('[data-cp-reload]').addEventListener('click',async()=>{if(busy)return;if(dirty()&&!window.confirm('نسخه تازه سرور دریافت می‌شود و نوشته‌های ذخیره‌نشده این پنجره جایگزین می‌شوند. ابتدا آن‌ها را کپی کرده‌اید؟'))return;setBusy(true);try{const fresh=await request(endpoint);payload=fresh;draftExists=!!fresh.draft;completed=false;data=clone(fresh.draft?.data||emptyData());baseline=JSON.stringify(data);renderAll();$('[data-cp-recovery]').hidden=true;alertText('نسخه تازه دریافت شد؛ پیش از ادامه اطلاعات را مرور کنید.');}catch(e){alertText(e.message,true);}finally{setBusy(false);}});
  $('[data-cp-dial]').addEventListener('click',async e=>{e.preventDefault();if(busy||!payload?.editable||!phone||consentBlocked())return;const pilot=eligiblePilot();setBusy(true);try{if(pilot){const result=await request(payload.oneclick.url,{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':csrf()},body:JSON.stringify({phone:phone,request_id:uniqueId()})});if(result?.status!=='queued'||result?.ok!==true)throw new Error('مرکز تلفن درخواست را تأیید نکرد؛ داخلی را بررسی کنید.');alertText(result.message);return;}if(callStartURL){const body=new FormData();body.append('csrfmiddlewaretoken',csrf());const response=await fetch(callStartURL,{method:'POST',credentials:'same-origin',headers:{'X-CSRFToken':csrf(),'X-Requested-With':'XMLHttpRequest'},body});const result=await response.json().catch(()=>null);if(response.redirected||!response.ok||result?.ok!==true){if(result?.code==='do_not_contact'){payload.profile.do_not_contact=true;syncDial();}throw new Error(result?.error||'اجازه شروع تماس تأیید نشد.');}}else{const fresh=await request(endpoint);if(fresh.profile?.do_not_contact){payload.profile.do_not_contact=true;syncDial();throw new Error('درخواست عدم تماس تازه در پرونده ثبت شده است.');}}window.location.href='tel:'+phone;}catch(error){alertText(pilot?'درخواست تماس تأیید نشد؛ قبل از تلاش مجدد داخلی را بررسی کنید. '+error.message:error.message,true);}finally{setBusy(false);}});
  const discStyles = {D:'direct', I:'social', S:'support', C:'details'};
  $('[data-cp-copy-phone]').addEventListener('click',async()=>{
    if(!payload?.editable||!phone) return;
    const feedback=$('[data-cp-contact-feedback]');
    try {
      await navigator.clipboard.writeText(phone);
      feedback.textContent='شماره کپی شد.';
    } catch {
      const range=document.createRange();
      range.selectNodeContents($('[data-cp-phone]'));
      const selection=window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      feedback.textContent='شماره را با گزینهٔ کپی دستگاه بردارید.';
    }
  });
  function discLetters(style){
    const single = Object.keys(discStyles).find(letter=>discStyles[letter]===style);
    if(single)return single;
    return style?.length===2 && payload?.labels.communication[style] ? style : '';
  }
  function styleLabel(style){
    return STYLES[style] || payload?.labels.communication[style] || STYLES.unknown;
  }
  function renderDisc(){
    const style = data.communication_style;
    const code = discLetters(style);
    for(const button of $$('[data-disc-letter]')){
      const letter = button.dataset.discLetter;
      button.setAttribute('aria-pressed',String(code.includes(letter)));
      button.setAttribute('aria-label',STYLES[discStyles[letter]]);
      button.title = STYLES[discStyles[letter]];
    }
    $('[data-disc-result]').textContent = code || (style==='mixed'?'ترکیبی':'');
    $('[data-disc-observation]').hidden = style==='unknown' && !data.communication_evidence;
    $('[data-cp-style-advice]').textContent = Array.from(code,letter=>STYLE_ADVICE[discStyles[letter]]).join(' ') || STYLE_ADVICE[style];
  }
  for(const button of $$('[data-disc-letter]')){
    button.addEventListener('click',()=>{
      if(busy || !loaded || !payload.editable || completed)return;
      const letter = button.dataset.discLetter;
      const previous = discLetters(data.communication_style);
      const code = previous.includes(letter) ? previous.replace(letter,'') : previous.slice(0,1)+letter;
      data.communication_style = discStyles[code] || code || 'unknown';
      renderDisc();
      markDirty();
    });
  }
  const discGuide = $('#cpDiscGuide');
  const discHelp = $('.cp-disc-help');
  discHelp.addEventListener('click',()=>{
    discGuide.hidden = !discGuide.hidden;
    discHelp.setAttribute('aria-expanded', String(!discGuide.hidden));
  });
  dialog.addEventListener('close',()=>{
    discGuide.hidden = true;
    discHelp.setAttribute('aria-expanded','false');
  });
  renderQuick();
})();
