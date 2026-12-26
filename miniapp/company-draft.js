/* One user-selected company, one local review draft. No network or storage. */
(function(root, factory) {
  "use strict";
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  if (root) root.NOVACompanyDraft = api;
})(typeof globalThis === "object" ? globalThis : this, function() {
  "use strict";
  const PRIVATE = /(?:https?:\/\/|www\.|t\.me\/|telegram\.me\/|mailto:|tel:|(?<!\w)@\w+|\b[\w.%+-]+@[\w.-]+\.[a-zа-я]{2,}|(?:\+?\d[ ()-.]*){7,}|api[_ -]?key|токен|парол[ьяе]|паспорт|номер карты|<|>|\p{Cc}|\p{Cf})/iu;
  const PERSON = /^(?:ип|самозанят\p{L}*|частный мастер)\s+/iu;
  const FIRST_NAME = /^(?:Александр|Алексей|Андрей|Антон|Арт[её]м|Артур|Владимир|Дмитрий|Евгений|Иван|Илья|Максим|Михаил|Никита|Николай|Олег|Павел|Петр|Пётр|Руслан|Сергей|Тимур|Юрий|Ярослав|Анастасия|Алёна|Алина|Анна|Валерия|Вера|Виктория|Дарья|Екатерина|Елена|Ирина|Мария|Наталья|Ольга|Полина|Светлана|Татьяна|Юлия)$/iu;
  const FULL_NAME = /^[А-ЯЁ][а-яё-]+\s+[А-ЯЁ][а-яё-]+\s+[А-ЯЁ][а-яё-]*(?:вич|вна|ична)$/u;
  const OBSERVATIONS = new Set(["unknown","existing","not_found"]);
  const RULES = [
    {id:"tyre",match:/шиномонтаж|шинн\p{L}* сервис|балансировк/iu,feature:"онлайн-запись на шиномонтаж с выбором диаметра колёс",detail:"запись на шиномонтаж с выбором диаметра колёс"},
    {id:"car",match:/автосервис|сто\b|ремонт авто|автомастерск|автомойк|детейлинг/iu,feature:"выбор услуги и удобного времени визита",detail:"онлайн-запись на обслуживание с выбором услуги"},
    {id:"clean",match:/клининг|уборк\p{L}*|чистк\p{L}* ковр/iu,feature:"предварительный калькулятор уборки по площади и услугам",detail:"калькулятор уборки с выбором площади и дополнительных услуг"},
    {id:"beauty",match:/салон\p{L}* красот|парикмахер|барбер|маникюр|педикюр|бров|ресниц|косметолог|beauty|spa\b/iu,feature:"онлайн-запись с выбором услуги и свободного времени",detail:"онлайн-запись с выбором услуги и удобного времени"},
    {id:"food",match:/кафе|ресторан|бургер|пицц|кулинар|пекарн/iu,feature:"меню с удобным просмотром ассортимента",detail:"онлайн-меню и удобный просмотр блюд"},
    {id:"shop",match:/магазин|розниц|цветочн|мебель|одежд|торговл/iu,feature:"каталог товаров с возможностью уточнить наличие",detail:"онлайн-каталог с удобным просмотром товаров"},
    {id:"clinic",match:/клиник|стоматолог|медицинск/iu,feature:"страницу услуг и удобную запись на приём",detail:"страницу услуг и форму записи на приём"},
    {id:"sport",match:/фитнес|спортзал|бассейн|йога|спортцентр/iu,feature:"расписание занятий и удобная запись",detail:"расписание занятий и онлайн-запись"},
    {id:"education",match:/школ|курсы|обучен|учебн\p{L}* центр/iu,feature:"описание программ и форму заявки на обучение",detail:"каталог программ и форму заявки"},
  ];
  const GENERIC = {id:"unknown",feature:"сайт или удобную форму заявки",detail:"новую форму заявки либо обновить существующий интерфейс"};
  function label(value,maximum) {
    if(typeof value !== "string" || value.length > maximum || PRIVATE.test(value)) return "";
    const normalized = value.trim().replace(/\s+/gu," ").replace(/[«»"]/g,"").trim();
    const words=normalized.split(" ");
    const likelyPersonal=words.length===2 && words.every(w=>/^[А-ЯЁ][а-яё-]+$/u.test(w)) && words.some(w=>FIRST_NAME.test(w));
    if(likelyPersonal||FIRST_NAME.test(normalized))return "";
    if(normalized.length < 2 || !/\p{L}/u.test(normalized) || PERSON.test(normalized) || FULL_NAME.test(normalized)) return "";
    if(!/^[\p{L}\p{N}\p{M} .,'’&+()\-–—]+$/u.test(normalized))return "";
    return normalized;
  }
  function createCompanyDraft({name, category, observation="unknown"}={}) {
    name=label(name,100); category=label(category,80);
    if(!name||!category||!OBSERVATIONS.has(observation)) return {ok:false,text:"",niche:"",error:"Укажи название публичной организации и её нишу без личных контактов и ссылок."};
    const rule=RULES.find(r=>r.match.test(category))||GENERIC;
    const company="компании «"+name+"»";
    const question=observation==="existing"?
      "рассматриваете ли вы для "+company+" возможность добавить на сайт "+rule.detail:
      "рассматриваете ли вы для "+company+" "+rule.feature;
    // "not_found" is just a user's observation, never evidence of site absence.
    const intro="Здравствуйте! Подскажите, "+question+"?";
    const close=" Если актуально, могу обсудить детали.";
    // The user selects a version; generating one never sends or stores it.
    const text=intro+close;
    const variants=[
      {id:"short",label:"Короткий вопрос",text},
      {id:"details",label:"Если клиент проявил интерес",text:
        "Здравствуйте! Для "+company+" можно обсудить "+rule.feature+". " +
        "Предлагаю сначала согласовать задачу и удобный для ваших клиентов сценарий. " +
        "Какие возможности важны в первой версии? После уточнения смогу оценить объём, стоимость и сроки."},
      {id:"clarify",label:"Уточнить требования",text:
        "Подскажите, пожалуйста, как сейчас устроена работа с заявками в компании «"+name+"»? " +
        "Было бы полезно обсудить "+rule.detail+"? " +
        "Если расскажете о текущем процессе, смогу предложить вариант под ваши требования."}
    ];
    return {ok:true,text,niche:rule.id,variants,error:""};
  }
  return Object.freeze({createCompanyDraft});
});
