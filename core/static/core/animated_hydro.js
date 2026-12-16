function renderHydro(host, state, actions) {
  const ns = 'http://www.w3.org/2000/svg';
  const flowers = state.flowers || [];
  const live = state.live === true || state.mode === 'live';
  const quantity = value => typeof value === 'number' && Number.isFinite(value) && value >= 0 ? Math.floor(value) : null;
  const count = quantity(state.newCount);
  const waiting = quantity(state.unassigned);
  const width = Math.max(250, Math.round(host.clientWidth || 600));
  const center = width / 2;
  const vesselScale = width < 355 ? .68 : width < 495 ? .76 : .88;
  const vesselX = center - 250 * vesselScale;
  const vesselY = 5 - 30 * vesselScale;
  const outlet = vesselY + 216 * vesselScale;
  const pumpEnd = vesselY + 269 * vesselScale;
  const pumpOn = state.pumpPresent === true;
  const pumpText = pumpOn ? 'حاضر · روشن' : state.pumpPresent === false ? 'خارج از شیفت · خاموش' : 'حضور نامشخص';
  const showWaits = flowers.some(flower => flower.firstWait);
  const laneWidth = showWaits ? 122 : width < 570 ? 89 : 72;
  const capacity = Math.min(10, Math.max(2, Math.floor((width - 18) / laneWidth)));
  const rows = Math.ceil(flowers.length / capacity);
  const columns = rows ? Math.ceil(flowers.length / rows) : 1;
  const rowHeight = showWaits ? 192 : 136;
  const railOffset = rowHeight - 16;
  const firstRail = pumpEnd + 12;
  const height = Math.ceil(firstRail + (rows ? rows * rowHeight + 10 : 37));
  const motionMedia = window.matchMedia('(prefers-reduced-motion: reduce)');
  const reduced = motionMedia.matches;
  const previous = host._hydroFrame;
  const frame = { state, actions, count, columns, manualPause: previous?.manualPause ?? false };
  frame.key = JSON.stringify([live, count, waiting, state.tankLabel, state.pumpPresent, flowers, width, reduced,
    Boolean(actions.canToggleValves), typeof actions.onValve === 'function']);
  host._hydroFrame = frame;
  const wasLive = previous?.state.live === true || previous?.state.mode === 'live';
  function stamp(value) {
    const milliseconds = Date.parse(value);
    if (!Number.isFinite(milliseconds)) return null;
    const fraction = /\.(\d+)/.exec(value)?.[1] || '';
    return milliseconds * 1000 + Number(fraction.padEnd(6, '0').slice(3, 6));
  }
  const intakeTime = stamp(state.lastIntake);
  const priorTime = wasLive ? previous.intakeWatermark : null;
  frame.intakeWatermark = Math.max(priorTime ?? 0, intakeTime ?? 0) || null;
  const received = live && wasLive && (Object.hasOwn(state, 'lastIntake')
    ? intakeTime !== null && intakeTime > (priorTime ?? 0)
    : count !== null && previous.count !== null && count > previous.count);

  // The latest item can leave a flower's new queue. Keep the high-water mark so its
  // reappearance does not replay an assignment. First sight of a new flower is a baseline.
  const gained = new Set();
  frame.assignmentWatermarks = new Map();
  const previousFlowers = new Map((previous?.state.flowers || []).map(item => [item.id ?? item.name, item]));
  for (const item of flowers) {
    const key = item.id ?? item.name, before = previousFlowers.get(key);
    const prior = wasLive ? previous.assignmentWatermarks.get(key) : null;
    const latest = stamp(item.lastAssignment);
    frame.assignmentWatermarks.set(key, Math.max(prior ?? 0, latest ?? 0) || null);
    if (!before || !live || !wasLive) continue;
    const assigned = quantity(item.assigned), earlier = quantity(before.assigned);
    const advanced = Object.hasOwn(item, 'lastAssignment')
      ? latest !== null && latest > (prior ?? 0)
      : earlier !== null && assigned !== null && assigned > earlier;
    if (advanced) gained.add(key);
  }
  if (previous?.key === frame.key) {
    if (received) host.hydroCueIntake?.();
    return; // Poll timestamps alone must not restart the machinery.
  }
  if (!previous) {
    const redraw = () => {
      if (!host.isConnected) return;
      const latest = host._hydroFrame;
      renderHydro(host, latest.state, latest.actions);
    };
    motionMedia.addEventListener('change', redraw);
    const resize = new ResizeObserver(redraw);
    resize.observe(host);
    window.addEventListener('pagehide', event => {
      if (event.persisted) return;
      resize.disconnect();
      motionMedia.removeEventListener('change', redraw);
    }, { once: true });
  }
  const focused = host.getRootNode().activeElement;
  const focusLabel = host.contains(focused) ? focused?.getAttribute('data-focus-key') : null;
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
  // An unbounded queue has no fixed capacity. Its displayed level always rises with its count.
  const f = count ? count / (count + 30) : 0;
  const surfaceY=176-104*f, left=202,right=298;
  const wave = bend=>'M'+left+' '+surfaceY+' C218 '+(surfaceY-7+bend)+' 276 '+(surfaceY-8-bend)+' '+right+' '+surfaceY+' C281 '+(surfaceY+9+bend)+' 221 '+(surfaceY+9-bend)+' '+left+' '+surfaceY+' Z';
  const fluidWall='M202 '+surfaceY+' C220 '+(surfaceY+9)+' 283 '+(surfaceY+9)+' 298 '+surfaceY+' V179 Q250 197 202 179Z';
  const pitch = Math.min(135, (width - 18) / columns);
  const colX = i => {
    const inRow = Math.min(columns, flowers.length - columns * Math.floor(i / columns));
    return center + ((inRow - 1) / 2 - i % columns) * pitch;
  };
  const rowY = i => firstRail + rowHeight * Math.floor(i / columns);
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
    return '<g transform="translate('+x+' '+y+')"><path d="M-3 -12 H3 L5 -10 V-7 L3 -5 V5 L5 7 V10 L3 12 H-3 L-5 10 V7 L-3 5 V-5 L-5 -7 V-10Z" fill="'+url('brass')+'" stroke="#8d713d" stroke-width=".55"/><path d="M-5 -9.2H5 M-5 9H5" stroke="#f7d089" stroke-width=".8"/><g transform="rotate('+(open===null?-42:open?0:90)+')">'+turn+'<path d="M-2.1 2 V-12 Q-2 -15.5 1 -15 Q3 -15 3 -12 L2.3 2Z" fill="'+(open===null?url('chrome'):url('handle'))+'" stroke="#623318" stroke-width=".55"/><path d="M-.6 -12V-3" stroke="#ffd0a1" stroke-width=".75"/><path d="M-1.7 -1 0 -2.2 1.8 -1.2V1L0 2 -1.7 1Z" fill="#d2c6a1" stroke="#5c5646" stroke-width=".65"/></g></g>';
  }
  const floor=Array.from({length:9},(_,i)=>'<path d="M'+(170+i*21)+' 192 L'+(104+i*37)+' 233" />').join('')+Array.from({length:5},(_,i)=>'<path d="M'+(160-i*11)+' '+(192+i*8)+' H'+(340+i*11)+'" />').join('');
  const bubbles = f === 0 ? '' : Array.from({length: 9}, (_, i) => {
    const x = 213 + i * 23 % 73;
    const start = 179, end = Math.min(start, surfaceY + 2);
    const radius = [1.15, 1.6, .85][i % 3];
    const duration = (3.8 + Math.floor(i / 3) * .45) + 's';
    const begin = '-' + (Math.floor(i / 3) * 1.32 + (i % 3) * .16).toFixed(2) + 's';
    if (reduced) return `<circle cx="${x}" cy="${end + (start - end) * i / 9}" r="${radius}" fill="${theme[0]}" opacity=".55"/>`;
    return `<circle cx="${x}" cy="${start}" r="${radius}" fill="${theme[0]}" opacity="0">
      <animate attributeName="cx" values="${x};${x + 1.4};${x - 1};${x}" dur="${duration}" begin="${begin}" repeatCount="indefinite"/>
      <animate attributeName="cy" values="${start};${end};${end}" keyTimes="0;.68;1" dur="${duration}" begin="${begin}" repeatCount="indefinite"/>
      <animate attributeName="opacity" values="0;.8;.64;0;0" keyTimes="0;.13;.55;.68;1" dur="${duration}" begin="${begin}" repeatCount="indefinite"/>
    </circle>`;
  }).join('');
  const blades = Array.from({length: 7}, (_, i) =>
    `<path transform="rotate(${i * 360 / 7})" d="M1 -2 C-3 -2 -7 -5 -7 -10 Q-3 -13 1 -12 Q-2 -8 3 -4Z" fill="${url('chrome')}" stroke="#9fd4da" stroke-width=".45"/>`
  ).join('');
  const lamp = pumpOn ? '#8bf1c7' : '#88959f';
  const pump = `<g class="gh-pump" data-circulating="${pumpOn}" data-presence="${state.pumpPresent == null ? 'unknown' : pumpOn ? 'present' : 'absent'}">
    <title>پمپ توزیع · آقای نادری · ${pumpText}</title>
    <g class="gh-pump-case">
      <path d="M246 216 H254 V228 H246Z M246 256 H254 V269 H246Z" fill="${url('chrome')}" stroke="#6a909c" stroke-width=".8"/>
      <path d="M242 221h16v4h-16z M242 260h16v4h-16z" fill="${url('brass')}" stroke="#b5a079" stroke-width=".7"/>
      <g transform="translate(250 243)">
        <path d="M-21 -10 -12 -19H11L21 -9V10L12 18H-11L-21 10Z" fill="${url('pedestal')}" stroke="#a1b5b9" stroke-width="1"/>
        <circle r="17.2" fill="${url('chrome')}" stroke="#c4d0d1" stroke-width=".7"/>
        <circle r="14.4" fill="#102632" stroke="${lamp}" stroke-width="1.2"/>
        <g class="gh-impeller">${blades}</g>
        <circle r="3.3" fill="${url('brass')}" stroke="#f0dfba" stroke-width=".5"/>
        <path d="M-11 -6 Q-8 -13 2 -13" fill="none" stroke="#d3f6f3" stroke-width="1" opacity=".8"/>
        <path d="M-18 -7h2m16 -9v2m15 19h2m-17 8v2" stroke="#ddd4c6" stroke-width="1.25" stroke-linecap="round"/>
      </g>
    </g>
    <g transform="translate(278 234)">
      <circle r="2.5" fill="${lamp}"/>
      <text x="8" y="3" direction="rtl" text-anchor="end" fill="#e4f0ef" font-size="16">آقای نادری</text>
      <text x="8" y="20" direction="rtl" text-anchor="end" fill="${lamp}" font-size="14">${pumpText}</text>
    </g>
  </g>`;
  const rim = url('chrome');
  const grading = Array.from({length: 13}, (_, i) => {
    const y = 82 + i * 7;
    return `<path d="M291 ${y} h-${i % 3 === 0 ? 10 : 5}"/>`;
  }).join('');
  const water = f ? `
    <path d="${fluidWall}" fill="${url('liquid')}"/>
    <path d="${fluidWall}" fill="${url('depth')}"/>
    <clipPath id="${id('water-wall')}"><path d="${fluidWall}"/></clipPath>
    <g clip-path="${url('water-wall')}" fill="none">
      <path d="M186 172 Q218 185 237 148 T303 113 M198 185 Q220 183 250 150 T302 126" stroke="${theme[0]}" stroke-width="1" opacity=".16"/>
      <path d="M203 177 C221 184 284 188 296 172" stroke="${theme[1]}" stroke-width="1.5" opacity=".45"/>
    </g>${bubbles}
    <path d="${wave(0)}" fill="${url('surface')}" stroke="${theme[0]}" stroke-width=".9">
      ${reduced ? '' : `<animate attributeName="d" values="${[wave(0),wave(1.8),wave(0),wave(-1.8),wave(0)].join(';')}" dur="5s" repeatCount="indefinite"/>`}
    </path>` : '';
  const vessel = `<g transform="translate(${vesselX} ${vesselY}) scale(${vesselScale})">
    <ellipse cx="250" cy="135" rx="178" ry="106" fill="${url('aura')}"/>
    <g fill="none" stroke="#6e94a9" opacity=".12" stroke-width=".65">${floor}</g>
    <ellipse cx="250" cy="196" rx="100" ry="18" fill="${url('under')}"/>
    <path d="M166 192 L206 183 291 183 334 192 334 197 298 209 202 209 166 197Z" fill="${url('pedestal')}" stroke="#688591"/>
    <path d="M167 192 L202 201 298 201 333 192 M177 198 L203 205 297 205 323 198" fill="none" stroke="#6d9dab" stroke-width=".9"/>
    <path d="M207 205.5 H293" stroke="${theme[1]}" stroke-width="1.4"/>
    <path d="M244 209 H256 V214 L253 218 H247 L244 214Z" fill="${rim}" stroke="#7da7b4" stroke-width=".7"/>
    <path d="M192 69 V171 Q192 186 209 190 M307 68 V171 Q307 186 291 190" fill="none" stroke="#2c404c" stroke-width="4.6"/>
    <path d="M191 75 V169 M308 75 V168" stroke="#b9a77f" stroke-width="1.3"/>
    <g data-inlet="" transform="translate(250 36)">
      <path d="M-12 -3 Q0 -6 12 -3 V0 L5 4 V7 Q0 10 -5 7 V4 L-12 0Z" fill="${rim}" stroke="#90a6ac" stroke-width=".7"/>
      <ellipse rx="11.5" ry="2.5" cy="-3" fill="#1c3641" stroke="#d7e5e5" stroke-width=".8"/>
      <path d="M-5 6.5Q0 8.6 5 6.5" fill="none" stroke="${theme[1]}" stroke-width="1.3"/>
    </g>
    <g clip-path="${url('inside')}">
      <path d="${tankShell}" fill="#112331"/>
      ${water}
      <path d="M203 62 L219 65 213 178 203 177Z M222 64 L225 64 219 178 215 179Z" fill="#d5f6ff" opacity=".13"/>
    </g>
    <path d="${tankShell}" fill="${url('glass')}" stroke="#c8eaf2" stroke-width="1.5"/>
    <path d="M204 70 V153 M210 71 V93 M294 71 V149" fill="none" stroke="#e5fbff" stroke-opacity=".74" stroke-width="1.15" stroke-linecap="round"/>
    <g fill="none" stroke="#e1faff" stroke-opacity=".72" stroke-width=".8">${grading}</g>
    <path d="M195 57 C195 44 305 44 305 57 V64 C305 78 195 78 195 64Z" fill="${rim}" stroke="#859ea7" stroke-width=".8"/>
    <ellipse cx="250" cy="57" rx="55" ry="11" fill="${url('rim')}" stroke="#e3f8fa" stroke-width=".85"/>
    <ellipse cx="250" cy="57" rx="48" ry="6.8" fill="#102632" stroke="#a5c9d0" stroke-width="1"/>
    <path d="M196 63 C202 75 296 75 304 63" fill="none" stroke="#aab49d" stroke-width=".85"/>
    <path d="M196 65 l5 5 3 0 -1 -6Z M296 64 l5 -1 3 0 -5 7 -3 0Z" fill="${url('brass')}" stroke="#e6cd94" stroke-width=".55"/>
    <g class="gh-inlet-stream">
      <path d="M248 43 Q248.8 61 247.1 ${surfaceY} Q249.9 ${surfaceY+2.7} 252.6 ${surfaceY} Q250.2 66 252 43Z" fill="${theme[1]}" opacity=".78"/>
      <path d="M249.7 43 Q249.2 62 250 ${surfaceY}" fill="none" stroke="${theme[0]}" stroke-width=".95"/>
      <ellipse cx="250" cy="${surfaceY}" rx="11" ry="1.75" fill="none" stroke="${theme[0]}" stroke-width=".75"/>
    </g>
    <path d="M197 174 C197 191 303 191 303 174 V183 C303 198 197 198 197 183Z" fill="${rim}" stroke="#859ca8" stroke-width=".8"/>
    <path d="M199 181 C207 193 291 193 301 181" fill="none" stroke="#d9c59a" stroke-width=".9"/>
    ${pump}
  </g>`;
  const ports = [];
  const pipes = [];
  const blossoms = [];
  const previousValves = host._glValveStates || new Map();
  const nextValves = new Map();
  const collector = center + (columns / 2) * pitch + 2;
  const pipe = (d, edge='#76a8a9') => `<path d="${d}" stroke="#132d35" stroke-width="4" fill="none"/>
    <path d="${d}" stroke="${edge}" stroke-width="1.35" fill="none"/>`;
  if (rows) pipes.push(pipe(`M${center} ${pumpEnd} V${firstRail}`, pumpOn ? '#9fd1c6' : '#65717a'));
  if (rows > 1) {
    const lastRail = firstRail + (rows - 1) * rowHeight;
    pipes.push(pipe(`M${center} ${firstRail} H${collector - 5} Q${collector} ${firstRail} ${collector} ${firstRail+5} V${lastRail-5} Q${collector} ${lastRail} ${collector-5} ${lastRail}`, '#65828b'));
  }
  flowers.forEach((item, i) => {
    const x = colX(i), y = rowY(i);
    const valveY = y + 13, flowerY = y + 42;
    const row = Math.floor(i / columns);
    const open = item.online === false || item.held === true ? false
      : item.online === true && item.held === false ? true : null;
    if (i % columns === 0) {
      const lastIndex = Math.min(flowers.length - 1, i + columns - 1);
      const right = row === 0 ? x : collector - 4;
      pipes.push(pipe(`M${colX(lastIndex)} ${y} H${right}`));
    }
    const branch = `M${x} ${y} V${flowerY - 14}`;
    const supply = row === 0 ? `M${center} ${outlet} V${y}`
      : `M${center} ${outlet} V${firstRail} H${collector-5} Q${collector} ${firstRail} ${collector} ${firstRail+5} V${y-5} Q${collector} ${y} ${collector-5} ${y}`;
    const full = `${supply} H${x} V${flowerY - 20}`;
    pipes.push(pipe(branch, open ? '#9ec5bf' : '#596a71'));
    pipes.push(`<path data-hydro-pipe="${esc(item.name)}" d="${full}" fill="none" stroke="none"/>`);
    if (item.returnCount > 0) {
      pipes.push(`<path d="${full}" fill="none" stroke="#d5a464" stroke-width="1.3" stroke-dasharray="2 4" opacity="${item.online ? '.9' : '.38'}"/>`);
    }
    if (pumpOn && open && !reduced && !live) {
      pipes.push(`<ellipse rx="3.2" ry="1.35" fill="#baf8ef"><animateMotion path="${full}" rotate="auto" dur="${3.6+(i%3)*.32}s" begin="-${i*.61}s" repeatCount="indefinite"/></ellipse>`);
    }
    const oldOpen = previousValves.get(item.name);
    const turn = typeof oldOpen === 'boolean' && typeof open === 'boolean' && oldOpen !== open && !reduced
      ? `<animateTransform attributeName="transform" type="rotate" from="${oldOpen ? 0 : 90}" to="${open ? 0 : 90}" dur=".26s" fill="freeze"/>` : '';
    pipes.push(valve(x, valveY, open, turn));
    nextValves.set(item.name, open);
    const palette = colors[i % colors.length];
    blossoms.push(`<g transform="translate(${x} ${flowerY})" opacity="${item.online === true ? 1 : item.online === false ? .46 : .68}">
      <ellipse cy="16" rx="21" ry="4" fill="${palette[1]}" opacity=".07"/>
      <g transform="scale(.85)">${flowerDrawing(i,item.virtual)}</g>
    </g>`);
    ports.push({name:item.name,x,y,valveY,flowerY,item,open});
  });
  // The lower thread collects each flower row into the common clinic referral line.
  const outletSide = Math.max(3, center - columns * pitch / 2 - 2);
  for (let row = 0; row < rows; row++) {
    const rowPorts = ports.slice(row * columns, (row + 1) * columns);
    const left = rowPorts.at(-1).x, right = rowPorts[0].x;
    const join = rowPorts[0].y + railOffset;
    for (const port of rowPorts) {
      pipes.push(`<path d="M${port.x} ${join - 7} V${join}" fill="none" stroke="#658785" stroke-width="1"/>`);
    }
    const inner = row === rows - 1 ? left : outletSide;
    pipes.push(`<path d="M${right} ${join} H${inner}" fill="none" stroke="#608989" stroke-width="1.1"/>`);
    if (row === rows - 1) {
      if (rows > 1) pipes.push(`<path d="M${outletSide} ${firstRail + railOffset} V${join} H${left}" fill="none" stroke="#608989" stroke-width="1.1"/>`);
      pipes.push(`<path d="M${center} ${join} V${height}" fill="none" stroke="#80aaa6" stroke-width="1.4"/>`);
    }
  }
  host._glValveStates = nextValves;

  const readOffset = Math.min(width * .365, Math.max(138, width * .27));
  const readY = vesselY + 118 * vesselScale;
  const tickStart = Math.min(readOffset - 25, 70);
  const tickEnd = Math.max(tickStart, readOffset - 35);
  const traces = width < 420 ? '' : [-1,1].map(side => {
    const start = center + tickStart * side, end = center + tickEnd * side;
    return `<path d="M${start} ${readY} l${side*5} -5 H${end}" fill="none" stroke="#749794" stroke-width=".8" opacity=".58"/>
       <circle cx="${start}" cy="${readY}" r="1.7" fill="#99bcb6"/>`;
  }).join('');
  host.innerHTML = `<style>${renderHydro.css}</style><div class="gh-plate" style="aspect-ratio:${width}/${height}">
    <svg class="gh-art" viewBox="0 0 ${width} ${height}" aria-hidden="true">
      <defs>${defs}<clipPath id="${id('inside')}"><path d="${tankShell}"/></clipPath></defs>
      ${traces}${vessel}${pipes.join('')}${blossoms.join('')}
    </svg>
  </div>`;
  const plate = host.querySelector('.gh-plate');
  function addButton(cls, label, x, y, w, h, fn) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'gh-hit ' + cls;
    button.setAttribute('aria-label',label);
    button.style.left = (100 * x / width) + '%';
    button.style.top = (100 * y / height) + '%';
    button.style.width = (100 * w / width) + '%';
    button.style.height = (100 * h / height) + '%';
    button.onclick = fn;
    plate.append(button);
    return button;
  }
  const status = document.createElement('span');
  status.className = 'gh-presence-readout';
  status.textContent = 'پمپ توزیع · آقای نادری · ' + pumpText;
  plate.append(status);
  const tank = addButton('gh-tank','جزئیات مخزن لید',center,vesselY + 122 * vesselScale,
    111 * vesselScale,151 * vesselScale,()=>host._hydroFrame.actions.onTank());
  tank.dataset.tank = '';
  tank.dataset.focusKey = 'tank';
  function readout(x, number, label, cls) {
    const node = document.createElement('div');
    node.className = 'gh-read ' + cls;
    node.style.left = (100 * x / width) + '%';
    node.style.top = (100 * readY / height) + '%';
    const value = document.createElement('strong');
    value.textContent = number === null ? '—' : String(number);
    const caption = document.createElement('span');
    caption.textContent = label;
    node.append(value,caption);
    plate.append(node);
  }
  readout(center-readOffset,count,state.tankLabel || 'لید جدید','gh-new');
  readout(center+readOffset,waiting,'بدون مسئول','gh-waiting');
  if (!flowers.length) {
    const empty = document.createElement('p');
    empty.className = 'gh-empty';
    empty.textContent = 'گلی برای نمایش در این محدوده وجود ندارد.';
    plate.append(empty);
  }
  ports.forEach(({item,name,x,valveY,flowerY,open})=>{
    const presence = item.presenceLabel || (item.online === true ? (item.virtual ? 'ایجنت فعال' : 'حاضر') : item.online === false ? 'خارج از شیفت' : 'حضور نامشخص');
    const valveLabel = open === null ? 'شیر نامشخص' : open ? 'شیر باز' : 'شیر بسته';
    const assigned = quantity(item.assigned);
    const stockLabel = assigned === null ? 'تعداد نامشخص' : assigned + ' لید';
    const valveAllowed = open !== null && item.online === true && typeof actions.onValve === 'function' && (!live || (actions.canToggleValves === true && item.canToggle !== false));
    const v = addButton('gh-valve','دریافت لید برای '+name+'؛ '+valveLabel,x,valveY,44,37,
      valveAllowed ? ()=>host._hydroFrame.actions.onValve(name,item.id) : null);
    v.dataset.valve = name;
    v.dataset.focusKey = 'valve:' + String(item.id ?? name);
    v.disabled = !valveAllowed;
    if (open !== null) v.setAttribute('aria-pressed',String(open));
    const b = addButton('gh-flower',name+'؛ '+(item.virtual?'ایجنت':'کال‌سنتر')+'؛ '+presence+'؛ '+valveLabel+'؛ '+stockLabel,
      x,flowerY+(showWaits ? 54 : 29),pitch-3,showWaits ? 130 : 80,()=>host._hydroFrame.actions.onFlower(name,item.id));
    b.dataset.flower = name;
    b.dataset.focusKey = 'flower:' + String(item.id ?? name);
    b.dataset.presence = item.online === true ? 'present' : 'absent';
    b.title = b.getAttribute('aria-label');
    const txt = document.createElement('span');
    txt.className = 'gh-caption';
    const label = document.createElement('b');
    label.textContent = name;
    const stock = document.createElement('small');
    stock.textContent = stockLabel;
    const status = document.createElement('small');
    status.className = 'gh-valve-state';
    status.textContent = presence + ' · ' + valveLabel;
    txt.append(label,stock,status);
    if (item.firstWait) {
      const wait = item.firstWait;
      const metrics = [wait.count + ' منتظر تماس اول'];
      if (wait.oldestMinutes !== null) {
        const hours = Math.floor(wait.oldestMinutes / 60);
        metrics.push('قدیمی‌ترین: ' + (hours ? hours + ' ساعت' : 'کمتر از ۱ ساعت'));
      }
      for (const text of metrics) {
        const line = document.createElement('small');
        line.className = 'gh-first-wait';
        line.textContent = text;
        txt.append(line);
      }
      b.title += '؛ ' + metrics.join('؛ ');
      b.setAttribute('aria-label', b.title);
    }
    if (item.returnCount > 0) {
      const returned = document.createElement('small');
      returned.className = 'gh-return-count';
      returned.textContent = item.returnCount + ' برگشتی' + (item.online ? '' : ' · منتظر حضور');
      txt.append(returned);
    }
    b.append(txt);
  });

  if (focusLabel) {
    Array.from(plate.querySelectorAll('button[data-focus-key]'))
      .find(button => button.dataset.focusKey === focusLabel && !button.disabled)?.focus({preventScroll:true});
  }
  const svg = plate.querySelector('.gh-art');
  function canAnimate() {
    return !host._hydroFrame.manualPause && !reduced && !document.hidden;
  }
  host.hydroSetPaused = paused => {
    host._hydroFrame.manualPause = Boolean(paused);
    const stopped = !canAnimate();
    host.dataset.motionPaused = String(stopped);
    if (stopped) {
      svg.pauseAnimations?.();
      clearTimeout(host._glCueTimer);
      host.classList.remove('gh-receiving');
      svg.querySelectorAll('.gh-packet').forEach(node => node.remove());
    } else {
      svg.unpauseAnimations?.();
    }
  };
  function sendDrop(path, arrivalX, arrivalY) {
    if (!canAnimate()) return;
    const drop = document.createElementNS(ns, 'g');
    drop.classList.add('gh-packet');
    drop.innerHTML = `<ellipse rx="5.2" ry="3.4" fill="#70e2ff" opacity=".24"/>
      <ellipse rx="2.7" ry="1.65" fill="#d6fbff"/><circle cx=".85" cy="-.35" r=".65" fill="white"/>`;
    const motion = document.createElementNS(ns, 'animateMotion');
    motion.setAttribute('path', path);
    motion.setAttribute('rotate', 'auto');
    motion.setAttribute('dur', '1.4s');
    motion.setAttribute('begin', 'indefinite');
    drop.append(motion);
    svg.append(drop);
    motion.addEventListener('endEvent', () => {
      drop.remove();
      if (!canAnimate()) return;
      const glow = document.createElementNS(ns, 'ellipse');
      glow.classList.add('gh-packet');
      glow.setAttribute('cx', arrivalX);
      glow.setAttribute('cy', arrivalY);
      glow.setAttribute('rx', '13');
      glow.setAttribute('ry', '4.5');
      glow.setAttribute('fill', theme[0]);
      glow.setAttribute('opacity', '0');
      svg.append(glow);
      const flash = glow.animate([{opacity: .62}, {opacity: 0}], {duration: 480, easing: 'ease-out'});
      flash.onfinish = () => glow.remove();
    }, {once:true});
    motion.beginElement();
  }
  host.hydroPulse = (name, kind) => {
    const index = ports.findIndex(port => port.name === name && (kind === 'return' ? port.item.online === true : port.open === true));
    if (index < 0 || (kind !== 'return' && !pumpOn)) return;
    sendDrop(svg.querySelectorAll('[data-hydro-pipe]')[index].getAttribute('d'),
      ports[index].x, ports[index].flowerY - 20);
  };
  host.hydroSetPaused(frame.manualPause);
  host.hydroIntake = () => {
    if (!canAnimate()) return;
    host.classList.add('gh-receiving');
    clearTimeout(host._glPourTimeout);
    host._glPourTimeout = setTimeout(() => host.classList.remove('gh-receiving'), 1800);
    sendDrop(`M${center} ${vesselY + 38 * vesselScale} V${vesselY + surfaceY * vesselScale}`, center, vesselY + surfaceY * vesselScale);
  };
  host.hydroCueIntake = () => {
    if (!canAnimate()) return;
    clearTimeout(host._glCueTimer);
    const delay = host._hydroFrame.actions.intakeDelayMs || 0;
    if (delay > 0) {
      host._glCueTimer = setTimeout(() => host.hydroIntake(), delay);
    } else {
      host.hydroIntake();
    }
  };
  if (received) host.hydroCueIntake();
  ports.forEach(({item, open}, index) => {
    if (pumpOn && previous?.state.pumpPresent === true && open === true && gained.has(item.id ?? item.name)) {
      sendDrop(svg.querySelectorAll('[data-hydro-pipe]')[index].getAttribute('d'),
        ports[index].x, ports[index].flowerY - 20);
    }
  });

}
renderHydro.css=`
.gl-hydro .gh-caption .gh-first-wait{color:#dfede9;white-space:normal;line-height:1.4}
.gl-hydro .gh-caption .gh-return-count{color:#f2ca91;font-weight:650}
.gl-hydro{position:relative;min-width:0;color:#d8e9ee;container-type:inline-size}
.gl-hydro .gh-plate{width:100%;position:relative;direction:ltr;overflow:visible}
.gl-hydro .gh-art{display:block;width:100%;height:100%;position:absolute;inset:0;pointer-events:none}
.gl-hydro .gh-plate button.gh-hit{position:absolute;transform:translate(-50%,-50%);margin:0;min-width:0;min-height:0;max-width:none;border:0;border-radius:6px;background:none;color:inherit;box-shadow:none;padding:0;font:inherit;cursor:pointer;appearance:none}
.gl-hydro .gh-plate button.gh-hit:focus-visible{outline:2px solid #e8c88f;outline-offset:0}
.gl-hydro .gh-plate button.gh-hit:hover:not(:disabled){background:linear-gradient(transparent,rgba(125,193,199,.035));color:#fff}
.gl-hydro button.gh-hit:disabled{cursor:default}
.gl-hydro .gh-empty{position:absolute;inset:auto 4px 6px;text-align:center;font-size:12px;color:#a9bebf;direction:rtl}
.gl-hydro .gh-caption{position:absolute;top:33px;left:0;right:0;display:grid;justify-items:center;gap:1px;direction:rtl;text-align:center}
.gl-hydro .gh-caption b{max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:13px;font-weight:700;color:#eaf0ea;line-height:1.4}
.gl-hydro .gh-caption small{color:#a3c5bf;font:inherit;font-size:11px;line-height:1.35;white-space:nowrap;font-variant-numeric:tabular-nums}
.gl-hydro .gh-caption .gh-valve-state{font-size:10px;line-height:1.4;color:#97b9ae;white-space:normal}
.gl-hydro button[data-presence=absent] .gh-caption b{color:#bfc8c8}
.gl-hydro button[data-presence=absent] .gh-caption .gh-valve-state{color:#a0a9b4}
.gl-hydro .gh-read{position:absolute;transform:translate(-50%,-50%);display:grid;justify-items:center;line-height:1.4;direction:rtl;pointer-events:none}
.gl-hydro .gh-read strong{font:550 clamp(27px,5.4cqw,42px)/.98 system-ui,sans-serif;font-variant-numeric:tabular-nums;letter-spacing:-.065em;color:#d5f4f6}
.gl-hydro .gh-read span{font-size:clamp(11px,2.4cqw,13px);margin-top:6px;color:#c1d4d4;white-space:nowrap}
.gl-hydro .gh-waiting strong{color:#efc995}
.gl-hydro[data-hydro-mode="live"] .gh-inlet-stream,.gl-hydro[data-count-known="false"] .gh-inlet-stream{display:none}
.gl-hydro .gh-pump[data-circulating="true"] .gh-impeller{animation:gh-circulate 3.8s linear infinite;transform-box:view-box;transform-origin:0 0}
@keyframes gh-circulate{to{transform:rotate(360deg)}}
.gl-hydro[data-motion-paused="true"] .gh-pump[data-circulating="true"] .gh-impeller{animation-play-state:paused}
.gl-hydro[data-hydro-mode="live"].gh-receiving .gh-inlet-stream{display:block}
.gl-hydro .gh-pump{font-family:inherit}
.gl-hydro .gh-pump[data-circulating="false"] .gh-pump-case{filter:grayscale(1);opacity:.68}
.gl-hydro .gh-presence-readout{position:absolute;inline-size:1px;block-size:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
@media (prefers-reduced-motion:reduce){.gl-hydro .gh-plate *, .gl-hydro .gh-plate *::before,.gl-hydro .gh-plate *::after{animation:none!important;transition:none!important;scroll-behavior:auto!important}}
`;

