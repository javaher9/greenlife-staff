function renderHydro(host, state, actions) {
  const ns = 'http://www.w3.org/2000/svg';
  const flowers = state.flowers || [];
  const live = state.live === true || state.mode === 'live';
  const quantity = value => typeof value === 'number' && Number.isFinite(value) && value >= 0 ? Math.floor(value) : null;
  const count = quantity(state.newCount);
  const waiting = quantity(state.unassigned);
  const rows = Math.max(1, Math.ceil(flowers.length / 4));
  const height = 254 + 138 * rows;
  const capacity = Math.max(60, Math.ceil((count ?? 0) / 60) * 60);
  const motionMedia = window.matchMedia('(prefers-reduced-motion: reduce)');
  const reduced = motionMedia.matches;
  host._glMotionCleanup?.();
  const refreshMotion = () => { if (host.isConnected) renderHydro(host, state, actions); };
  motionMedia.addEventListener('change', refreshMotion, { once:true });
  host._glMotionCleanup = () => motionMedia.removeEventListener('change', refreshMotion);
  host.dataset.hydroMode = live ? 'live' : 'demo';
  host.dataset.countKnown = String(count !== null);
  const uid = host.dataset.hydroUid || ('gh' + (renderHydro.sequence = (renderHydro.sequence || 0) + 1));
  host.dataset.hydroUid = uid;
  host.classList.add('gl-hydro');
  host.style.setProperty('--hydro-h', height);
  const esc = value => String(value).replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'})[c]);
  const id = k => uid + '-' + k;
  const url = k => 'url(#' + id(k) + ')';
  const grad = (k,stops,y = false) => '<linearGradient id="'+id(k)+'" x1="0" y1="0" x2="'+(y?'0':'1')+'" y2="'+(y?'1':'0')+'">'+stops.map(([t,c,a=1])=>'<stop offset="'+t+'" stop-color="'+c+'" stop-opacity="'+a+'"/>').join('')+'</linearGradient>';
  const radial = (k,stops) => '<radialGradient id="'+id(k)+'">'+stops.map(([t,c,a=1])=>'<stop offset="'+t+'" stop-color="'+c+'" stop-opacity="'+a+'"/>').join('')+'</radialGradient>';
  const theme = count === null ? ['#dae7ea','#9baab2','#73858d','#28343b'] : count < 10 ? ['#ffb7a8','#ff6a77','#da345d','#590d31'] : count < 30 ? ['#e7ceff','#b58aff','#8056ef','#29184f'] : ['#c4fbff','#59d4ff','#148be5','#0c2b5f'];
  const metal = [[0,'#243343'],[.13,'#52647a'],[.23,'#c0d0d4'],[.3,'#354554'],[.54,'#182932'],[.68,'#4f6975'],[.83,'#d8eaf1'],[.9,'#697d87'],[1,'#1b2934']];
  const brass = [[0,'#493619'],[.15,'#af7e3a'],[.32,'#f9dea4'],[.44,'#b59250'],[.65,'#8c672c'],[.83,'#dbb368'],[1,'#614722']];
  const colors = [['#ffefd1','#e3cea3','#977d51'],['#d9b9ff','#a16ee1','#60358e'],['#f4f6ff','#dae5f3','#8f98b8'],['#ffed99','#e6b44a','#a86b29'],['#ffabc0','#e56b89','#943a60'],['#ffdfdd','#eaa8bb','#b46d87'],['#a8f8ed','#59c9bf','#348e88'],['#e9bbff','#c18cdd','#7e58b1']];
  const defs = [
    grad('chrome',metal), grad('brass',brass), grad('handle',[[0,'#9c411f'],[.20,'#ee7441'],[.42,'#ffab72'],[.65,'#f78c50'],[1,'#a54e2a']]),
    grad('glass', [[0,'#c0ebff',.44],[.034,'#e2ffff',.78],[.067,'#4d7087',.32],[.13,'#c0edff',.2],[.24,'#30435b',.12],[.68,'#17283b',.09],[.85,'#092033',.38],[.94,'#7da9bc',.46],[.98,'#e7ffff',.72],[1,'#203441',.9]]),
    grad('liquid',[[0,theme[3]],[.08,theme[2]],[.22,theme[1]],[.43,theme[2]],[.8,theme[2]],[1,theme[3]]]),
    grad('depth',[[0,theme[0],.18],[.24,theme[1],.05],[.8,theme[3],.45],[1,theme[3],.87]],true),
    grad('rim',[[0,'#88c8e8',.22],[.24,'#edfcff',.88],[.60,'#74b2d3',.18],[.90,'#a4dbf5',.66],[1,'#396276',.4]]),
    grad('surface',[[0,theme[2]],[.24,theme[1]],[.65,theme[0]],[1,theme[2]]]),
    radial('aura',[[0,theme[2],.33],[.45,theme[2],.095],[1,theme[2],0]]),
    radial('under',[[0,'#60ddf1',.25],[.35,'#45b4dc',.12],[1,'#4b9bd7',0]]),
    grad('pedestal',[[0,'#101823'],[.26,'#33404f'],[.48,'#101e2b'],[.7,'#344e5c'],[1,'#111923']]),
    grad('leaves',[[0,'#22453c'],[.45,'#5b8972'],[.65,'#8bc698'],[1,'#39705d']]),
    ...colors.map((v,i)=>grad('petal'+i,[[0,v[2]],[.44,v[1]],[.7,v[0]],[1,v[1]]]))
  ].join('');
  const tankShell = 'M199 62 C199 51 301 51 301 62 L301 177 C301 192 199 192 199 177 Z';
  const f = Math.min(1,(count ?? 0)/capacity);
  const surfaceY=176-104*f, left=202,right=298;
  const wave = bend=>'M'+left+' '+surfaceY+' C218 '+(surfaceY-7+bend)+' 276 '+(surfaceY-8-bend)+' '+right+' '+surfaceY+' C281 '+(surfaceY+9+bend)+' 221 '+(surfaceY+9-bend)+' '+left+' '+surfaceY+' Z';
  const fluidWall='M202 '+surfaceY+' C220 '+(surfaceY+9)+' 283 '+(surfaceY+9)+' 298 '+surfaceY+' V179 Q250 197 202 179Z';
  const colX=i=>437.5-125*(i%4);
  const rowY=i=>258+138*Math.floor(i/4);
  function flowerDrawing(i,virtual){
    const palette=i%colors.length,fill=url('petal'+palette),edge=colors[palette][0];
    let body='';
    if(virtual){
      const n=i%2?5:6;
      for(let j=0;j<n;j++){
        body+='<g transform="rotate('+j*360/n+')"><path d="M0 -1 L-5 -8 -4 -18 0 -23 5 -16 6 -8Z" fill="'+fill+'" fill-opacity=".28" stroke="'+edge+'" stroke-width=".8"/><path d="M0 -1 L0 -19 -4 -12 M0 -9 L4 -14" fill="none" stroke="'+edge+'" opacity=".8" stroke-width=".7"/><rect x="-1.3" y="-22.8" width="2.6" height="2.6" transform="rotate(45 0 -21.5)" fill="'+edge+'"/></g>';
      }
      body+='<path d="M-5 -3 0 -6 5 -3 5 3 0 6 -5 3Z" fill="'+fill+'" stroke="'+edge+'" stroke-width=".7"/><path d="M-3 0H3 M0 -3V3" stroke="#e1ffff" stroke-width=".75"/>';
    }else if(i%6===4){
      body='<path d="M-3 15 C-12 15 -17 7 -19 -8 Q-9 -6 -5 -12 L0 -21 7 -12 17 -16 Q22 8 7 15Z" fill="'+fill+'"/><path d="M-18 -9 Q0 -7 7 14 Q-9 17 -15 3Z M16 -14 Q1 -3 -2 14 Q14 11 16 -14" fill="'+fill+'" stroke="'+edge+'" stroke-width=".65"/>';
    }else{
      const shapes=['M0 2 C-5 -4 -10 -13 -5 -19 Q-1 -24 1 -24 Q6 -23 8 -18 C11 -11 5 -4 0 2Z','M0 2 C-9 -1 -16 -7 -13 -14 Q-11 -22 -4 -21 Q1 -24 7 -20 C14 -17 13 -9 6 -4Z','M0 2 C-4 -5 -8 -13 -5 -18 Q-2 -24 3 -25 C1 -17 12 -15 7 -8 Q4 -3 0 2Z','M0 2 Q-7 -4 -6 -13 Q-6 -21 0 -26 Q5 -18 6 -10 Q6 -2 0 2Z','','M0 2 C-9 -1 -14 -8 -11 -13 Q-7 -20 0 -19 Q8 -21 12 -15 C14 -8 7 -2 0 2Z'];
      const layers=[[6],[5],[7],[14,13],[0],[8,7,5]][i%6];
      layers.forEach((n,z)=>{
        for(let j=0;j<n;j++){
          const angle=j*360/n+z*21+(i%2)*12;
          body+='<g transform="rotate('+angle+') scale('+(1-z*.22)+')"><path d="'+shapes[i%6]+'" fill="'+fill+'" stroke="'+colors[palette][2]+'" stroke-width=".5"/><path d="M0 0 Q-3 -9 0 -17" fill="none" stroke="'+edge+'" stroke-opacity=".65" stroke-width=".65"/></g>';
        }
      });
      if(i%6===0)body+='<path d="M-6 -5 Q-3 -9 0 -5 Q4 -9 7 -5 L5 3 Q0 9 -5 3Z" fill="#f4b14d" stroke="#fff3bc"/>';
      body+='<circle r="'+(i%6===3?7:3.7)+'" fill="'+(i%6===3?'#835023':'#edbf68')+'"/>';
      for(let n=0;n<9;n++){const a=n*2.39996,r=Math.sqrt(n)*.99;body+='<circle cx="'+(Math.cos(a)*r)+'" cy="'+(Math.sin(a)*r)+'" r=".7" fill="#ffe5a0"/>'}
    }
    const leaves=virtual?'':'<path d="M-3 9Q-4 18 1 25 Q3 15 2 11 M0 20 Q-6 10 -14 11 Q-13 19 0 20 M1 20 Q7 11 16 12 Q12 20 1 20" fill="'+url('leaves')+'"/>';
    return leaves+body;
  }
  function valve(x,y,open,turn=''){
    if(open === null) return '<g transform="translate('+x+' '+y+')"><path d="M-3 -11 H3 L5 -9 V-6 L3 -4 V4 L5 6 V9 L3 11 H-3 L-5 9 V6 L-3 4 V-4 L-5 -6 V-9Z" fill="#475863" stroke="#95a9b1" stroke-width=".65"/><path d="M-3.4 -2.9 Q-3.4 -5.9 0 -5.9 Q3.5 -5.9 3.5 -2.6 Q3.5 -.5 .9 .8 Q0 1.4 0 2.9 M0 4.9 V5.5" fill="none" stroke="#e8f1f4" stroke-width="1.6" stroke-linecap="round"/></g>';
    return '<g transform="translate('+x+' '+y+')"><path d="M-3 -12 H3 L5 -10 V-7 L3 -5 V5 L5 7 V10 L3 12 H-3 L-5 10 V7 L-3 5 V-5 L-5 -7 V-10Z" fill="'+url('brass')+'" stroke="#8d713d" stroke-width=".55"/><path d="M-5 -9.2H5 M-5 9H5" stroke="#f7d089" stroke-width=".8"/><g transform="rotate('+(open?0:90)+')">'+turn+'<path d="M-2.1 2 V-12 Q-2 -15.5 1 -15 Q3 -15 3 -12 L2.3 2Z" fill="'+url('handle')+'" stroke="#623318" stroke-width=".55"/><path d="M-.6 -12V-3" stroke="#ffd0a1" stroke-width=".75"/><path d="M-1.7 -1 0 -2.2 1.8 -1.2V1L0 2 -1.7 1Z" fill="#d2c6a1" stroke="#5c5646" stroke-width=".65"/></g></g>';
  }
  const threadColors=['#58d8d0','#ea9ded','#8fbbff','#deb37d'];
  const threads=[['M0 31 C71 31 101 8 145 11 S212 22 246 36','web'],['M5 58 C80 57 123 30 160 28 S215 24 247 36','network'],['M500 31 C435 31 391 9 353 11 S292 25 253 36','instagram'],['M494 58 C416 57 383 31 344 28 S283 28 253 36','messengers']].map(([d,key],i)=>'<g data-hydro-feed="'+key+'"><path d="'+d+'" fill="none" stroke="'+threadColors[i]+'" stroke-width="3.3" opacity=".065"/><path d="'+d+'" fill="none" stroke="'+threadColors[i]+'" stroke-width=".9" opacity=".72"/></g>').join('');
  const floor=Array.from({length:9},(_,i)=>'<path d="M'+(170+i*21)+' 192 L'+(104+i*37)+' 233" />').join('')+Array.from({length:5},(_,i)=>'<path d="M'+(160-i*11)+' '+(192+i*8)+' H'+(340+i*11)+'" />').join('');
  const bubbles=Array.from({length:11},(_,i)=>{
    const x=213+(i*23%73),dy= Math.max(0,173-surfaceY),r=[1.25,1.8,.95][i%3],dur=(2.7+(i%4)*.34).toFixed(2)+'s',begin='-'+(i*.59).toFixed(2)+'s';
    return '<circle cx="'+x+'" cy="'+(reduced?(172-(i*11%Math.max(1,dy))):174)+'" r="'+r+'" fill="'+theme[0]+'" opacity=".72">'+(reduced?'':'<animate attributeName="cy" from="174" to="'+(surfaceY+2)+'" dur="'+dur+'" begin="'+begin+'" repeatCount="indefinite"/><animate attributeName="opacity" values="0;.8;.65;0" keyTimes="0;.2;.84;1" dur="'+dur+'" begin="'+begin+'" repeatCount="indefinite"/>')+'</circle>';
  }).join('');
  let network='',petals='';
  const ports=[];
  const previousValves=host._glValveStates || new Map();
  const nextValves=new Map();
  flowers.forEach((item,i)=>{
    const x=colX(i),y=rowY(i), valveY=y+21,flowerY=y+61,open=typeof item.online==='boolean' && typeof item.held==='boolean' ? item.online && !item.held : null;
    const branch='M250 '+y+' C250 '+(y+5)+' '+x+' '+(y-11)+' '+x+' '+(valveY-1)+' V'+(flowerY-20);
    const full='M250 216 V'+y+branch.replace('M250 '+y,'');
    network+='<path d="'+branch+'" fill="none" stroke="'+(open?'#153a47':'#1a2930')+'" stroke-width="4.2"/><path d="'+branch+'" fill="none" stroke="'+(open?'#659da5':'#516067')+'" stroke-width="1.4"/><path data-hydro-pipe="'+esc(item.name)+'" d="'+full+'" fill="none" stroke="transparent" stroke-width="1"/>';
    if(open&&!reduced&&!live){const dur=(3.6+(i%3)*.32)+'s';network+='<ellipse rx="2.7" ry="1.05" fill="#b5eceb" opacity=".9"><animateMotion path="'+full+'" rotate="auto" dur="'+dur+'" begin="-'+(i*.61)+'s" repeatCount="indefinite"/></ellipse>'}
    const oldOpen=previousValves.get(item.name);
    const turn=typeof oldOpen==='boolean' && typeof open==='boolean' && oldOpen!==open && !reduced ? '<animateTransform attributeName="transform" type="rotate" from="'+(oldOpen?0:90)+'" to="'+(open?0:90)+'" begin="0s" dur=".26s" fill="freeze"/>' : '';
    network+=valve(x,valveY,open,turn); nextValves.set(item.name,open);
    petals+='<g opacity="'+(item.online===true?1:item.online===false?.45:.72)+'" transform="translate('+x+' '+flowerY+') scale(.9)">'+flowerDrawing(i,item.virtual)+'</g>';
    ports.push({name:item.name,x,y,valveY,flowerY,item,open});
  });
  host._glValveStates=nextValves;
  host.innerHTML='<style>'+renderHydro.css+'</style><div class="gh-plate" style="aspect-ratio:500/'+height+'"><svg class="gh-art" viewBox="0 0 500 '+height+'" preserveAspectRatio="none" aria-hidden="true"><defs>'+defs+'<clipPath id="'+id('inside')+'"><path d="'+tankShell+'"/></clipPath></defs><ellipse cx="250" cy="134" rx="159" ry="112" fill="'+url('aura')+'"/><g fill="none" stroke="#91cada" opacity=".1" stroke-width=".6">'+floor+'</g>'+threads+'<g data-inlet="" transform="translate(250 36)"><path d="M-7 -2 Q0 -4.8 7 -2 V3 Q0 7 -7 3Z" fill="'+url('chrome')+'"/><ellipse rx="7" ry="2.4" cy="-2" fill="#273d4b" stroke="#a6c7d2" stroke-width=".7"/></g><g clip-path="url(#'+id('inside')+')"><path d="'+tankShell+'" fill="#0f2432"/><path d="'+fluidWall+'" fill="'+url('liquid')+'" opacity="'+(f?1:0)+'"/><path d="'+fluidWall+'" fill="'+url('depth')+'" opacity="'+(f?1:0)+'"/><g opacity="'+(f?1:0)+'">'+bubbles+'<path d="'+wave(0)+'" fill="'+url('surface')+'" stroke="'+theme[0]+'" stroke-width=".75">'+(reduced?'':'<animate attributeName="d" values="'+[wave(0),wave(1.7),wave(0),wave(-1.7),wave(0)].join(';')+'" dur="5s" repeatCount="indefinite"/>')+'</path></g></g><path d="'+tankShell+'" fill="'+url('glass')+'" stroke="#9fc4d2" stroke-width="1.4"/><path d="M204 64 Q209 67 214 66 L212 177 Q207 180 204 176Z" fill="#f5ffff" opacity=".11"/><path d="M290 68V168 M208 72V101" stroke="#e1fbff" opacity=".67" stroke-width="1.4" stroke-linecap="round"/><path d="M198 59 C198 46 302 46 302 59 L302 64 C302 77 198 77 198 64Z" fill="'+url('chrome')+'"/><ellipse cx="250" cy="59" rx="52" ry="10" fill="'+url('rim')+'" stroke="#d5edf4" stroke-width=".85"/><ellipse cx="250" cy="59" rx="46" ry="6.4" fill="#0e2230" stroke="#a3bac8" stroke-width=".7"/><path class="gh-inlet-stream" d="M248.4 40 Q246 69 247.9 '+surfaceY+' L252 '+surfaceY+' Q250.7 73 251.5 40Z" fill="'+theme[1]+'" opacity=".77"/><path class="gh-inlet-stream" d="M250 42 Q249 53 249.7 '+surfaceY+'" fill="none" stroke="'+theme[0]+'" stroke-opacity=".62" stroke-width="1.2"/><path d="M198 174 C198 190 302 190 302 174 V182 C302 199 198 199 198 182Z" fill="'+url('chrome')+'" stroke="#8fabb4" stroke-width=".8"/><ellipse cx="250" cy="199" rx="77" ry="17" fill="'+url('under')+'"/><path d="M178 196 L203 185 Q251 199 298 185 L322 196 322 202 301 210 199 210 178 202Z" fill="'+url('pedestal')+'" stroke="#47616f"/><path d="M178 196 200 204 H300 L322 196" fill="none" stroke="#92bcc6" stroke-width=".9"/><path d="M189 203 200 207 H300 L312 203" fill="none" stroke="'+theme[1]+'" stroke-width="1.5"/><path d="M244 211H256V215L253 218H247L244 215Z" fill="'+url('chrome')+'"/><path d="M250 216 V'+(258+(rows-1)*138)+'" stroke="#213b47" stroke-width="5" fill="none"/><path d="M250 216 V'+(258+(rows-1)*138)+'" stroke="#8bbbc2" stroke-width="1.7" fill="none"/>'+network+petals+'</svg></div>';
  const plate=host.querySelector('.gh-plate');
  function addButton(cls,label,x,y,w,h,fn){
    const b=document.createElement('button');b.type='button';b.className=cls;b.setAttribute('aria-label',label);b.style.left=(x/5)+'%';b.style.top=(100*y/height)+'%';b.style.width=w+'%';b.style.height=(100*h/height)+'%';b.onclick=fn;plate.append(b);return b;
  }
  const tank=addButton('gh-hit gh-tank','جزئیات مخزن لید',250,123,22,144,()=>actions.onTank());tank.dataset.tank='';
  const readout=(x,y,number,label,align)=>{
    const node=document.createElement('div');node.className='gh-read '+align;node.style.left=x+'%';node.style.top=(100*y/height)+'%';
    const value=document.createElement('strong');value.textContent=number === null ? '—' : String(number);const caption=document.createElement('span');caption.textContent=label;node.append(value,caption);plate.append(node);
  };
  readout(16,108,count,state.tankLabel || 'لید جدید','gh-new');readout(84,108,waiting,'بدون مسئول','gh-waiting');
  ports.forEach(({item,name,x,valveY,flowerY,open})=>{
    const presence=item.presenceLabel || (item.online===true ? (item.virtual?'ایجنت فعال':'حاضر') : item.online===false ? 'خارج از شیفت' : 'حضور نامشخص');
    const valveLabel=open===null?'شیر نامشخص':open?'شیر باز':(live?item.manualHeld:item.held)?'توقف دستی':'شیر بسته';
    const assigned=quantity(item.assigned);
    const stockLabel=assigned===null?'تعداد نامشخص':assigned+' لید';
    const valveAllowed=open!==null && item.online===true && typeof actions.onValve==='function' && (!live || (actions.canToggleValves===true && item.canToggle!==false));
    const v=addButton('gh-hit gh-valve','دریافت لید برای '+name+'؛ '+valveLabel,x,valveY,18,43,valveAllowed?()=>actions.onValve(name,item.id):null);
    v.dataset.valve=name;v.disabled=!valveAllowed;
    if(open!==null)v.setAttribute('aria-pressed',String(open));
    const b=addButton('gh-hit gh-flower',name+'؛ '+(item.virtual?'ایجنت':'کال‌سنتر')+'؛ '+presence+'؛ '+valveLabel+'؛ '+stockLabel,x,flowerY+23,24.5,86,()=>actions.onFlower(name,item.id));
    b.dataset.flower=name;
    const txt=document.createElement('span');txt.className='gh-caption';
    const label=document.createElement('b');label.textContent=name;txt.append(label);
    const meta=document.createElement('small');
    meta.textContent=live ? presence+' · '+stockLabel : (!item.online?'غایب':item.held?'توقف دستی':item.virtual?'ایجنت':'حاضر')+' · '+stockLabel;
    txt.append(meta);
    if(live){const flag=document.createElement('small');flag.className='gh-valve-state';flag.textContent=valveLabel;txt.append(flag);}
    b.append(txt);
  });
  host.hydroPulse=name=>{
    if(reduced)return;
    const detail=ports.find(p=>p.name===name);
    const path=[...host.querySelectorAll('[data-hydro-pipe]')].find(p=>p.dataset.hydroPipe===name);
    if(!detail?.open||!path)return;
    const dot=document.createElementNS(ns,'circle');dot.setAttribute('r','2.8');dot.setAttribute('fill','#fff1c4');
    const motion=document.createElementNS(ns,'animateMotion');
    motion.setAttribute('path',path.getAttribute('d'));motion.setAttribute('dur','1s');motion.setAttribute('begin','indefinite');dot.append(motion);host.querySelector('.gh-art').append(dot);
    motion.addEventListener('endEvent',()=>dot.remove(),{once:true});motion.beginElement?.();
  };
}
renderHydro.css=`
.gl-hydro{position:relative;min-width:0;color:#d8e9ee;container-type:inline-size}
.gl-hydro .gh-plate{width:100%;position:relative;direction:ltr;overflow:visible}
.gl-hydro .gh-art{display:block;width:100%;height:100%;position:absolute;inset:0;pointer-events:none}
.gl-hydro .gh-plate button.gh-hit{position:absolute;transform:translate(-50%,-50%);margin:0;min-width:0;min-height:0;max-width:none;border:0;border-radius:6px;background:none;color:inherit;box-shadow:none;padding:0;font:inherit;cursor:pointer;appearance:none}
.gl-hydro .gh-plate button.gh-hit:focus-visible{outline:2px solid #e8c88f;outline-offset:0}
.gl-hydro .gh-plate button.gh-hit:hover:not(:disabled){background:linear-gradient(transparent,rgba(125,193,199,.035));color:#fff}
.gl-hydro button.gh-hit:disabled{cursor:default}
.gl-hydro .gh-caption{position:absolute;bottom:0;left:0;right:0;display:grid;justify-items:center;line-height:1.48;direction:rtl;white-space:nowrap}
.gl-hydro .gh-caption b{font-size:clamp(12px,3.1cqw,16px);font-weight:600;color:#deecee}
.gl-hydro .gh-caption small{font-size:clamp(10px,2.45cqw,13px);color:#9eb5c1}
.gl-hydro .gh-read{position:absolute;transform:translate(-50%,-15%);display:grid;justify-items:center;line-height:1.4;direction:rtl;pointer-events:none}
.gl-hydro .gh-read strong{font:400 clamp(20px,5.4cqw,32px)/1.15 system-ui,sans-serif;font-variant-numeric:tabular-nums;letter-spacing:-.05em;color:#ebf9fc}
.gl-hydro .gh-read span{font-size:clamp(11px,2.65cqw,14px);color:#a7becb;white-space:nowrap}
.gl-hydro .gh-waiting strong{color:#f5d3a4}
.gl-hydro[data-hydro-mode="live"] .gh-inlet-stream,.gl-hydro[data-count-known="false"] .gh-inlet-stream{display:none}
.gl-hydro[data-hydro-mode="live"] .gh-caption{transform:translateY(8px);line-height:1.16}
.gl-hydro .gh-caption .gh-valve-state{color:#9babb2}
@media (prefers-reduced-motion:reduce){.gl-hydro .gh-plate *, .gl-hydro .gh-plate *::before,.gl-hydro .gh-plate *::after{animation:none!important;transition:none!important;scroll-behavior:auto!important}}
`;

