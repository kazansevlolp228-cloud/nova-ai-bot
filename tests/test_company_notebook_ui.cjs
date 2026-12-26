"use strict";
const {test}=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs"),vm=require("node:vm"),path=require("node:path");
const {createCompanyDraft}=require("../miniapp/company-draft.js");
const source=fs.readFileSync(path.join(__dirname,"../miniapp/leads.js"),"utf8");
const fixtureRecord={id:"f33af7c0-b1a0-4d64-9e45-6e91b12aa120",name:"Вектор",category:"шиномонтаж",observation:"unknown",draft:"Здравствуйте! Обсудим удобную запись?",created_at:"2026-12-26T04:30:00Z",delivery_state:"not_sent"};
class El{
  constructor(tagName="DIV"){this.tagName=tagName;this.textContent="";this.value="";this.children=[];this.handlers={};this.hidden=false;this.checked=false;this.options=[];this.dataset={};this.style={};this.classList={contains:()=>true};}
  append(...x){this.children.push(...x)} replaceChildren(){this.children=[]}
  addEventListener(n,f){(this.handlers[n]??=[]).push(f)} setAttribute(){} focus(){} select(){}
  after(x){this.afterNode=x;this.afterCount=(this.afterCount||0)+1;}
  remove(){this.removed=true;}
}
function setup({init="signed-fixture",responses=[],clipboard,copyTimers}={}){
  const nodes={},$=id=>nodes[id]??(nodes[id]=new El()),calls=[];
  $("lead-form").querySelector=()=>({value:"business"});$("lead-form").querySelectorAll=()=>[];$("lead-count").value="5";
  $("lead-source").value="osm";$("lead-company-observation").value="unknown";
  let ids=0;
  const tg={initData:init},win={Telegram:{WebApp:tg},NOVACompanyDraft:{createCompanyDraft}};
  const ctx={window:win,document:{getElementById:$,createElement:n=>new El(n.toUpperCase()),querySelector:()=>({content:"/api/leads"}),querySelectorAll:()=>[],addEventListener(){}},
    navigator:clipboard?{clipboard}:{},location:{origin:"https://bot-1796828105-5685-finux2.bothost.tech"},URL,AbortController,JSON,Date,Intl,Number,Blob,
    crypto:{randomUUID:()=>{ids++;return fixtureRecord.id;}},setTimeout:(fn,delay)=>{if(delay===2000&&copyTimers)copyTimers.push(fn);return 0;},clearTimeout(){},fetch:async(url,params)=>{
      calls.push({url,params:JSON.parse(params.body)});
      const next=responses.shift();if(next instanceof Error)throw next;
      if(typeof next==="function")return next();
      const status=next?.status??200;return {status,ok:status===200,json:async()=>next?.data};
    }};
  vm.runInNewContext(source,ctx);
  const generate=()=>{$("lead-company-name").value="Вектор";$("lead-company-category").value="шиномонтаж";$("lead-company-make-draft").onclick();const editor=$("lead-company-draft").children[0].children.find(e=>e.tagName==="TEXTAREA");editor.value=fixtureRecord.draft;editor.handlers.input[0]();$("lead-company-consent").checked=true;$("lead-company-consent").handlers.change[0]();};
  const getSend=()=>$("lead-companies-list").children[0].children.find(e=>e.textContent==="Отправить себе в чат");
  return {$,calls,tg,generate,getSend,refresh:()=>$("lead-companies-refresh").handlers.click[0](),save:()=>$("lead-company-save").onclick(),countIds:()=>ids};
}
test("manual save explicit; duplicate click suppressed; same request on failure; list restores on new Mini App",async()=>{
  let resolve;
  const a=setup({responses:[()=>new Promise(r=>resolve=r),{data:{company:fixtureRecord}},{data:{company:fixtureRecord}}]});
  a.generate();assert.equal(a.calls.length,0);
  assert.equal(a.$("lead-company-save").disabled,false);
  const pending=a.save();a.save();assert.equal(a.calls.length,1);
  resolve({status:503,ok:false});await pending;
  await a.save();assert.equal(a.calls[0].params.request_id,a.calls[1].params.request_id);assert.equal(a.countIds(),1);
  assert.equal(a.calls[1].params.action,"save");assert.equal(a.calls[1].params.draft,fixtureRecord.draft);
  assert.equal(a.calls[1].url,"https://bot-1796828105-5685-finux2.bothost.tech/api/leads/companies");
  assert.equal(a.getSend().disabled,false);assert.equal(a.calls.length,2);
  await a.save();assert.equal(a.calls[2].params.request_id,a.calls[1].params.request_id);
  const b=setup({responses:[{data:{companies:[fixtureRecord],note:""}}]});await b.refresh();
  assert.equal(b.$("lead-companies-list").children.length,1);assert.equal(b.calls[0].params.action,"list");assert.equal(b.getSend().disabled,false);
});
test("explicit private delivery only; uncertain send never repeats in same session; authorization denial clears saved data",async()=>{
  const a=setup({responses:[{data:{companies:[fixtureRecord]}},Error("network"),{data:{companies:[fixtureRecord]}},{status:403}]});
  await a.refresh();const send=a.getSend();await send.onclick();assert.equal(a.calls[1].params.action,"deliver");assert.equal(a.calls[1].params.id,fixtureRecord.id);assert.equal(a.getSend().disabled,true);
  await a.refresh();assert.equal(a.getSend().disabled,true);await a.getSend().onclick();assert.equal(a.calls.length,3);
  await a.refresh();assert.equal(a.$("lead-companies-list").children.length,0);
});
test("unsigned, edited contact and stale session rejected; no automatic sending",async()=>{
  const a=setup({init:""});a.generate();await a.save();assert.equal(a.calls.length,0);
  const b=setup();b.generate();const editor=b.$("lead-company-draft").children[0].children.find(e=>e.tagName==="TEXTAREA");editor.value="https://example.com";editor.handlers.input[0]();assert.equal(b.$("lead-company-save").disabled,true);await b.save();assert.equal(b.calls.length,0);
  let resolve;const c=setup({responses:[()=>new Promise(r=>resolve=r)]});const pending=c.refresh();c.tg.initData="different-fixture";resolve({status:200,ok:true,json:async()=>({companies:[fixtureRecord]})});await pending;assert.equal(c.$("lead-companies-list").children.length,0);
});
test("delete requires explicit selected-card confirmation; cancel does nothing and reopen stays empty",async()=>{
  const keep={...fixtureRecord,id:"468a9cfb-ee24-4d08-9c88-a1bcd2db999f",name:"Тест Сервис"};
  const a=setup({responses:[{data:{companies:[fixtureRecord,keep]}},{data:{deleted:true,id:fixtureRecord.id}}]});
  await a.refresh();
  const button=(label,index=0)=>a.$("lead-companies-list").children[index].children.find(e=>e.textContent===label);
  button("Удалить из NOVA").onclick();
  assert.equal(a.calls.length,1);
  assert.ok(a.$("lead-companies-list").children[0].children.some(e=>e.textContent.includes("Копии, уже отправленные в твой чат, останутся")));
  button("Отмена").onclick();assert.equal(a.calls.length,1);
  assert.equal(button("Да, удалить запись"),undefined);
  button("Удалить из NOVA").onclick();await button("Да, удалить запись").onclick();
  assert.equal(a.calls.length,2);
  assert.equal(a.calls[1].params.action,"delete");assert.equal(a.calls[1].params.id,fixtureRecord.id);
  assert.equal(a.$("lead-companies-list").children.length,1);
  assert.equal(a.$("lead-companies-list").children[0].children[0].textContent,keep.name);
  const reopened=setup({responses:[{data:{companies:[keep]}}]});await reopened.refresh();
  assert.equal(reopened.$("lead-companies-list").children.length,1);
  assert.equal(reopened.$("lead-companies-list").children[0].children[0].textContent,keep.name);
});
test("pending send forbids deletion; rejected auth wipes list and never deletes blindly",async()=>{
  const a=setup({responses:[{data:{companies:[{...fixtureRecord,delivery_state:"pending"}]}}]});await a.refresh();
  const remove=a.$("lead-companies-list").children[0].children.find(e=>e.textContent==="Удалить из NOVA");
  assert.equal(remove.disabled,true);remove.onclick();assert.equal(a.calls.length,1);
  const b=setup({responses:[{data:{companies:[fixtureRecord]}},{status:403}]});await b.refresh();
  const btn=label=>b.$("lead-companies-list").children[0].children.find(e=>e.textContent===label);
  btn("Удалить из NOVA").onclick();await btn("Да, удалить запись").onclick();
  assert.equal(b.$("lead-companies-list").children.length,0);
});


