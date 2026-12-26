"use strict";
const {test}=require("node:test");
const assert=require("node:assert/strict");
const {createCompanyDraft}=require("../miniapp/company-draft.js");
const make=(category,observation="unknown",name="Вектор")=>createCompanyDraft({name,category,observation});
test("different niches produce specific suggestions",()=>{
  const tyre=make("шиномонтаж"),clean=make("клининговая компания"),beauty=make("салон красоты");
  assert(tyre.ok&&clean.ok&&beauty.ok);
  assert.match(tyre.text,/диаметра колёс/);
  assert.match(clean.text,/калькулятор уборки по площади/);
  assert.match(beauty.text,/выбором услуги и свободного времени/);
  assert.equal(new Set([tyre.text,clean.text,beauty.text]).size,3);
  assert([tyre,clean,beauty].every(r=>r.text.includes("Вектор")));
});
test("unknown niche stays generic, no guess",()=>{
  const result=make("Ремонт музыкальных инструментов");
  assert.equal(result.niche,"unknown");
  assert.match(result.text,/сайт или удобную форму заявки/);
  assert.doesNotMatch(result.text,/колёс|уборки|бронирован/);
});
test("only explicit observation can refer to an existing site, not-found isn't absence",()=>{
  const existing=make("шиномонтаж","existing");
  const missing=make("шиномонтаж","not_found");
  const unknown=make("шиномонтаж");
  assert.match(existing.text,/добавить на сайт/);
  assert.doesNotMatch(missing.text,/сайта нет|нет сайта|не наш[её]л|отсутствует сайт|добавить на сайт/);
  assert.equal(missing.text,unknown.text);
  assert.equal(make("шиномонтаж","missing").ok,false);
});
test("only public bounded labels, no contact, links, secrets or markup",()=>{
  for(const name of ["ИП Иванов Иван Иванович","Иванов Иван Иванович","Иван Иванов","Мастерская +79990000000","user@example.com","https://example.com","<img src=x>","Вектор\nдругая задача","Вектор\u202e","Пароль qwerty","X".repeat(101)]) {
    const r=make("клининг","unknown",name);
    assert.equal(r.ok,false,name); assert.equal(r.text,"");
  }
  assert.equal(make("клининг @someone").ok,false);
  assert.equal(make("салон красоты","unknown","Студия «Линия»").ok,true);
});
test("drafts never assert problems, commercial outcome or interest",()=>{
  for (const cat of ["СТО","кафе","салон красоты","клининг","шиномонтаж","магазин одежды","школа","бассейн","Неизвестная ниша"]){
    for(const obs of ["unknown","existing","not_found"]){
      const r=make(cat,obs);
      assert(r.ok);assert.match(r.text,/\?/);
      assert.doesNotMatch(r.text,/гарантир|бесплатно|потеряли|теряете|у вас нет|\d+%|рубле|₽|увеличим выручку|Ваши клиенты жалуются/i);
    }
  }
});

test("three local variants are niche-specific and do not invent problems or prices",()=>{
  for(const cat of ["шиномонтаж","клининг","салон красоты","ремонт музыкальных инструментов"]){
    const result=make(cat);
    assert.equal(result.variants.length,3);assert.equal(result.variants[0].text,result.text);
    assert.equal(new Set(result.variants.map(v=>v.text)).size,3);
    for(const v of result.variants){assert(v.text.length<=700);assert.match(v.text,/Вектор/);assert.match(v.text,/\?/);assert.doesNotMatch(v.text,/нет сайта|теряете|гарантир|\d+%|₽/i);}
  }
  assert.equal(make("шиномонтаж","unknown","Иван").ok,false);
});

test("Mini App one-company submit handler is local and clears old draft after edits",()=>{
  const fs=require("node:fs"),vm=require("node:vm"),path=require("node:path");
  class El {
    constructor(tagName="DIV"){this.tagName=tagName;this.listeners={};this.children=[];this.value="";this.textContent="";this.options=[];this.dataset={};}
    addEventListener(type,fn){this.listeners[type]=fn;}
    replaceChildren(...children){this.children=children;}
    append(...children){this.children.push(...children);}
    querySelector(){return {value:"business"};}
    querySelectorAll(){return [];}
    text(){return [this.textContent,...this.children.map(e=>e.text())].filter(Boolean).join(" ");}
  }
  const html=fs.readFileSync(path.join(__dirname,"../miniapp/index.html"),"utf8");
  assert(html.indexOf("company-draft.js?")<html.indexOf("leads.js?"));
  assert.match(html,/id="lead-company-observation"/);
  const elements=Object.fromEntries([...html.matchAll(/<([a-z]+)[^>]*\bid="([^"]+)"/gi)].map(m=>[m[2],new El(m[1].toUpperCase())]));
  elements["lead-source"].value="osm";elements["lead-company-observation"].value="unknown";
  let calls=0;
  const sandbox={document:{getElementById:id=>elements[id],createElement:t=>new El(t.toUpperCase()),querySelectorAll:()=>[],addEventListener(){}},
      fetch:()=>{calls++;throw Error("Network cannot be used in a one-company draft");}};
  sandbox.window=sandbox;
  vm.createContext(sandbox);
  for(const name of ["company-draft.js","leads.js"])vm.runInContext(fs.readFileSync(path.join(__dirname,"../miniapp",name),"utf8"),sandbox);
  const btn=elements["lead-company-make-draft"],box=elements["lead-company-draft"],name=elements["lead-company-name"],cat=elements["lead-company-category"],observation=elements["lead-company-observation"];
  assert.equal(elements["lead-manual-company"].hidden,false);
  name.value="Вектор";cat.value="шиномонтаж";
  btn.onclick();assert.match(box.text(),/Вектор.*диаметра колёс/);assert.equal(box.children.length,1);
  const generated=box.children[0],editor=generated.children.find(e=>e.tagName==="TEXTAREA"),choices=generated.children.find(e=>e.children.some(c=>c.textContent==="Если клиент проявил интерес"));
  choices.children.find(c=>c.textContent==="Если клиент проявил интерес").onclick();assert.match(editor.value,/согласовать задачу/);assert.equal(calls,0);
  choices.children.find(c=>c.textContent==="Короткий вопрос").onclick();assert.match(editor.value,/Подскажите, рассматриваете/);assert.equal(calls,0);
  cat.value="клининг";cat.listeners.input();assert.equal(box.children.length,0);
  btn.onclick();assert.match(box.text(),/калькулятор уборки/);
  observation.value="existing";observation.listeners.change();assert.equal(box.children.length,0);
  btn.onclick();assert.match(box.text(),/добавить на сайт/);
  observation.value="not_found";btn.onclick();assert.doesNotMatch(box.text(),/нет сайта|добавить на сайт/);
  name.value="contact@example.com";btn.onclick();assert.equal(box.children.length,0);
  assert.equal(calls,0);
});
