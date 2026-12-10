"""Self-contained storefronts for the Telegram builder when inference is unavailable."""

import re
from html import escape
from string import Template


DRINKS = (
    ("Эспрессо", "Классика", "Небольшая порция чёрного кофе.", 150),
    ("Капучино", "С молоком", "Эспрессо с тёплым молоком и плотной пеной.", 240),
    ("Латте", "С молоком", "Мягкий молочный кофе.", 270),
)
ELECTRONICS = (
    ("Беспроводные наушники", "Аудио", "Компактная модель с зарядным футляром.", 3490),
    ("Портативная колонка", "Аудио", "Настольная акустика с беспроводным подключением.", 4990),
    ("Настольная лампа", "Для дома", "Регулируемый свет для рабочего стола.", 2190),
)
SAMPLE_PRODUCTS = (
    ("Первый товар", "Основное", "Пример карточки основного товара.", 900),
    ("Второй товар", "Основное", "Пример второй позиции каталога.", 1200),
    ("Дополнение", "Аксессуары", "Пример дополнительной позиции.", 450),
)

PAGE = Template("""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>$title — $catalog</title><style>
*{box-sizing:border-box}body{margin:0;color:#242321;background:#f8f6f1;font:1rem/1.5 system-ui,sans-serif}
header,main,footer{max-width:68rem;margin:auto;padding:1rem clamp(1rem,4vw,3rem)}
header,nav,.line{display:flex;align-items:center;justify-content:space-between;gap:1rem;flex-wrap:wrap}
nav a{color:inherit}h1{font-size:clamp(2.4rem,8vw,5.5rem);line-height:1.04;overflow-wrap:anywhere;margin:.35em 0}
.hero{background:$accent;color:white;border-radius:1.4rem;padding:clamp(1.5rem,5vw,4rem)}
h2{margin:1.7em 0 .6em}h3{margin:.5em 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,14rem),1fr));gap:1rem}
article,#cart{background:white;border:1px solid #dedbd4;border-radius:1rem;padding:1.25rem}
article{display:flex;flex-direction:column}article p{flex:1}article small{color:#58544d}
button,select{font:inherit;border:1px solid #66615b;border-radius:.55rem;padding:.6rem .9rem;background:white;color:#211f1c}
button{cursor:pointer}button[data-add]{background:$accent;color:white;border-color:$accent}
#cart{margin-top:2rem}#cart h2{margin:0}.cart-row{margin:.8rem 0}.cart-row button{min-width:2.6rem}
.controls{display:flex;gap:.45rem;align-items:center}output{font-weight:700}footer{color:#58544d}
[hidden]{display:none}
</style></head><body>
<header><strong>$title</strong><nav aria-label="Навигация"><a href="#catalog">$catalog</a><a href="#cart">Корзина</a></nav></header>
<main><section class="hero"><span>$category</span><h1>$title</h1><p>$lead</p></section>
<section id="catalog"><h2>$catalog</h2><p>Демонстрационные позиции и цены.</p>
<p><label>Категория <select id="filter"><option value="">Все</option>$options</select></label></p>
<div class="grid">$cards</div></section>
<section id="cart"><h2>Корзина</h2><p>Демонстрационный заказ без оплаты.</p>
<div id="items"></div><output id="summary" aria-live="polite">Пока пусто</output></section></main>
<footer>$title</footer><script>
const products = Array.from(document.querySelectorAll('article'));
const quantities = products.map(() => 0);
const format = new Intl.NumberFormat('ru-RU', {style:'currency',currency:'RUB',maximumFractionDigits:0});
const items = document.querySelector('#items');
function changeButton(symbol, label, action) {
  const button = document.createElement('button');
  button.type = 'button'; button.textContent = symbol; button.setAttribute('aria-label', label);
  button.addEventListener('click', action);
  return button;
}
function renderCart() {
  items.replaceChildren();
  let total = 0;
  products.forEach((product, index) => {
    const quantity = quantities[index];
    if (!quantity) return;
    const name = product.querySelector('h3').textContent;
    const cost = Number(product.dataset.price) * quantity;
    total += cost;
    const row = document.createElement('div'); row.className = 'cart-row line';
    const label = document.createElement('span'); label.textContent = name + ' · ' + format.format(cost);
    const controls = document.createElement('div'); controls.className = 'controls';
    controls.append(changeButton('−', 'Убрать одну позицию ' + name, () => { quantities[index]--; renderCart(); }),
      String(quantity), changeButton('+', 'Добавить ещё ' + name, () => { quantities[index]++; renderCart(); }));
    row.append(label, controls); items.append(row);
  });
  document.querySelector('#summary').textContent = total ? 'Итого ' + format.format(total) : 'Пока пусто';
}
products.forEach((product, index) => product.querySelector('[data-add]').addEventListener('click', () => {
  quantities[index]++; renderCart();
}));
document.querySelector('#filter').addEventListener('change', event => {
  products.forEach(product => { product.hidden = Boolean(event.target.value && product.dataset.category !== event.target.value); });
});
</script></body></html>""")


def catalog_page(prompt, kind):
    coffee = bool(re.search(r"кофейн|кафе|эспрессо|капучино", prompt, re.I))
    if not coffee and kind != "Интернет-магазин":
        return None

    products = DRINKS if coffee else SAMPLE_PRODUCTS
    if not coffee and re.search(r"электроник|гаджет|nova tech", prompt, re.I):
        products = ELECTRONICS
    quoted = re.search(r'[«"]([^»"\n]{1,90})[»"]', prompt)
    if quoted:
        title = quoted[1]
    else:
        brand = re.search(r"\b[A-Z][A-Z0-9]*(?:[ -][A-Z][A-Z0-9]*)*\b", prompt)
        title = brand[0] if brand else ("Кофейня" if coffee else "Интернет-магазин")

    cards = []
    for name, category, detail, price in products:
        cards.append(f'<article data-category="{escape(category)}" data-price="{price}"><small>{escape(category)}</small>'
                     f'<h3>{escape(name)}</h3><p>{escape(detail)}</p><div class="line"><strong>{price} ₽</strong>'
                     '<button type="button" data-add>В корзину</button></div></article>')
    options = "".join(f'<option>{escape(group)}</option>' for group in dict.fromkeys(p[1] for p in products))
    return PAGE.substitute(title=escape(title), catalog="Меню" if coffee else "Каталог",
                           category="Кофейня" if coffee else "Магазин",
                           lead="Выберите кофе по вкусу." if coffee else "Соберите свою подборку из каталога.",
                           accent="#553b2d" if coffee else "#253555", options=options, cards="".join(cards))
