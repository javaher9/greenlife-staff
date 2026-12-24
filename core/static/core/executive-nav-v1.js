/* Executive navigation taxonomy. Edit GROUPS and ROUTES to move an entry; existing Django permissions remain authoritative. */
(()=>{const GROUPS=[["مدیریت","◈"],["Greenlife Me","♡"],["بازاریابی","◎"],["درمان","✚"],["مالی","▧"],["پرسنل","♙"],["مرکز تماس گرین‌لایف","☎"],["تنظیمات","⚙"]];
const ROUTES=[
["مرکز تماس گرین‌لایف",/^\/management\/phone-center(?:\/|$)|^\/my-office\/telephone-(?:lines|bills)(?:\/|$)/],
["تنظیمات",/^\/settings\/catalog\/?$/],
["Greenlife Me",/^\/greenlife-me\//],
["مدیریت",/\/(schools|live|action-center|meeting-minutes|reports|my-office|kpi|server-health|quality|management|targets|notifications)\b/],
["بازاریابی",/\/(lead-management|lead-command|instagram|referrals|referral|call-center|whatsapp|bulk-sms|marketing-sms|sms-management|website-lead)\b/],
["درمان",/\/(doctor|consultant|appointments|patient|scan|device-issues|device-booking|diet|treatment|reception|service-requests|customer-requests)\b/],
["مالی",/\/(finance|payments|payroll)\b/],
["پرسنل",/\/(employees|attendance|shift|tasks|my-tasks|blackboard|guidelines|sop|requests|messages|profile)\b/],
["مدیریت",/\/(camp|branch)\b/],
["تنظیمات",/\/(credentials|credential|api-server|staff-security|security|device-capacity|treatment-catalog|treatment-content|call-center-group)\b/]
];
const SPECIAL=[["تنظیمات",/credential_settings|panel-preview|تنظیمات برنامه غذایی|تنظیمات خدمات|تنظیمات پیامک|صفحات پرسنل|گروه‌های کال/],["مدیریت",/وضعیت سرور|کنترل کیفیت|تارگت|صورت.جلس|مرکز اقدام/],["مالی",/درخواست پرداخت|هزینه‌ها|درآمد/],["پرسنل",/حقوق/],["بازاریابی",/اتصال اینستاگرام|لیدهای سایت|پیامک/]];
function classify(a){const label=(a.textContent||"").trim();const phonePath=new URL(a.href,location.href).pathname;if(ROUTES[0][1].test(phonePath))return ROUTES[0][0];for(const [g,re] of SPECIAL)if(re.test(label))return g;const u=new URL(a.href,location.href);for(const [g,re] of ROUTES)if(re.test(u.pathname))return g;return "مدیریت"}
function run(){const nav=document.querySelector(".app-sidebar .app-nav");if(!nav||nav.dataset.grouped||!document.body.classList.contains("gl-executive-nav-enabled"))return;
const source=[...nav.children];const links=[];
for(const el of source){if(el.matches("a[href]")&&!el.classList.contains("mobile-more-toggle")&&el.getAttribute("href")!=="#")links.push(el);
else if(el.matches("details.gl-settings-menu"))links.push(...el.querySelectorAll(".gl-settings-submenu > a[href]"));}
/* Move only authorized executive payment links into the central menu.
   Do not alter permission checks: links are rendered server-side first. */
const footer=document.querySelector(".app-sidebar .sidebar-footer");
const footerFinance=footer?[...footer.querySelectorAll('a[href]')].filter(a=>/\/payments\//.test(a.getAttribute("href")||"")):[];
links.push(...footerFinance);
const seen=new Set(),byGroup=new Map(GROUPS.map(([name])=>[name,[]]));
for(const a of links){if(a.closest(".mobile-more-menu"))continue;const href=a.getAttribute("href");if(!href||href==="#")continue;const norm=classify(a)==="مرکز تماس گرین‌لایف"?href:href.replace(/#.*$/,"");if(seen.has(norm)){if(footerFinance.includes(a))a.remove();continue;}seen.add(norm);byGroup.get(classify(a)).push(a)}
/* Finance display order is configured centrally; original links and permissions are preserved. */
const financeRules=[
  [/^\/finance\/?$/,0,"درآمد"],
  [/^\/payments\/expenses\/?$/,1,"هزینه‌ها"],
  [/^\/payments\/executive\/new\/?$/,3,"دستور پرداخت"],
  [/^\/payments\/accounting\/?$/,2,"حسابداری"],
  [/^\/payments\/?$/,4,"پیگیری پرداخت‌ها"],
  [/^\/payments\/admin\/?$/,5,"تأیید پرداخت‌ها"]
];
const financeItems=byGroup.get("مالی")||[];
for(const a of financeItems){
  const pathname=new URL(a.href,location.href).pathname;
  const rule=financeRules.find(([regex])=>regex.test(pathname));
  if(rule){
    /* Preserve the icon, replace the entire label content (including loose
       Django-rendered text nodes) so labels never overlap or duplicate. */
    const icon=a.querySelector(".nav-ico");
    const label=document.createElement("span");
    label.className="gl-finance-label";
    label.textContent=rule[2];
    if(icon && (pathname === "/payments/admin/" || pathname === "/payments/admin")){
      icon.textContent="✓";
      icon.setAttribute("aria-hidden","true");
      icon.style.fontWeight="900";
      icon.style.fontSize="19px";
    }
    a.replaceChildren(...(icon?[icon]:[]),label);
  }
  a.dataset.finRank=String(rule?rule[1]:9);
}
financeItems.sort((a,b)=>Number(a.dataset.finRank)-Number(b.dataset.finRank));
const region=document.createDocumentFragment();for(const [name,ico] of GROUPS){const items=byGroup.get(name);if(!items.length)continue;const det=document.createElement("details");det.className="gl-nav-group";const summary=document.createElement("summary");summary.innerHTML='<span class="nav-ico" aria-hidden="true">'+ico+'</span><span>'+name+'</span><span class="settings-caret" aria-hidden="true">⌄</span>';det.appendChild(summary);const wrap=document.createElement("div");wrap.className="gl-nav-children";for(const a of items)wrap.appendChild(a);det.appendChild(wrap);if(!new URLSearchParams(location.search).has("shortcut") && items.some(a=>a.classList.contains("is-active")||a.getAttribute("href")===location.pathname))det.open=true;region.appendChild(det)}
const previous=document.createElement("div");previous.hidden=true;previous.className="gl-legacy-menu-backup";for(const el of [...nav.children])previous.appendChild(el);nav.appendChild(previous);nav.appendChild(region);nav.classList.add("gl-grouped-nav");nav.dataset.grouped="1";nav.querySelectorAll(".gl-nav-group").forEach(item=>item.addEventListener("toggle",()=>{if(item.open)nav.querySelectorAll(".gl-nav-group").forEach(other=>{if(other!==item)other.open=false})}));}
if(document.readyState==="loading")document.addEventListener("DOMContentLoaded",run);else run();
})();

