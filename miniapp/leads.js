(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const form=$("lead-form"); if(!form)return;
  const tg=window.Telegram?.WebApp, status=$("lead-status"), results=$("lead-results"), search=$("lead-search"), count=$("lead-count"), source=$("lead-source");
  const manual=$("lead-manual-draft"), pasted=$("lead-pasted-request");
  let active=null, seq=0, cooldown=0;
  const mode=()=>form.querySelector('input[name="lead-kind"]:checked')?.value||"business";
  const clean=(v,n=1000)=>typeof v==="string"?v.trim().slice(0,n):"";
  function elem(tag,cls,value) {const e=document.createElement(tag);if(cls)e.className=cls;if(value)e.textContent=value;return e;}
  function state(text,kind="") {status.dataset.state=kind;status.textContent=text;}
  const privateText=s=>/(?:https?:\/\/|www\.|t\.me\/|(?<!\w)@\w+|\b[\w.%+-]+@[\w.-]+\.[a-zа-я]{2,}|(?:\+?\d[ ()-]*){7,}|api[_ -]?key|токен|парол[ьяе])/iu.test(s);

  function safeLink(raw,kind) {
    if(typeof raw!=="string"||raw.length>1500||/[\s\\\x00-\x1f]/.test(raw))return "";
    try {
      const u=new URL(raw); if(u.protocol!=="https:"||u.username||u.password||(u.port&&u.port!=="443"))return "";
      const h=u.hostname.replace(/^www\./,""), p=u.pathname;
      if(kind==="orders"){
        const rules={"workspace.ru":/^\/tenders\/[a-z\d][a-z\d-]*-\d+\/?$/i,"freelance.ru":/^\/task\/view\/\d+\/?$/,"fl.ru":/^\/projects\/\d+(?:\/[^/]+)?\/?$/,"freelancehunt.com":/^\/(?:[a-z]{2}\/)?project\/[^/]+\/\d+\.html\/?$/,"kwork.ru":/^\/projects\/\d+(?:\/[^/]+)?\/?$/,"weblancer.net":/^\/(?:[a-z]{2}\/)?freelance\/[^/]+\/[^/]+-\d+\/?$/,"freelansim.ru":/^\/tasks\/\d+\/?$/,"freelance.habr.com":/^\/tasks\/\d+\/?$/};
        if(!rules[h]?.test(p))return "";u.search="";u.hash="";return u.href;
      }
      const ok=(h==="2gis.ru"&&(p.startsWith("/search/")||/^\/(?:[a-z0-9-]+\/)?firm\/\d+\/?$/.test(p)))||
        (h==="dev.2gis.ru"&&p==="/")||(h==="platform.2gis.ru"&&p.replace(/\/$/,"")==="/ru")||(h==="docs.2gis.com"&&p.replace(/\/$/,"")==="/platform-manager/demo-key")||
        (h==="uslugi.yandex.ru"&&p==="/")||(h==="yandex.ru"&&["/maps/","/maps","/support/uslugi-masters/ru/orders","/dev/tariffs/doc/ru/geosearch/terms/"].includes(p))||
        (h==="openstreetmap.org"&&(/^\/(node|way|relation)\/\d+\/?$/.test(p)||["/copyright","/copyright/","/search","/"].includes(p)));
      return ok?u.href:"";
    }catch{return "";}
  }
  function link(raw,label,kind="manual",cls="lead-manual-link"){
    const url=safeLink(raw,kind);if(!url)return null;
    const a=elem("a",cls,label);a.href=url;a.target="_blank";a.rel="noopener noreferrer";
    if(tg?.openLink)a.addEventListener("click",event=>{event.preventDefault();try{tg.openLink(url);}catch{window.open(url,"_blank","noopener,noreferrer");}});
    return a;
  }
  async function copyDraft(text,button){
    let ok=false;
    try{if(navigator.clipboard?.writeText){await navigator.clipboard.writeText(text);ok=true;}}catch{}
    if(!ok){const a=elem("textarea","");a.value=text;a.readOnly=true;a.setAttribute("aria-label","Текст отклика");a.style.width="100%";button.after(a);a.focus();a.select();
      try{ok=Boolean(document.execCommand?.("copy"));}catch{}
      if(ok)a.remove();}
    button.textContent=ok?"Скопировано":"Выдели и скопируй текст вручную";
    if(ok)setTimeout(()=>{button.textContent="Скопировать отклик";},2000);
  }
  function draftBox(text,label="Черновик отклика"){
    const area=elem("div","lead-draft");area.append(elem("b","lead-index",label),elem("p","",text));
    const b=elem("button","lead-action","Скопировать отклик");b.type="button";b.onclick=()=>copyDraft(text,b);area.append(b);return area;
  }
  function fact(parent,label,value){
    const text=clean(value,800);if(!text)return;
    const row=elem("div","lead-fact");row.append(elem("b","",label),elem("p","",text));parent.append(row);
  }
  function renderOrder(c,i,total){
    const a=elem("article","lead-card");a.append(elem("p","lead-index",`ЗАКАЗ ${i} / ${total}`),elem("h2","",clean(c.title,180)),elem("span","lead-chip","Приём откликов подтверждён источником"));
    a.append(elem("p","",[clean(c.published_at,60),clean(c.source,80)].filter(Boolean).join(" · ")));
    [["Срок приёма откликов",c.deadline],["Что указано в заявке",c.evidence||c.excerpt],["Задача",c.problem],["Предложение",c.solution],["Потенциальная польза",c.value],["Бюджет",c.budget||"Не указан"],["Условия участия",c.eligibility]].forEach(([k,v])=>fact(a,k,v));
    if(clean(c.draft))a.append(draftBox(clean(c.draft),clean(c.draft_label,120)||"Черновик отклика"));
    a.append(link(c.url,"Открыть заявку ↗","orders","lead-action"));return a;
  }
  function renderBusiness(c,i,total){
    const a=elem("article","lead-card");a.append(elem("p","lead-index",`КОМПАНИЯ ${i} / ${total}`),elem("h2","",clean(c.name||c.title,180)));
    fact(a,"Ниша / город",[clean(c.category,100),clean(c.city,80)].filter(Boolean).join(" · "));
    fact(a,"Источник",clean(c.source,120));
    const website=c.website_status==="listed"?"Сайт указан в источнике":c.website_status==="missing"?"Сайт не указан в источнике; отсутствие сайта не доказано":clean(c.status,160)||"Не удалось подтвердить";
    fact(a,"Сайт в источнике",website);
    fact(a,"Интерес к услугам","Не подтверждён. Это организация, не открытый заказ.");
    const l=link(c.url,"Открыть карточку ↗","manual","lead-action");if(l)a.append(l);
    const attr=link(c.attribution_url,"Источник данных ↗");if(attr)a.append(attr);
    const osmRecord=safeLink(c.url,"manual");
    const isVerifiedOsmObject=Boolean(osmRecord && /^https:\/\/(?:www\.)?openstreetmap\.org\/(?:node|way|relation)\/\d+\/?$/.test(osmRecord));
    if((clean(c.source).toLowerCase().includes("openstreetmap")||c.source==="OSM") &&
       c.draft_for_review===true && isVerifiedOsmObject){
      const b=elem("button","lead-action","Подготовить черновик для проверки");b.type="button";
      b.onclick=()=>{b.disabled=true;const name=clean(c.name||c.title,100), category=clean(c.category,100);if(!name||privateText(name+" "+category)){b.textContent="Не удалось безопасно подготовить текст";return;}
        const draft=`Здравствуйте! Подскажите, актуально ли для «${name}» улучшение сайта или онлайн-записи? Если интересно, могу обсудить задачу и предложить варианты.\n`;
        a.append(elem("p","lead-meta","Интерес организации и согласие на обращение не подтверждены. Проверь уместность контакта перед ручным использованием."),draftBox(draft.trim(),"Локальный черновик по карточке (без ИИ)"));};a.append(b);
    }
    return a;
  }
  function render(data,kind){
    results.replaceChildren();state(clean(data.summary,1200)||"Поиск завершён.");
    if(Array.isArray(data.warnings))for(const w of data.warnings.slice(0,5)){const t=clean(w,350);if(t&&!status.textContent.includes(t))results.append(elem("p","lead-meta",t));}
    if(kind==="orders"){const cards=data.cards.slice(0,10).filter(c=>safeLink(c?.url,"orders")&&c.status==="open"&&clean(c.title,150));cards.forEach((c,i)=>results.append(renderOrder(c,i+1,cards.length)));if(!cards.length)results.append(elem("p","lead-meta","Нет карточек с подтверждённым приёмом откликов."));}
    if(kind==="business"){const cards=data.cards.slice(0,5).filter(c=>safeLink(c?.url,"manual")&&clean(c.name||c.title,150));cards.forEach((c,i)=>results.append(renderBusiness(c,i+1,cards.length)));
      if(Array.isArray(data.manual_links))for(const item of data.manual_links.slice(0,8)){const a=link(item?.url,clean(item?.label,80)||"Открыть источник ↗");if(a)results.append(a);}
    }
    if(clean(data.note,1200))results.append(elem("p","lead-meta",clean(data.note,1200)));
  }
  function launchHelp(){
    state("Открой NOVA в Telegram, нажми /start и выбери «🔎 Открыть поиск в NOVA». Старый запуск с клавиатуры не подтверждает пользователя.","error");
    const a=elem("a","lead-manual-link","Открыть NOVA в Telegram ↗");a.href="https://t.me/novikai_bot";a.target="_blank";a.rel="noopener noreferrer";results.append(a);
  }
  // Pin cross-origin backend at build time only, after verifying the
  // service belongs to NOVA. Only the pinned host and mock loopback are allowed.
  // Never read credentials or an API origin from URL params/localStorage.
  const PINNED_NOVA_API_ORIGIN = "https://bot-1796828105-5685-finux2.bothost.tech";
  function endpoint(){try{const u=new URL(document.querySelector('meta[name="nova-leads-api"]')?.content||"/api/leads",location.origin);
    const loopback=u.origin===location.origin&&["localhost","127.0.0.1","[::1]"].includes(u.hostname);
    if(u.origin!==PINNED_NOVA_API_ORIGIN&&!loopback)return "";
    if(u.pathname!=="/api/leads"||u.username||u.password||u.search||u.hash)return "";
    if(u.protocol!=="https:"&&!loopback)return "";return u.href;}catch{return "";}}
  function updateForm(){
    const b=mode()==="business";$("lead-order-fields").hidden=b;$("lead-business-fields").hidden=!b;$("lead-query").required=!b;$("lead-niche").required=b;$("lead-city").required=b;
    for(const option of count.options){option.disabled=b&&Number(option.value)>5;option.hidden=option.disabled;}if(b&&Number(count.value)>5)count.value="5";
    $("lead-kind-note").textContent=b?"Компании из официального источника. Сайт в карточке и реальный интерес — разные вещи.":"Открытые заявки за последние 7 дней. Не включаем неподтверждённые или закрытые.";
    const companyManual=$("lead-manual-company");
    if(companyManual){companyManual.hidden=!b;if(!b){$("lead-company-name").value="";$("lead-company-category").value="";$("lead-company-draft").replaceChildren();$("lead-company-status").textContent="";}}
    manual.hidden=!(b&&source.value==="yandex_services");if(manual.hidden){pasted.value="";$("lead-pasted-draft").replaceChildren();$("lead-draft-status").textContent="";}
  }
  form.querySelectorAll('input[name="lead-kind"]').forEach(el=>el.addEventListener("change",()=>{active?.abort();seq++;active=null;search.disabled=false;state("");results.replaceChildren();updateForm();}));
  source.addEventListener("change",()=>{active?.abort();seq++;active=null;search.disabled=false;state("");results.replaceChildren();updateForm();});
  function invalidateResults(){active?.abort();seq++;active=null;search.disabled=false;state("");results.replaceChildren();}
  $("lead-website").addEventListener("change",invalidateResults);
  count.addEventListener("change",invalidateResults);
  for(const field of [$("lead-query"),$("lead-niche"),$("lead-city")])field.addEventListener("input",invalidateResults);
  form.onsubmit=async event=>{
    event.preventDefault();if(active)return;if(Date.now()<cooldown){state("Подожди несколько секунд перед новым поиском.","error");return;}results.replaceChildren();state("");
    const kind=mode(), n=Number(count.value), query=$("lead-query").value.trim(), niche=$("lead-niche").value.trim(),city=$("lead-city").value.trim();
    if(!Number.isInteger(n)||n<1||n>(kind==="orders"?10:5)||(kind==="orders"?(!query||query.length>150||privateText(query)):(!niche||!city||niche.length>80||city.length>80||privateText(niche+" "+city)))){state("Проверь поля: нужна тема или ниша и город без личных контактов и ключей.","error");return;}
    const init=typeof tg?.initData==="string"?tg.initData:"";if(!init){launchHelp();return;}
    const url=endpoint();if(!url){state("Адрес сервера поиска не настроен.","error");return;}
    const filter=$("lead-website").value;
    const body=kind==="orders"?{init_data:init,kind,query,count:n}:{init_data:init,kind,niche,city,count:n,source:source.value,missing_site:filter==="missing",website_filter:filter};
    const c=new AbortController();active=c;const id=++seq,timer=setTimeout(()=>c.abort(),110000);search.disabled=true;
    state(kind==="orders"?"Ищу открытые заявки. Это может занять до двух минут…":"Ищу компании по выбранным параметрам…","loading");
    try{const r=await fetch(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body),credentials:"omit",redirect:"error",cache:"no-store",referrerPolicy:"no-referrer",signal:c.signal});if(id!==seq)return;
      if(r.status===401){launchHelp();return;}if(r.status===403){state("Доступ к поиску не разрешён для аккаунта Telegram.","error");return;}if(r.status===429){cooldown=Date.now()+3000;let detail;try{detail=await r.json();}catch{}if(id!==seq)return;state(clean(detail?.error,200)||"Поиск уже выполняется или достигнут лимит. Попробуй позже.","error");return;}if(r.status===400){state("Сервер отклонил параметры. Проверь тему, город и количество.","error");return;}if(!r.ok){state("Сервер поиска пока недоступен. Результаты не подтверждены.","error");return;}
      const data=await r.json();if(id!==seq)return;if(!data||typeof data!=="object"||!Array.isArray(data.cards))throw Error("invalid response");render(data,kind);cooldown=0;
    }catch(e){if(id===seq)state(e.name==="AbortError"?"Не успел получить результат. Попробуй позже.":"Не удалось получить данные с сервера. Результаты не подтверждены.","error");}
    finally{clearTimeout(timer);if(id===seq){active=null;search.disabled=false;}}
  };
  const manualCompanyButton=$("lead-company-make-draft");
  if(manualCompanyButton)manualCompanyButton.onclick=()=>{
    const box=$("lead-company-draft"), output=$("lead-company-status");box.replaceChildren();
    const name=clean($("lead-company-name").value,100),category=clean($("lead-company-category").value,80);
    if(mode()!=="business"||name.length<2||category.length<2||privateText(name+" "+category)){
      output.textContent="Укажи название публичной организации и её нишу без личных контактов и ссылок.";return;
    }
    const draft=`Здравствуйте! Подскажите, актуально ли для компании «${name}» (${category}) обновление сайта или онлайн-записи? Если вам это интересно, могу обсудить задачу и предложить варианты.`;
    output.textContent="Локальный непроверенный черновик по указанным тобой данным. Интерес компании и согласие на обращение не подтверждены.";
    box.append(draftBox(draft,"Черновик для ручной проверки"));
  };
  $("lead-make-draft").onclick=()=>{const output=$("lead-draft-status"),box=$("lead-pasted-draft");box.replaceChildren();const text=pasted.value.trim();if(manual.hidden||text.length<12||text.length>700||privateText(text)){output.textContent="Вставь описание публичной задачи от 12 до 700 символов без личных данных, ссылок и ключей.";return;}
    const normalized=text.replace(/\s+/g," "),raw=normalized.slice(0,115),excerpt=normalized.length>115?(raw.lastIndexOf(" ")>55?raw.slice(0,raw.lastIndexOf(" "))+"…":raw+"…"):raw;
    output.textContent="Локальный черновик по твоему тексту (без ИИ). Проверь и откликнись вручную.";
    box.append(draftBox("Здравствуйте! Вижу вашу задачу: «"+excerpt+"». Подскажите, какой результат важно получить в первой версии и какие материалы уже есть?"));};
  updateForm();
})();