test("clipboard denial uses one selector, reflects user edits, and recovers without extra requests",async()=>{
  const copied=[],copyTimers=[];let denied=true;
  const a=setup({copyTimers,clipboard:{writeText:async text=>{if(denied)throw Error("blocked");copied.push(text);}}});
  a.generate();
  const area=a.$("lead-company-draft").children[0];
  const editor=area.children.find(el=>el.tagName==="TEXTAREA");
  const button=area.children.find(el=>el.textContent==="Скопировать отклик");
  await button.onclick();const preview=button.afterNode;
  assert.equal(preview.value,editor.value);assert.equal(button.afterCount,1);
  assert.equal(button.textContent,"Выдели и скопируй текст вручную");
  editor.value="Обновлённый черновик";
  await button.onclick();assert.equal(button.afterCount,1);assert.equal(button.afterNode,preview);
  assert.equal(preview.value,editor.value);
  denied=false;await button.onclick();assert.equal(preview.removed,true);
  assert.deepEqual(copied,[editor.value]);assert.equal(button.textContent,"Скопировано");
  copyTimers.at(-1)();assert.equal(button.textContent,"Скопировать отклик");
  assert.equal(a.calls.length,0);
});

test("a second copy click while clipboard is busy does not repeat the write",async()=>{
  let resolve,writes=0;
  const a=setup({clipboard:{writeText:()=>{writes++;return new Promise(r=>resolve=r);}}});
  a.generate();const button=a.$("lead-company-draft").children[0].children.find(el=>el.textContent==="Скопировать отклик");
  const pending=button.onclick();await button.onclick();assert.equal(writes,1);
  resolve();await pending;assert.equal(button.textContent,"Скопировано");assert.equal(a.calls.length,0);
});
