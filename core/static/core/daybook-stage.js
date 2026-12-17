/* Schematic miniature skylines, drawn in orthographic projection. No map tiles,
   patient data or third-party artwork. Building shape is independent of KPIs. */
const repeat = (n, fn) => Array.from({length:n}, (_, i)=>fn(i)).join('');
const themes = [
  ['#51efc2','#12a690','#183f55','#a4ffdf'],
  ['#7eccff','#3988ee','#203769','#acf2ff'],
  ['#ffcc7b','#f79258','#663b53','#fff1b1'],
  ['#c5a6ff','#806afa','#392f68','#f6d5ff']
];

export function region(name){
  if(/نیاوران|niavaran/i.test(name)) return 0;
  if(/پونک|punak|pounak/i.test(name)) return 1;
  if(/اصفهان|esfahan|isfahan/i.test(name)) return 2;
  return 3;
}

function horizon(kind,accent){
  const blocks=repeat(27,i=>{
    const height=7+(i*19+kind*7)%29, x=i*10;
    return `<path d="M${x} 104v-${height}h8v${height}Z" fill="#162f47"/>
      <path d="M${x+2} ${108-height}h4" stroke="${accent}" stroke-opacity=".44"/>`;
  });
  const mountains=`<path d="M0 104V76L30 51L42 56L85 15L123 52L145 43L190 72L221 39L270 75V104" fill="#305871"/>
    <path d="M41 56L85 15L114 43L90 32L92 41L77 30L68 46L67 38ZM197 65L221 39L246 58L223 50L222 57L215 51Z" fill="#b3ebf8"/>
    <path d="M0 96L55 52L45 75L85 40L93 62L145 43L134 78L199 59L202 77L251 55L272 77V105H0" fill="#1e455d"/>`;
  const tower=`<path d="M46 96L51 48L42 37L43 32L48 30L51 19H56L59 30L64 32L65 37L56 48L61 96Z" fill="#4a91c6" stroke="${accent}" stroke-width="1"/>
    <path d="M53.5 42V7M42 35H65M45 40H62M50 54H57" stroke="#adf1ff" stroke-width="1.6"/>
    <circle class="beacon" cx="53.5" cy="7" r="2" fill="#ffd7a1"/>`;
  const bridge=`<path d="M0 99V74H272V99" fill="#824c44"/>
    ${repeat(17,i=>`<path d="M${16*i+1} 100V89q1-6 7-10q6 4 7 10v11" fill="#183347" stroke="#ffc482" stroke-width="1.7"/>`)}
    <path d="M0 74H272M0 101H272" stroke="#ffda91" stroke-width="2"/>
    <path d="M12 105H257M26 109H60M205 108H250" stroke="#d69463" opacity=".7"/>
    <path d="M31 74V59C28 46 36 42 46 32C56 42 65 46 61 59V74M21 74V39L24 26L27 39V74M67 74V39L70 26L73 39V74" fill="#297275" stroke="#fee19e"/>
    <path d="M30 57H62M29 52H63M46 32V26" stroke="#ffe0a6" stroke-width="1.8"/>`;
  return `<g opacity=".6">${kind===0?mountains:''}${blocks}${kind===1?tower:kind===2?bridge:''}</g>`;
}

