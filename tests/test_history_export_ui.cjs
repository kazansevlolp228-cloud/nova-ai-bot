/* Offline DOM adapter for saved-order TXT export. No Telegram/network calls. */
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const script=fs.readFileSync(path.join(__dirname,"../miniapp/leads.js"),"utf8");

class Element{
  constructor(tag="div"){
    this.tagName=tag;this.textContent="";this.value="";this.children=[];this.handlers={};this.hidden=false;this.checked=false;
    this.dataset={};this.classList={contains:()=>true};this.style={};if(tag==="a")this.download="";
  }
  append(...x){this.children.push(...x)} appendChild(x){this.append(x);return x}
  replaceChildren(){this.children=[]}
  addEventListener(n,f){(this.handlers[n]??=[]).push(f)}
  setAttribute(){} scrollIntoView(){} focus(){} select(){} remove(){}
  click(){this.clicked=true}
}
const result={summary:"1 открытый заказ",cards:[{
  title:"Сайт музея",status:"open",url:"https://freelance.ru/task/view/123?tracking=private",
  evidence:"Каталог экспонатов; call +7 (999) 123-45-67; info@example.invalid",
  problem:"Создание сайта",solution:"Каталог и форма",draft:"Здравствуйте, обсудим каталог? @private_user",
  source:"freelance.ru",published_at:"2026-12-25",budget:"По договорённости",
},{
  title:"Справочная организация",status:"open",url:"https://2gis.ru/firm/123",
  draft:"Не экспортировать организацию"
},{
  title:"Закрытый заказ",status:"closed",url:"https://freelance.ru/task/view/124",draft:"Не экспортировать закрытое"
}]};
const history={
  history:[
    {search_id:"private-search-id-A",created_at:"2026-12-25T18:00:00+05:00",status:"done",delivery_state:"sent",result},
    {search_id:"private-search-id-B",created_at:"2026-12-25T17:00:00Z",status:"running",delivery_state:"pending",result},
    {search_id:"private-search-id-C",created_at:"2026-12-25T17:00:00",status:"done",delivery_state:"sent",result:{summary:"Без часового пояса",cards:[{...result.cards[0],url:"https://freelance.ru/task/view/125"}]}},
  ]
};
function setup({auth=true,deny=false,download=true,clipboard=true,historyResponses=[]}={}){
  const nodes={},$=id=>nodes[id]??(nodes[id]=new Element());
  const orders=new Element("input"),business=new Element("input");orders.value="orders";business.value="business";business.checked=true;
  $("lead-form").querySelector=q=>q.includes('value="orders"')?orders:(orders.checked?orders:business);
  $("lead-form").querySelectorAll=()=>[orders,business];$("lead-count").value="2";$("lead-count").options=[{value:"2"}];
  $("lead-source").value="osm";$("lead-website").value="all";$("lead-query").value="сайты";
  $("lead-history-export").disabled=true;$("lead-history-copy").disabled=true;
  const nav=new Element("button"),calls=[],blobs=[],copied=[]; const body=new Element("body");
  const timers=new Map();let timerId=0,now=Date.now();
  const FakeDate=class extends Date{static now(){return now;}};
  const runPoll=async()=>{const entry=[...timers].find(([,v])=>v.delay===3000);assert(entry,"history poll must remain scheduled");const [id,{fn}]=entry;timers.delete(id);await fn();await tick();};
  const FakeURL=class extends URL {
    static createObjectURL(blob){if(!download)throw Error("unsupported");blobs.push(blob);return "blob:test-only";}
    static revokeObjectURL(){}
  };
  const ctx={window:{Telegram:{WebApp:{initData:auth?"SIGNED_TEST_ONLY":""}}},document:{getElementById:$,createElement:n=>new Element(n),body,
    querySelector:()=>({content:"/api/leads"}),querySelectorAll:()=>[nav],addEventListener:()=>{},visibilityState:"visible"},
    navigator:clipboard?{clipboard:{writeText:async text=>copied.push(text)}}:{},location:{origin:"https://bot-1796828105-5685-finux2.bothost.tech"},URL:FakeURL,AbortController,JSON,Date:FakeDate,Intl,Number,Blob,
    setTimeout:(fn,delay)=>{const id=++timerId;timers.set(id,{fn,delay});return id;},clearTimeout:id=>timers.delete(id),fetch:async(url,params)=> {
      calls.push({url,params:JSON.parse(params.body)});
      if(url.endsWith("/history")){const next=historyResponses.shift();if(next instanceof Error)throw next;const status=next?.status??(deny?403:200);return {ok:status===200,status,json:async()=>next?.data??history};}
      return {ok:true,status:200,json:async()=>({sources:{}})};
    }};
  vm.runInNewContext(script,ctx);
  return {$,nav,calls,blobs,body,copied,timers,runPoll,advance:ms=>{now+=ms;}};
}
const tick=()=>new Promise(r=>setImmediate(r));
const tree=e=>[e,...e.children.flatMap(tree)];

