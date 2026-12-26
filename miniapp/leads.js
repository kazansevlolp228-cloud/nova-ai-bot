(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const form=$("lead-form"); if(!form)return;
  const tg=window.Telegram?.WebApp, status=$("lead-status"), results=$("lead-results"), search=$("lead-search"), count=$("lead-count"), source=$("lead-source");
  const manual=$("lead-manual-draft"), pasted=$("lead-pasted-request");
  let active=null, seq=0, cooldown=0;
  let sourceConfig=null, sourceBusy=false, sourceCheckedAt=0;
  let historyBusy=false, historyTimer=null, openSavedId="", historyPollUntil=0, exportableHistory=[];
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
      const ok=(h==="2gis.ru"&&(p==="/"||p.startsWith("/search/")||/^\/(?:[a-z0-9-]+\/)?firm\/\d+\/?$/.test(p)))||
        (h==="workspace.ru"&&p==="/tenders/")||(h==="freelance.ru"&&p==="/task")||(h==="dev.2gis.ru"&&p==="/")||(h==="platform.2gis.ru"&&p.replace(/\/$/,"")==="/ru")||(h==="docs.2gis.com"&&p.replace(/\/$/,"")==="/platform-manager/demo-key")||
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
  // Keep the manual selector unique for each button. Some Telegram WebViews
  // expose Clipboard API but reject writes, including on repeated attempts.
  const copyStates=new WeakMap();
  async function copyDraft(text,button){
    let item=copyStates.get(button);
    if(!item){item={label:button.textContent,preview:null,timer:null,busy:false};copyStates.set(button,item);}
    if(item.busy)return;
    if(item.timer!==null){clearTimeout(item.timer);item.timer=null;}
    item.busy=true;
    try{
      let ok=false;
      try{if(navigator.clipboard?.writeText){await navigator.clipboard.writeText(text);ok=true;}}catch{}
      if(!ok){
        if(button.isConnected===false)return;
        let preview=item.preview;
        if(!preview){preview=elem("textarea","");preview.readOnly=true;preview.setAttribute("aria-label","Текст для копирования");preview.style.width="100%";button.after(preview);item.preview=preview;}
        preview.value=text;preview.focus();preview.select();
        try{ok=Boolean(document.execCommand?.("copy"));}catch{}
      }
      if(ok&&item.preview){item.preview.remove();item.preview=null;}
      if(button.isConnected===false)return;
      button.textContent=ok?"Скопировано":"Выдели и скопируй текст вручную";
      if(ok)item.timer=setTimeout(()=>{button.textContent=item.label;item.timer=null;},2000);
    }finally{item.busy=false;}
  }
  function draftBox(text,label="Черновик отклика",manualSave=false){
    const area=elem("div","lead-draft");area.append(elem("b","lead-index",label),elem("p","",text));
    const b=elem("button","lead-action","Скопировать отклик");b.type="button";b.onclick=()=>copyDraft(text,b);area.append(b);
    if(manualSave){
      const save=elem("button","lead-manual-link","Скачать черновик .txt");save.type="button";save.onclick=()=>{
        // Explicit local download, not persistent localStorage and not sent to NOVA.
        try { const url=URL.createObjectURL(new Blob([text+"\n"],{type:"text/plain;charset=utf-8"}));
          const a=elem("a","","");a.href=url;a.download="nova-draft.txt";a.click();setTimeout(()=>URL.revokeObjectURL(url),30000);
          save.textContent="Если браузер поддерживает загрузку, файл появится в загрузках";
        } catch { save.textContent="Не удалось скачать. Скопируй черновик вручную."; }
      };area.append(save);
    }
    return area;
  }
  function fact(parent,label,value){
    const text=clean(value,800);if(!text)return;
    const row=elem("div","lead-fact");row.append(elem("b","",label),elem("p","",text));parent.append(row);
  }
  function renderOrder(c,i,total,archived=false){
    const a=elem("article","lead-card");a.append(elem("p","lead-index",`ЗАКАЗ ${i} / ${total}`),elem("h2","",clean(c.title,180)),elem("span","lead-chip",archived?"Приём откликов подтверждён на момент поиска":"Приём откликов подтверждён источником"));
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
        const result=window.NOVACompanyDraft?.createCompanyDraft({name,category,observation:"unknown"});
        if(!result?.ok){b.textContent="Не удалось безопасно подготовить текст";return;}
        a.append(elem("p","lead-meta","Интерес организации и согласие на обращение не подтверждены. Проверь уместность контакта перед ручным использованием."),draftBox(result.text,"Локальный черновик по карточке (без ИИ)"));};a.append(b);
    }
    return a;
  }
  function render(data,kind,archived=false){
    results.replaceChildren();state(clean(data.summary,1200)||"Поиск завершён.");
    if(Array.isArray(data.warnings))for(const w of data.warnings.slice(0,5)){const t=clean(w,350);if(t&&!status.textContent.includes(t))results.append(elem("p","lead-meta",t));}
    if(kind==="orders"){const cards=data.cards.slice(0,10).filter(c=>safeLink(c?.url,"orders")&&c.status==="open"&&clean(c.title,150));cards.forEach((c,i)=>results.append(renderOrder(c,i+1,cards.length,archived)));if(!cards.length)results.append(elem("p","lead-meta","Нет карточек с подтверждённым приёмом откликов."));}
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
  function deliveryText(value){
    return {sent:"Отправлено в личный чат с NOVA.",failed:"В личный чат отправить не удалось.",pending:"Отправка в личный чат ещё не подтверждена.",unavailable:"Отправка в чат недоступна."}[value]||"Статус отправки не подтверждён.";
  }
  function delivery(data,kind){
    const box=$("lead-delivery");if(!box)return;
    if(kind!=="orders"){box.hidden=false;box.textContent="Карточки справочников не сохраняются. Собственную ручную заметку можно сохранить в разделе «Мои компании» и отправить только себе." ;return;}
    box.hidden=false;
    const saved=data.history_saved===true?"Сохранено в истории NOVA.":data.history_saved===false?"Сохранение в истории не подтверждено.":"Статус сохранения не подтверждён.";
    box.textContent=saved+"\n"+deliveryText(data.delivery_state);
  }
  function clearDelivery(){const box=$("lead-delivery");if(box){box.hidden=true;box.textContent="";}}
  function historyEndpoint(){
    const base=endpoint();if(!base)return "";
    try{return new URL("/api/leads/history",base).href;}catch{return "";}
  }
  function verifiedSearchTime(value){
    const text=clean(value,60);
    if(!/(?:Z|[+-]\d{2}:\d{2})$/i.test(text))return null;
    const when=Date.parse(text);
    return Number.isFinite(when)?new Date(when):null;
  }
  function displaySearchTime(value){
    const date=verifiedSearchTime(value);if(!date)return "Время поиска не подтверждено";
    try{
      return new Intl.DateTimeFormat("ru-RU",{year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",timeZoneName:"shortOffset"}).format(date);
    }catch{return date.toISOString()+" (UTC)";}
  }
  function exportText(value,limit=900){
    const text=clean(value,limit);
    // Export only already-saved public project facts and drafts, with any
    // direct contact or credential-like contents redacted as a precaution.
    return text.replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]/g,"")
      .replace(/[^\s]*[\w.+%-]+@[\w.-]+\.[a-zа-я]{2,}|(?<![\w])@[\w]{2,}|(?:https?:\/\/|www\.|t\.me\/)[^\s]+/giu,"[контакт или ссылка скрыты]")
      .replace(/(?<!\d)\+?\d(?:[ ().-]*\d){9,14}(?!\d)/g,"[номер скрыт]")
      .replace(/^(?:.*(?:api[_ -]?key|токен|парол[ьяе]|bearer|secret key).*)$/gimu,"[строка с возможным секретом скрыта]")
      .trim();
  }
  function savedOrders(entry){
    return entry?.status==="done"&&Array.isArray(entry.result?.cards)
      ? entry.result.cards.slice(0,10).filter(card=>card?.status==="open"&&safeLink(card.url,"orders")&&clean(card.title,180))
      : [];
  }
  function makeHistoryText(entries){
    const lines=["NOVA • сохранённые публичные заявки и черновики","Статус открыт на момент сохранённого поиска; перед ручным откликом проверь исходное объявление.","Время поиска ниже указано в UTC. NOVA не отправляет сообщения заказчикам.",""];
    let projects=0;
    for(const entry of entries.slice(0,20)){
      const cards=savedOrders(entry);if(!cards.length)continue;
      const date=verifiedSearchTime(entry.created_at);
      lines.push("— Поиск: "+(date?date.toISOString()+" (UTC)":"время не подтверждено"),"");
      for(const card of cards){
        const url=safeLink(card.url,"orders");if(!url)continue;
        projects++;
        lines.push(projects+". "+exportText(card.title,180),"Состояние: на момент поиска отклики принимались.","Источник: "+url);
        for(const [label,value] of [["Опубликовано",card.published_at],["Срок приёма откликов",card.deadline],["Что указано в заявке",card.evidence||card.excerpt],["Задача",card.problem],["Возможное решение",card.solution],["Бюджет",card.budget],["Условия участия",card.eligibility],["Черновик для проверки",card.draft]]){
          const line=exportText(value);if(line)lines.push(label+": "+line);
        }
        lines.push("");
      }
    }
    return projects?lines.join("\n"):"";
  }
  function syncExport(entries){
    exportableHistory=entries.slice(0,20).filter(entry=>savedOrders(entry).length>0);
    for(const id of ["lead-history-export","lead-history-copy"]){const button=$(id);if(button)button.disabled=!exportableHistory.length;}
    // Keep an explicitly opened manual-copy fallback usable through background
    // history refreshes. Clear it if there is no authorized saved data.
    if(!exportableHistory.length){
      const fallback=$("lead-history-export-fallback");if(fallback)fallback.replaceChildren();
      const status=$("lead-history-export-status");if(status)status.textContent="";
    }
  }
  function showHistoryCopyFallback(text){
    const fallback=$("lead-history-export-fallback");if(!fallback)return;
    fallback.replaceChildren();const preview=elem("textarea", "", "");
    preview.value=text;preview.readOnly=true;preview.setAttribute("aria-label","Текст экспорта истории");
    fallback.append(preview);preview.focus();preview.select();
  }
  async function copySavedHistory(){
    const text=makeHistoryText(exportableHistory),status=$("lead-history-export-status");
    if(!text)return;
    try{
      if(!navigator.clipboard?.writeText)throw Error("clipboard unavailable");
      await navigator.clipboard.writeText(text);
      if(status)status.textContent="История скопирована.";
      $("lead-history-export-fallback")?.replaceChildren();
    }catch{
      // Some Telegram webviews block Clipboard API or downloads. Keep a
      // manual, selectable fallback available on this explicit user action.
      showHistoryCopyFallback(text);
      if(status)status.textContent="Выделен весь текст. Скопируй его вручную.";
    }
  }
  $("lead-history-copy")?.addEventListener("click",copySavedHistory);
  function exportSavedHistory(entries){
    const status=$("lead-history-export-status"),fallback=$("lead-history-export-fallback");
    const text=makeHistoryText(entries);
    if(fallback)fallback.replaceChildren();
    if(!text){if(status)status.textContent="Нет сохранённых публичных заказов для экспорта.";return;}
    try{
      // Explicitly initiated Blob download; no network, cache, storage or new
      // search. Never add initData, account identifiers or request IDs.
      const blob=new Blob(["\ufeff"+text],{type:"text/plain;charset=utf-8"});
      const anchor=elem("a","","");
      if(!("download" in anchor)||typeof URL.createObjectURL!=="function")throw Error("unsupported");
      const url=URL.createObjectURL(blob);
      anchor.href=url;anchor.download=entries.length>1?"nova-orders-history.txt":"nova-orders.txt";
      document.body.appendChild(anchor);anchor.click();anchor.remove();
      setTimeout(()=>URL.revokeObjectURL(url),30000);
      if(status)status.textContent="TXT подготовлен. Если браузер поддерживает загрузку, файл появится в загрузках.";
    }catch{
      if(status)status.textContent="Встроенный браузер не смог скачать TXT. Можно скопировать весь текст вручную.";
      if(fallback){const preview=elem("textarea","","");preview.value=text;preview.readOnly=true;preview.setAttribute("aria-label","Текст экспорта истории");const copy=elem("button","lead-manual-link","Скопировать весь текст");copy.type="button";copy.onclick=()=>copyDraft(text,copy);fallback.append(preview,copy);}
    }
  }
  $("lead-history-export")?.addEventListener("click",()=>exportSavedHistory(exportableHistory));

  function showHistory(data){
    const list=$("lead-history-list"),hint=$("lead-history-status");if(!list||!hint)return;
    list.replaceChildren();let running=false;
    const history=Array.isArray(data.history)?data.history.slice(0,20):[];
    syncExport(history);
    hint.textContent=history.length?(clean(data.note,350)||"Недавние результаты, доступные в твоём аккаунте."):"История заказов пока пуста.";
    for(const entry of history){
      if(!entry||typeof entry.search_id!=="string"||!["running","done","failed","interrupted"].includes(entry.status))continue;
      if(entry.status==="running"||entry.delivery_state==="pending")running=true;
      const title=clean(entry.result?.summary,150)||"Поиск публичных заказов";
      const item=elem("article","lead-history-item");
      const dateLabel=displaySearchTime(entry.created_at);
      const label={running:"Выполняется",done:"Сохранено",failed:"Не завершён",interrupted:"Прерван"}[entry.status];
      item.append(elem("b","",title),elem("small","",[dateLabel,label,deliveryText(entry.delivery_state)].filter(Boolean).join(" · ")));
      if(entry.status==="done"&&entry.result&&Array.isArray(entry.result.cards)){
        const button=elem("button","","Открыть сохранённые результаты →");button.type="button";
        button.onclick=()=>{
          active?.abort();seq++;active=null;search.disabled=false;
          const radio=form.querySelector('input[name="lead-kind"][value="orders"]');if(radio)radio.checked=true;
          updateForm();openSavedId=entry.search_id;
          render(entry.result,"orders",true);delivery({history_saved:true,delivery_state:entry.delivery_state},"orders");
          results.scrollIntoView?.({behavior:"smooth",block:"start"});
        };item.append(button);
        if(savedOrders(entry).length){const download=elem("button","","Скачать этот поиск .txt");download.type="button";download.onclick=()=>exportSavedHistory([entry]);item.append(download);}
      }
      list.append(item);
      if(openSavedId===entry.search_id&&entry.status==="done"&&entry.result)delivery({history_saved:true,delivery_state:entry.delivery_state},"orders");
    }
    return running;
  }
  function scheduleHistoryPoll(){
    if(historyTimer!==null)clearTimeout(historyTimer);
    historyTimer=null;
    if(Date.now()<historyPollUntil)historyTimer=setTimeout(()=>{
      historyTimer=null;
      if(Date.now()<historyPollUntil)refreshHistory();
      else if(historyPollUntil){const hint=$("lead-history-status");if(hint)hint.textContent="Автообновление завершено. Нажми «Обновить», чтобы проверить историю снова.";}
    },3000);
  }
  function clearHistoryAccess(){
    historyPollUntil=0;scheduleHistoryPoll();
    syncExport([]);$("lead-history-list")?.replaceChildren();
    if(openSavedId){openSavedId="";results.replaceChildren();clearDelivery();state("Доступ к сохранённым результатам не подтверждён.","error");}
  }
  async function refreshHistory(){
    const hint=$("lead-history-status");if(!hint||historyBusy)return;
    const init=typeof tg?.initData==="string"?tg.initData:"",url=historyEndpoint();
    if(!init){clearHistoryAccess();hint.textContent="Войди через кнопку поиска NOVA в Telegram, чтобы восстановить историю.";return;}
    if(!url){clearHistoryAccess();hint.textContent="Сервер истории пока не настроен.";return;}
    historyBusy=true;const c=new AbortController(),timer=setTimeout(()=>c.abort(),15000);
    try{
      const response=await fetch(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({init_data:init}),credentials:"omit",redirect:"error",cache:"no-store",referrerPolicy:"no-referrer",signal:c.signal});
      if(!response.ok){
        if(response.status===401||response.status===403)clearHistoryAccess();
        else if(response.status<500)historyPollUntil=0; // Do not retry a rejected or rate-limited request.
        hint.textContent=response.status===401?"Открой Mini App заново из Telegram.":response.status===403?"История недоступна для этого аккаунта.":response.status===429?"Достигнут лимит обновлений истории. Попробуй позже.":(Date.now()<historyPollUntil?"Не удалось обновить историю. Повторная проверка в процессе.":"Не удалось обновить историю. Попробуй позже.");return;
      }
      const data=await response.json();if(!data||!Array.isArray(data.history))throw new Error("invalid history");
      const running=showHistory(data);
      if(running&&!historyPollUntil)historyPollUntil=Date.now()+120000;
      if(!running&&!active)historyPollUntil=0;
      // A completed result is reopened only on explicit click, never re-run.
    }catch{hint.textContent=Date.now()<historyPollUntil?"Связь с историей прервана. Повторная проверка в процессе.":"Не удалось загрузить историю. Проверь подключение и нажми «Обновить».";}
    finally{
      historyBusy=false;clearTimeout(timer);
      // A transient connection failure must not stop an already-bounded progress
      // poll. No new search is started; denial/finished results stop the timer.
      scheduleHistoryPoll();
    }
  }
  function noteSearchStarted(){
    historyPollUntil=Date.now()+120000;scheduleHistoryPoll();
  }
  function manualHistoryRefresh(){
    // Do not discard an active poll budget if the current request is in flight.
    if(!historyBusy&&Date.now()>=historyPollUntil)historyPollUntil=0;
    refreshHistory();
  }
  $("lead-history-refresh")?.addEventListener("click",manualHistoryRefresh);
  document.querySelectorAll('[data-screen-link="leads"]').forEach(el=>el.addEventListener("click",manualHistoryRefresh));
  document.addEventListener?.("visibilitychange",()=>{if(document.visibilityState==="visible"&&$("screen-leads")?.classList.contains("active"))refreshHistory();});

  const SOURCE_META={
    orders:{name:"Готовые заказы",url:""},
    "2gis":{name:"2ГИС",url:"https://2gis.ru/"},
    yandex_maps:{name:"Яндекс Карты",url:"https://yandex.ru/maps/"},
    yandex_services:{name:"Яндекс Исполнители",url:"https://uslugi.yandex.ru/"},
    osm:{name:"OpenStreetMap",url:"https://www.openstreetmap.org/"}
  };
  const SOURCE_STATES=new Set(["configured","test_configured","test_expired","license_required","manual","snapshot_configured","snapshot_missing","not_configured"]);
  function statusEndpoint(){const base=endpoint();if(!base)return "";try{return new URL("/api/leads/status",base).href;}catch{return "";}}
  function sourceEntry(key){
    const value=sourceConfig?.[key];
    return value&&SOURCE_STATES.has(value.state)?value:null;
  }
  function updateSourceUI(){
    const business=mode()==="business", selected=sourceEntry(source.value), orders=sourceEntry("orders");
    const overview=$("lead-source-overview");if(overview)overview.hidden=!business;
    const label=$("lead-selected-source-label"),detail=$("lead-selected-source-detail"),cta=$("lead-search-label"),ready=$("lead-order-source-state");
    if(label)label.textContent=selected?clean(selected.label,100)||"Статус неизвестен":"Статус пока не подтверждён";
    if(detail)detail.textContent=selected?clean(selected.detail,450)||"Проверь условия подключения.":"Не удалось получить подтверждение от NOVA. Можно открыть официальный источник.";
    if(ready)ready.textContent=orders?([clean(orders.label,100),clean(orders.detail,350)].filter(Boolean).join(" · ")): "Подключение не подтверждено; результат будет проверен при поиске.";
    const orderLinks=$("lead-order-source-links");
    if(orderLinks){orderLinks.replaceChildren();if(!business && orders?.available!==true){
      const links=Array.isArray(orders?.manual_links)?orders.manual_links.slice(0,4):[{url:"https://workspace.ru/tenders/",label:"Workspace"},{url:"https://freelance.ru/task",label:"Freelance.ru"}];
      for(const item of links){const a=link(item?.url,clean(item?.label,80)||"Открыть источник ↗");if(a)orderLinks.append(a);}
    }}
    if(cta)cta.textContent=!business?"Найти открытые заказы":selected?.action==="check"&&selected.state==="test_configured"?"Проверить API":
      selected?.available===true&&selected.action==="search"?"Найти компании":source.value==="osm"?"Проверить наличие данных":"Получить ссылку поиска";
  }
  function selectAndCheck(key){
    if(key!=="2gis"||sourceEntry(key)?.state!=="test_configured")return;
    if(active)return;
    source.value=key;invalidateResults();updateForm();
    if(form.reportValidity?.()===false){$("lead-niche")?.focus();return;}
    // A check only starts on this explicit user action; the metadata endpoint
    // itself never contacts 2GIS or a directory provider.
    form.requestSubmit?.();
  }
  function renderSourceOverview(data){
    const list=$("lead-source-list"),message=$("lead-source-status-message");if(!list||!message)return;
    list.replaceChildren();
    message.textContent=sourceConfig?clean(data?.note,220)||"Настройки получены от NOVA.": "Статус подключения не подтверждён.";
    for(const key of ["2gis","yandex_maps","yandex_services","osm"]){
      const entry=sourceEntry(key),meta=SOURCE_META[key];
      const row=elem("article","lead-source-item"),head=elem("div","lead-source-item-head");
      const badge=elem("span","lead-source-item-state",entry?clean(entry.label,80)||"Статус неизвестен":"Не подтверждён");
      badge.dataset.tone=entry?.available===true?"ready":entry?.state==="test_configured"?"test":"neutral";
      head.append(elem("b","",meta.name),badge);row.append(head);
      row.append(elem("p","",entry?clean(entry.detail,450)||"Проверь условия доступа.":"Автоматический доступ не подтверждён."));
      if(entry?.expires_at&&/^\d{4}-\d{2}-\d{2}$/.test(entry.expires_at))row.append(elem("p","","Срок демо-ключа по настройкам: "+entry.expires_at));
      if(entry?.state==="test_configured"&&entry.action==="check"){
        const b=elem("button","lead-manual-link","Проверить API 2ГИС");b.type="button";b.onclick=()=>selectAndCheck(key);row.append(b);
      }
      const manualLinks=Array.isArray(entry?.manual_links)?entry.manual_links.slice(0,4):[];
      if(!manualLinks.length&&meta.url)manualLinks.push({url:meta.url,label:"Открыть источник ↗"});
      for(const [index,item] of manualLinks.entries()){
        const a=link(item?.url,index===0?"Открыть источник ↗":clean(item?.label,80)||"Официальная информация ↗");
        if(a)row.append(a);
      }
      list.append(row);
    }
    updateSourceUI();
  }
  async function refreshSourceStatus(force=false){
    const hint=$("lead-source-status-message");if(!hint||sourceBusy)return;
    if(!force&&sourceCheckedAt&&Date.now()-sourceCheckedAt<15000)return;
    const init=typeof tg?.initData==="string"?tg.initData:"",url=statusEndpoint();
    if(!init||!url){sourceConfig=null;sourceCheckedAt=0;renderSourceOverview();hint.textContent=!init?"Открой Mini App из Telegram для статуса API.":"Сервер статуса не настроен.";return;}
    sourceBusy=true;hint.textContent="Проверяю настройки NOVA…";const c=new AbortController(),timer=setTimeout(()=>c.abort(),10000);
    try{
      const response=await fetch(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({init_data:init}),credentials:"omit",redirect:"error",cache:"no-store",referrerPolicy:"no-referrer",signal:c.signal});
      if(!response.ok){sourceConfig=null;sourceCheckedAt=0;renderSourceOverview();hint.textContent=response.status===401?"Открой Mini App заново из Telegram.":response.status===403?"Проверка недоступна для аккаунта.":"Не удалось получить статус. Не считаем источники подключёнными.";return;}
      const data=await response.json();if(!data?.sources||typeof data.sources!=="object"||Array.isArray(data.sources))throw new Error("invalid source status");
      sourceConfig=data.sources;sourceCheckedAt=Date.now();renderSourceOverview(data);
    }catch{sourceConfig=null;sourceCheckedAt=0;renderSourceOverview();hint.textContent="Не удалось обновить настройки. Источники не проверены.";}
    finally{sourceBusy=false;clearTimeout(timer);}
  }
  $("lead-source-refresh")?.addEventListener("click",()=>refreshSourceStatus(true));
  document.querySelectorAll('[data-screen-link="leads"]').forEach(el=>el.addEventListener("click",()=>refreshSourceStatus()));

  function updateForm(){
    const b=mode()==="business";$("lead-order-fields").hidden=b;$("lead-business-fields").hidden=!b;$("lead-query").required=!b;$("lead-niche").required=b;$("lead-city").required=b;
    for(const option of count.options){option.disabled=b&&Number(option.value)>5;option.hidden=option.disabled;}if(b&&Number(count.value)>5)count.value="5";
    $("lead-kind-note").textContent=b?"Компании из официального источника. Сайт в карточке и реальный интерес — разные вещи.":"Открытые заявки за последние 7 дней. Не включаем неподтверждённые или закрытые.";
    const companyManual=$("lead-manual-company");
    if(companyManual){companyManual.hidden=!b;if(!b){$("lead-company-name").value="";$("lead-company-category").value="";$("lead-company-observation").value="unknown";$("lead-company-draft").replaceChildren();$("lead-company-status").textContent="";resetCompanyDraft();}}
    manual.hidden=!(b&&source.value==="yandex_services");if(manual.hidden){pasted.value="";$("lead-pasted-draft").replaceChildren();$("lead-draft-status").textContent="";}
    updateSourceUI();
  }
  form.querySelectorAll('input[name="lead-kind"]').forEach(el=>el.addEventListener("change",()=>{active?.abort();seq++;active=null;search.disabled=false;state("");results.replaceChildren();clearDelivery();openSavedId="";updateForm();}));
  source.addEventListener("change",()=>{active?.abort();seq++;active=null;search.disabled=false;state("");results.replaceChildren();clearDelivery();openSavedId="";updateForm();});
  function invalidateResults(){active?.abort();seq++;active=null;search.disabled=false;state("");results.replaceChildren();clearDelivery();openSavedId="";}
  $("lead-website").addEventListener("change",invalidateResults);
  count.addEventListener("change",invalidateResults);
  for(const field of [$("lead-query"),$("lead-niche"),$("lead-city")])field.addEventListener("input",invalidateResults);
  form.onsubmit=async event=>{
    event.preventDefault();if(active)return;if(Date.now()<cooldown){state("Подожди несколько секунд перед новым поиском.","error");return;}results.replaceChildren();state("");clearDelivery();openSavedId="";
    const kind=mode(), n=Number(count.value), query=$("lead-query").value.trim(), niche=$("lead-niche").value.trim(),city=$("lead-city").value.trim();
    if(!Number.isInteger(n)||n<1||n>(kind==="orders"?10:5)||(kind==="orders"?(!query||query.length>150||privateText(query)):(!niche||!city||niche.length>80||city.length>80||privateText(niche+" "+city)))){state("Проверь поля: нужна тема или ниша и город без личных контактов и ключей.","error");return;}
    const init=typeof tg?.initData==="string"?tg.initData:"";if(!init){launchHelp();return;}
    const url=endpoint();if(!url){state("Адрес сервера поиска не настроен.","error");return;}
    const filter=$("lead-website").value;
    const request_id=typeof globalThis.crypto?.randomUUID==="function"?globalThis.crypto.randomUUID():undefined;
    const body=kind==="orders"?{init_data:init,kind,query,count:n,...(request_id?{request_id}:{})}:{init_data:init,kind,niche,city,count:n,source:source.value,missing_site:filter==="missing",website_filter:filter};
    const c=new AbortController();active=c;const id=++seq,timer=setTimeout(()=>c.abort(),110000);search.disabled=true;
    state(kind==="orders"?"Ищу открытые заявки. Это может занять до двух минут…":"Ищу компании по выбранным параметрам…","loading");
    if(kind==="orders")noteSearchStarted();
    try{const r=await fetch(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body),credentials:"omit",redirect:"error",cache:"no-store",referrerPolicy:"no-referrer",signal:c.signal});if(id!==seq)return;
      if(r.status===401){launchHelp();return;}if(r.status===403){state("Доступ к поиску не разрешён для аккаунта Telegram.","error");return;}if(r.status===429){cooldown=Date.now()+3000;let detail;try{detail=await r.json();}catch{}if(id!==seq)return;state(clean(detail?.error,200)||"Поиск уже выполняется или достигнут лимит. Попробуй позже.","error");return;}if(r.status===400){state("Сервер отклонил параметры. Проверь тему, город и количество.","error");return;}if(!r.ok){state("Сервер поиска пока недоступен. Результаты не подтверждены.","error");return;}
      const data=await r.json();if(id!==seq)return;
      if(r.status===202&&data?.status==="running"){state("Поиск уже выполняется. Следи за статусом в истории заказов.","loading");noteSearchStarted();refreshHistory();return;}
      if(!data||typeof data!=="object"||!Array.isArray(data.cards))throw Error("invalid response");
      render(data,kind);delivery(data,kind);
      if(kind==="orders"){openSavedId=typeof data.search_id==="string"?data.search_id:"";refreshHistory();}
      cooldown=0;
    }catch(e){if(id===seq)state(e.name==="AbortError"?"Не успел получить ответ. Проверь историю: заказ мог сохраниться на сервере.":"Не удалось получить данные с сервера. Результаты не подтверждены.","error");}
    finally{clearTimeout(timer);if(id===seq){active=null;search.disabled=false;}if(kind==="orders")refreshHistory();}
  };
  // Private notebook. Directory search cards never enter this code path.
  let companyEditor=null, companyRequest=null, companyBusy=false, companyRows=[], companyAuth="", companyDeleteId="";
  const uncertainCompanyDeliveries=new Set();
  const companyConsent=$("lead-company-consent"),companySave=$("lead-company-save"),companyHint=$("lead-companies-status"),companyList=$("lead-companies-list");
  const companyPrivate=s=>privateText(s)||/(?:mailto:|tel:|telegram\.me\/|\b[\w-]+(?:\.[\w-]+)+\.(?:ru|com|net|org)\b|\b[\w-]+\.(?:ru|com|net|org|рф)\b|bearer|secret key|паспорт|номер карты|[<>\p{Cf}])/iu.test(s);
  function companyEndpoint(){
    try{const base=endpoint();if(!base)return "";const u=new URL("/api/leads/companies",base);return u.origin===location.origin?u.href:"";}catch{return "";}
  }
  function companyPayload(){
    const name=$("lead-company-name").value.trim(),category=$("lead-company-category").value.trim(),observation=$("lead-company-observation").value,draft=companyEditor?.value?.trim()||"";
    if(!companyEditor||!companyConsent?.checked||!window.NOVACompanyDraft?.createCompanyDraft({name,category,observation}).ok||draft.length<2||draft.length>700||companyPrivate(draft))return null;
    return {name,category,observation,draft};
  }
  function syncCompanySave(){if(companySave)companySave.disabled=companyBusy||!companyPayload();}
  function resetCompanyDraft(){companyEditor=null;companyRequest=null;if(companyConsent)companyConsent.checked=false;syncCompanySave();}
  function clearCompanyAccess(){
    companyRows=[];companyAuth="";companyDeleteId="";uncertainCompanyDeliveries.clear();companyList?.replaceChildren();
    if(companyConsent)companyConsent.checked=false;
    companyRequest=null;syncCompanySave();
  }
  function companyState(value){
    return {not_sent:"Не отправлено",sent:"Отправлено в личный чат NOVA",pending:"Отправка не подтверждена; не повторяем",failed:"Отправка не подтверждена; не повторяем",unavailable:"Отправка недоступна"}[value]||"Статус отправки не подтверждён";
  }
  function validCompany(row){
    return row&&typeof row.id==="string"&&row.id.length<=100&&typeof row.name==="string"&&row.name.length<=100&&typeof row.category==="string"&&row.category.length<=80&&typeof row.draft==="string"&&row.draft.length<=700&&["unknown","existing","not_found"].includes(row.observation)&&!companyPrivate(row.name+" "+row.category+" "+row.draft);
  }
  function renderCompanies(){
    if(!companyList)return;companyList.replaceChildren();
    for(const row of companyRows){
      const card=elem("article","lead-history-item");
      card.append(elem("b","",row.name),elem("small","",row.category+" · "+({existing:"Ты открыл сайт",not_found:"Ты искал, но не нашёл сайт; отсутствие не доказано",unknown:"Сайт не проверен"}[row.observation])),elem("small","",displaySearchTime(row.created_at)),elem("small","",companyState(uncertainCompanyDeliveries.has(row.id)&&row.delivery_state==="not_sent"?"pending":row.delivery_state)),draftBox(row.draft,"Ручной черновик"));
      const send=elem("button","","Отправить себе в чат");send.type="button";send.disabled=companyBusy||row.delivery_state!=="not_sent"||uncertainCompanyDeliveries.has(row.id);
      send.onclick=()=>companyAction("deliver",{id:row.id});card.append(send);
      if(companyDeleteId===row.id&&!companyBusy&&row.delivery_state!=="pending"){
        const warning=elem("p","lead-note","Удалится только эта запись в Mini App. Копии, уже отправленные в твой чат, останутся.");
        const confirm=elem("button","","Да, удалить запись");confirm.type="button";
        confirm.onclick=()=>companyDeleteId===row.id?companyAction("delete",{id:row.id}):undefined;
        const cancel=elem("button","","Отмена");cancel.type="button";
        cancel.onclick=()=>{companyDeleteId="";renderCompanies();};
        card.append(warning,confirm,cancel);
      }else{
        const remove=elem("button","","Удалить из NOVA");remove.type="button";
        remove.disabled=companyBusy||row.delivery_state==="pending";
        remove.onclick=()=>{if(remove.disabled)return;companyDeleteId=row.id;renderCompanies();};
        card.append(remove);
      }
      companyList.append(card);
    }
  }
  async function companyAction(action,payload={}){
    if(companyBusy||!companyHint)return;
    const init=typeof tg?.initData==="string"?tg.initData:"",url=companyEndpoint();
    if(!init||!url){clearCompanyAccess();companyHint.textContent="Открой Mini App из Telegram на сервере NOVA.";return;}
    if(companyAuth&&companyAuth!==init){clearCompanyAccess();companyHint.textContent="Сеанс изменился, обнови список.";return;}
    if(action==="deliver"&&(!companyRows.some(row=>row.id===payload.id&&row.delivery_state==="not_sent")||uncertainCompanyDeliveries.has(payload.id)))return;
    if(action==="delete"&&(companyDeleteId!==payload.id||!companyRows.some(row=>row.id===payload.id&&row.delivery_state!=="pending")))return;
    companyDeleteId="";
    companyBusy=true;syncCompanySave();renderCompanies();
    companyHint.textContent=action==="save"?"Сохраняю…":action==="deliver"?"Отправляю только тебе…":action==="delete"?"Удаляю выбранную запись…":"Загружаю мои компании…";
    const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),15000);
    try{
      const response=await fetch(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({init_data:init,action,...payload}),credentials:"omit",redirect:"error",cache:"no-store",referrerPolicy:"no-referrer",signal:controller.signal});
      if(tg?.initData!==init){clearCompanyAccess();companyHint.textContent="Сеанс изменился, открой приложение заново.";return;}
      if(response.status===401||response.status===403){clearCompanyAccess();companyHint.textContent="Доступ к моим компаниям не подтверждён. Открой Mini App заново.";return;}
      if(action==="delete"&&response.status===409){companyHint.textContent="Дождись завершения отправки себе и обнови список.";return;}
      if(!response.ok)throw Error("rejected");
      const data=await response.json();if(tg?.initData!==init){clearCompanyAccess();companyHint.textContent="Сеанс изменился.";return;}
      companyAuth=init;
      if(action==="list"){
        if(!Array.isArray(data?.companies))throw Error("invalid");
        companyRows=data.companies.slice(0,10).filter(validCompany);
        companyHint.textContent=companyRows.length?"Сохранённые ручные заметки.":"Мои компании пока пусты.";
      }else if(action==="delete"){
        if(data?.deleted!==true||data.id!==payload.id)throw Error("invalid deletion");
        companyRows=companyRows.filter(row=>row.id!==payload.id);
        uncertainCompanyDeliveries.delete(payload.id);
        if(companyRequest?.id===payload.id){
          $("lead-company-draft").replaceChildren();$("lead-company-status").textContent="Запись удалена. Если нужна новая, подготовь черновик заново.";resetCompanyDraft();
        }
        companyHint.textContent="Запись удалена из Mini App. Копия в чате не затронута.";
      }else{
        if(!validCompany(data?.company))throw Error("invalid");
        const row=data.company;
        companyRows=[row,...companyRows.filter(x=>x.id!==row.id)].slice(0,10);
        companyHint.textContent=action==="save"?"Сохранено в NOVA.":companyState(row.delivery_state);
      }
    }catch{
      if(tg?.initData!==init){clearCompanyAccess();companyHint.textContent="Сеанс изменился.";return;}
      if(action==="deliver"){uncertainCompanyDeliveries.add(payload.id);companyRows=companyRows.map(row=>row.id===payload.id?{...row,delivery_state:"pending"}:row);}
      companyHint.textContent=action==="deliver"?"Отправка не подтверждена. Не повторяй; проверь свой чат и обнови список.":action==="save"?"Сохранение не подтверждено. Можно повторить сохранение того же текста.":action==="delete"?"Удаление не подтверждено. Обнови список, прежде чем повторять.":"Не удалось обновить список. Попробуй позже.";
    }finally{clearTimeout(timer);companyBusy=false;renderCompanies();syncCompanySave();}
  }
  companyConsent?.addEventListener("change",syncCompanySave);
  if(companySave)companySave.onclick=()=>{
    if(companyBusy)return;const payload=companyPayload();if(!payload)return;
    const signature=JSON.stringify(payload);
    if(companyRequest?.signature!==signature){
      if(typeof globalThis.crypto?.randomUUID!=="function"){companyHint.textContent="Этот браузер не поддерживает безопасное сохранение.";return;}
      companyRequest={signature,id:globalThis.crypto.randomUUID()};
    }
    return companyAction("save",{...payload,request_id:companyRequest.id});
  };
  $("lead-companies-refresh")?.addEventListener("click",()=>companyAction("list"));
  document.querySelectorAll('[data-screen-link="leads"]').forEach(el=>el.addEventListener("click",()=>companyAction("list")));
  document.addEventListener?.("visibilitychange",()=>{if(document.visibilityState==="visible"&&$("screen-leads")?.classList.contains("active"))companyAction("list");});
  for(const field of [$("lead-company-name"),$("lead-company-category"),$("lead-company-observation")]) {
    field?.addEventListener(field.tagName==="SELECT"?"change":"input",()=>{
      $("lead-company-draft").replaceChildren();$("lead-company-status").textContent="";resetCompanyDraft();
    });
  }
  const manualCompanyButton=$("lead-company-make-draft");
  if(manualCompanyButton)manualCompanyButton.onclick=()=>{
    const box=$("lead-company-draft"), output=$("lead-company-status");box.replaceChildren();resetCompanyDraft();
    const name=$("lead-company-name").value.trim(),category=$("lead-company-category").value.trim();
    if(mode()!=="business"||name.length<2||category.length<2||privateText(name+" "+category)){
      output.textContent="Укажи название публичной организации и её нишу без личных контактов и ссылок.";return;
    }
    const observation=$("lead-company-observation").value;
    const result=window.NOVACompanyDraft?.createCompanyDraft({name,category,observation});
    if(!result?.ok){output.textContent=result?.error||"Не удалось подготовить локальный черновик.";return;}
    output.textContent="Локальный непроверенный черновик. Отредактируй его перед сохранением. Интерес компании и согласие на обращение не подтверждены.";
    const area=elem("div","lead-draft"), editor=elem("textarea","",result.text);editor.value=result.text;editor.maxLength=700;editor.rows=5;editor.setAttribute?.("aria-label","Редактируемый черновик");companyEditor=editor;
    editor.addEventListener("input",syncCompanySave);
    const copy=elem("button","lead-manual-link","Скопировать отклик");copy.type="button";copy.onclick=()=>copyDraft(editor.value,copy);
    const download=elem("button","lead-manual-link","Скачать черновик .txt");download.type="button";download.onclick=()=>{
      try{const url=URL.createObjectURL(new Blob([editor.value+"\n"],{type:"text/plain;charset=utf-8"}));const a=elem("a","","");a.href=url;a.download="nova-draft.txt";a.click();setTimeout(()=>URL.revokeObjectURL(url),30000);download.textContent="Если браузер поддерживает загрузку, файл появится в загрузках";}
      catch{download.textContent="Не удалось скачать. Скопируй черновик вручную.";}
    };
    const choices=elem("div","lead-history-export-actions"), choiceLabel=elem("small","","Варианты для согласованного общения. Выбор заменит текущий текст в редакторе.");
    for(const variant of (result.variants||[])){
      const button=elem("button","lead-manual-link",variant.label);button.type="button";
      button.setAttribute?.("aria-pressed",String(variant.id==="short"));
      button.onclick=()=>{
        if(companyBusy||companyEditor!==editor)return;
        editor.value=variant.text;
        for(const peer of choices.children)peer.setAttribute?.("aria-pressed",String(peer===button));
        syncCompanySave();
      };choices.append(button);
    }
    area.append(elem("b","lead-index","Ручной черновик (без ИИ)"),editor,choiceLabel,choices,copy,download);box.append(area);syncCompanySave();
  };
  $("lead-make-draft").onclick=()=>{const output=$("lead-draft-status"),box=$("lead-pasted-draft");box.replaceChildren();const text=pasted.value.trim();if(manual.hidden||text.length<12||text.length>700||privateText(text)){output.textContent="Вставь описание публичной задачи от 12 до 700 символов без личных данных, ссылок и ключей.";return;}
    const normalized=text.replace(/\s+/g," "),raw=normalized.slice(0,115),excerpt=normalized.length>115?(raw.lastIndexOf(" ")>55?raw.slice(0,raw.lastIndexOf(" "))+"…":raw+"…"):raw;
    output.textContent="Локальный черновик по твоему тексту (без ИИ). Проверь и откликнись вручную.";
    box.append(draftBox("Здравствуйте! Вижу вашу задачу: «"+excerpt+"». Подскажите, какой результат важно получить в первой версии и какие материалы уже есть?","Локальный черновик",true));};
  updateForm();
  renderSourceOverview();
})();