// A simple world coordinate system lets the same glazing, roofs and lights
// wrap around both faces without stretching a bitmap.
const at=(x,y,z)=>[+(134+.92*(x-y)).toFixed(1),+(108+.42*(x+y)-z).toFixed(1)];
const path=(a,fill,stroke='none',sw=.7)=>`<path d="M${a.map(v=>at(...v)).join('L')}Z" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"/>`;
const slab=(x,y,w,l,z,h,top,left,right,line='none')=>{
  const a=x+w,b=y+l,r=z+h;
  return path([[x,b,z],[a,b,z],[a,b,r],[x,b,r]],left,line)+
    path([[a,b,z],[a,y,z],[a,y,r],[a,b,r]],right,line)+
    path([[x,y,r],[a,y,r],[a,b,r],[x,b,r]],top,line);
};
export function district(kind, index){
  const [ink,mid,shade,light]=themes[kind];
  const id='gl-city-'+index+'-';
  const ref=k=>`url(#${id}${k})`;
  const gradient=(k,a,b)=>`<linearGradient id="${id}${k}" x2=".28" y2="1"><stop stop-color="${a}"/><stop offset="1" stop-color="${b}"/></linearGradient>`;
  const building=(x,y,w,l,floors,z=6)=>{
    let story='';
    for(let i=0;i<floors;i++){
      const h=z+i*13, a=x+w, b=y+l;
      story+=slab(x,y,w,l,h,11,ink,ref('glass'),ref('side'),shade);
      for(const facing of [0,1]){
        const count=Math.floor((facing?l:w)/7);
        const point=(k,height)=>facing?[a,y+l*k/count,h+height]:[x+w*k/count,b,h+height];
        story+=repeat(count,k=>{
          const lit=(k*7+i*2+facing*3+kind)%9;
          const tint=lit===2?'#ffde9e':lit===5?light:lit===4?'#ffffff52':'#051e3f30';
          return path([point(k+.13,1.3),point(k+.88,1.3),point(k+.88,9.3),point(k+.13,9.3)],tint);
        });
      }
      story+=slab(x-1,y-1,w+2,l+2,h+10.5,2.5,ref('roof'),light,mid,shade);
    }
    const roof=z+13*floors;
    story+=slab(x-2,y-2,w+4,l+4,roof,2,ref('roof'),'#d7faff',ink,light);
    story+=slab(x+3,y+3,w-6,l-6,roof+2,.8,ref('deck'),ink,mid);
    if(w>23 && l>18){
      story+=slab(x+7,y+6,w*.34,l*.45,roof+3,4,light,ink,mid);
      story+=repeat(3,j=>slab(x+w*.6,y+5+j*4,w*.21,2.8,roof+3,1,'#365476',ink,mid));
    }
    return story;
  };
  const tree=(x,y,h)=>{
    const [u,v]=at(x,y,6);
    return `<g transform="translate(${u} ${v})"><ellipse rx="6.8" ry="3" fill="#0c253a92"/>
      <path d="M0 0v-10" stroke="#bce3d6" stroke-width="1.5"/>
      <path d="M0 -${h}Q-11 -5 0 -4Q11 -5 0 -${h}" fill="${ref('tree')}"/>
      <path d="M0 -${h}Q-11 -5 0 -4" fill="#70ffcb57"/></g>`;
  };
  let structures;
  if(kind===0){
    structures=building(-39,-38,55,49,3)+building(-32,-32,41,38,3,48)+building(-27,13,48,20,2)+building(19,-23,18,34,2);
  }else if(kind===1){
    structures=building(-40,-31,30,44,4)+building(-6,-34,36,43,5)+building(-29,13,58,18,1);
  }else if(kind===2){
    structures=building(-40,-35,68,33,3)+building(-36,-1,36,37,2)+building(12,2,24,29,2);
    for(let j=0;j<4;j++)structures+=slab(4,j*8+1,4,5,6,6,'#a4fff7','#51dba9','#217487');
  }else{
    structures=building(-28,-28,55,52,4)+building(-15,24,39,14,1);
  }
  const plants=[[-46,12,23],[-44,26,18],[-40,39,22],[41,-31,25],[45,-16,18],[42,14,20],[36,25,15],[30,35,18]];
  return `<svg class="district" viewBox="0 -17 270 198" fill="none" aria-hidden="true">
    <defs>
      ${gradient('roof','#e8fafa',ink)}${gradient('glass',ink,shade)}${gradient('side',mid,'#071d38')}
      ${gradient('deck',mid,shade)}${gradient('tree','#9cf4aa','#04746c')}
      <radialGradient id="${id}halo"><stop stop-color="${mid}" stop-opacity=".42"/><stop offset="1" stop-color="${mid}" stop-opacity="0"/></radialGradient>
      <radialGradient id="${id}sky"><stop stop-color="#fffad1"/><stop offset=".54" stop-color="${ink}" stop-opacity=".8"/><stop offset="1" stop-color="${ink}" stop-opacity="0"/></radialGradient>
    </defs>
    <ellipse cx="136" cy="92" rx="137" ry="83" fill="${ref('halo')}"/>
    <g class="sun"><circle cx="206" cy="49" r="33" fill="${ref('sky')}"/><circle cx="206" cy="49" r="14" fill="${light}"/></g>
    ${horizon(kind,ink)}
    <g class="paths" stroke="${ink}">
      <ellipse cx="134" cy="113" rx="118" ry="52" stroke-opacity=".23"/>
      <ellipse cx="134" cy="113" rx="125" ry="58" stroke-opacity=".24" stroke-dasharray="2 5"/>
      <ellipse class="runner" cx="134" cy="113" rx="118" ry="52" pathLength="100" stroke-width="2.1" stroke-dasharray="8 32 2 58"/>
    </g>
    ${slab(-56,-56,112,112,-6,9,ref('deck'),shade,'#07192b',mid)}
    ${slab(-56,-56,112,112,1,1.8,ref('deck'),ink,light)}
    ${slab(-53,-53,106,106,3,3,ref('deck'),'#213c53',shade,ink)}
    ${slab(-9,33,18,19,6,1,light,ink,mid)}
    ${structures}${plants.map(t=>tree(...t)).join('')}
    <g fill="${light}">${repeat(7,i=>`<circle class="spark" cx="${27+i*35}" cy="${15+(i*37)%48}" r="${i%2?.9:1.55}" style="animation-delay:-${i*.73}s"/>`)}</g>
    <path d="M15 120q12 47 119 48q100-1 116-42" stroke="${ink}" opacity=".28" stroke-width="1.3"/>
    <path d="M15 120q12 47 119 48q100-1 116-42" stroke="${light}" stroke-width="2" stroke-linecap="round" pathLength="100" stroke-dasharray="3 97" class="car"/>
  </svg>`;
}
export function cityColor(kind){return themes[kind][0];}