(async()=>{
  const a=setup();assert.equal(a.$("lead-history-export").disabled,true);assert.equal(a.$("lead-history-copy").disabled,true);
  for(const f of a.nav.handlers.click)await f();await tick();
  assert.equal(a.$("lead-history-export").disabled,false);assert.equal(a.$("lead-history-copy").disabled,false);
  const items=tree(a.$("lead-history-list"));
  assert(items.some(e=>/GMT|UTC|ГМТ|\+\d/.test(e.textContent)));
  assert(items.some(e=>e.textContent.includes("Время поиска не подтверждено")));
  const before=a.calls.length;
  for(const fn of a.$("lead-history-export").handlers.click)fn();
  assert.equal(a.calls.length,before,"export must not fetch or send");
  assert.equal(a.blobs.length,1);
  const text=await a.blobs[0].text();
  assert(text.includes("2026-12-25T13:00:00.000Z (UTC)"));
  assert(text.includes("время не подтверждено"));
  assert(text.includes("на момент поиска отклики принимались"));
  assert(text.includes("Сайт музея")&&text.includes("Здравствуйте, обсудим каталог?"));
  assert(text.includes("https://freelance.ru/task/view/123")&&!text.includes("tracking=private"));
  for(const privateText of ["private-search-id","SIGNED_TEST_ONLY","private_user","info@example","999) 123","2gis.ru","Справочная организация","Закрытый заказ"]){
    assert(!text.includes(privateText),privateText);
  }
  await a.$("lead-history-copy").handlers.click[0]();
  assert.equal(a.copied.length,1);assert.equal(a.copied[0],text.replace(/^\ufeff/,""));
  assert.equal(a.calls.length,before);assert.equal(a.blobs.length,1);
  assert(a.$("lead-history-export-status").textContent.includes("скопирована"));
  const singles=items.filter(e=>e.textContent==="Скачать этот поиск .txt");
  assert.equal(singles.length,2);
  singles[0].onclick();assert.equal(a.blobs.length,2);
  const single=await a.blobs[1].text();assert(single.includes("view/123")&&!single.includes("view/125"));
  assert.equal(a.calls.length,before);
  const b=setup({download:false,clipboard:false});for(const f of b.nav.handlers.click)await f();await tick();
  b.$("lead-history-export").handlers.click[0]();
  assert(b.$("lead-history-export-status").textContent.includes("скопировать"));
  assert(tree(b.$("lead-history-export-fallback")).some(e=>e.tagName==="textarea"&&e.value.includes("Сайт музея")));
  await b.$("lead-history-copy").handlers.click[0]();
  assert(b.$("lead-history-export-status").textContent.includes("вручную"));
  assert.equal(tree(b.$("lead-history-export-fallback")).filter(e=>e.tagName==="textarea").length,1);
  assert(b.copied.length===0);
  const c=setup({auth:false});for(const f of c.nav.handlers.click)await f();await tick();
  assert.equal(c.calls.length,0);assert.equal(c.$("lead-history-export").disabled,true);assert.equal(c.$("lead-history-copy").disabled,true);
  const d=setup({deny:true});for(const f of d.nav.handlers.click)await f();await tick();
  assert.equal(d.$("lead-history-export").disabled,true);assert.equal(d.$("lead-history-copy").disabled,true);
  assert.equal(d.$("lead-history-list").children.length,0);
  // A transient failure during bounded progress polling must not strand the
  // current history or stop checking for the completed server-side result.
  const recovered={history:[{...history.history[0],result:{...result,summary:"Результат сохранён после сбоя"}}]};
  for(const transient of [{status:503},new Error("offline")]){
    const e=setup({historyResponses:[{data:history},transient,{data:recovered}]});
    for(const f of e.nav.handlers.click)await f();await tick();
    assert.equal(e.$("lead-history-copy").disabled,false);
    await e.runPoll();
    assert(e.$("lead-history-status").textContent.includes("Повторная проверка"));
    assert.equal(e.$("lead-history-copy").disabled,false,"preserve displayed authenticated history on transient failure");
    await e.runPoll();
    assert(tree(e.$("lead-history-list")).some(el=>el.textContent.includes("Результат сохранён после сбоя")));
    assert(![...e.timers.values()].some(t=>t.delay===3000),"stop polling once server has finished");
    assert.equal(e.calls.filter(c=>c.url.endsWith("/history")).length,3);
  }
  const expired=setup({historyResponses:[{data:history},{status:503}]});
  for(const f of expired.nav.handlers.click)await f();await tick();
  expired.advance(120000);await expired.runPoll();
  assert(![...expired.timers.values()].some(t=>t.delay===3000),"stop retries when bounded poll budget expires");
  assert(!expired.$("lead-history-status").textContent.includes("Повторная проверка"));
  assert.equal(expired.calls.filter(c=>c.url.endsWith("/history")).length,1,"expired callback must not perform an extra fetch");
  const limited=setup({historyResponses:[{data:history},{status:429}]});
  for(const f of limited.nav.handlers.click)await f();await tick();await limited.runPoll();
  assert(![...limited.timers.values()].some(t=>t.delay===3000),"do not automatically retry rate-limited history");
  assert(limited.$("lead-history-status").textContent.includes("лимит"));
  assert.equal(limited.$("lead-history-copy").disabled,false);
  const revoked=setup({historyResponses:[{data:history},{status:403}]});
  for(const f of revoked.nav.handlers.click)await f();await tick();
  tree(revoked.$("lead-history-list")).find(el=>el.textContent==="Открыть сохранённые результаты →").onclick();
  assert(revoked.$("lead-results").children.length>0);await revoked.runPoll();
  assert.equal(revoked.$("lead-history-list").children.length,0);
  assert.equal(revoked.$("lead-results").children.length,0,"clear an opened history result on authorization denial");
  assert.equal(revoked.$("lead-history-copy").disabled,true);
  assert(![...revoked.timers.values()].some(t=>t.delay===3000),"do not retry on authorization denial");
  console.log("PASS history TXT and clipboard: authenticated saved orders only, UTC export, local zone label, full draft, redact contacts, no fetch, manual fallback, unsigned/forbidden blocked, transient polling recovery, expiry and auth-denial clearing");
})().catch(err=>{console.error(err);process.exit(1)});
