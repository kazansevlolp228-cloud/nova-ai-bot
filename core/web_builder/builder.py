import re
import hashlib
import json
import time
import httpx
from pathlib import Path
from core.web_builder.design_intelligence import NovaDesignIntelligence
from core.model_usage import record_model_usage
from core.model_config import MODEL_API_HEADERS, MODEL_API_URL, MODEL_IS_LOCAL, MODEL_NAME, model_connection_message

ROOT = Path(__file__).resolve().parents[2]
PROJECTS = ROOT / "projects"


class NovaWebBuilder:

    def __init__(self, projects=PROJECTS):
        self.api = MODEL_API_URL
        self.projects = Path(projects)
        self.projects.mkdir(parents=True, exist_ok=True)
        self.design_engine = NovaDesignIntelligence()

    def detect_site_type(self, prompt):
        text = prompt.lower()

        types = [
            (
                "Кофейня",
                ["кофейня", "кофейни", "кофе-бар", "кофейном", "эспрессо", "капучино"],
                "Первый экран, меню напитков, атмосфера, часы работы и адрес, если он указан."
            ),
            (
                "Интернет-магазин",
                ["магазин", "интернет-магазин", "товар", "корзин", "каталог товаров", "e-commerce"],
                "Главная, каталог товаров, карточки товаров, цены, преимущества, контакты. Добавь демонстрационную корзину."
            ),
            (
                "Блог или медиа",
                ["блог", "новост", "стать", "журнал", "медиа", "новости"],
                "Главная, список публикаций, карточки статей, категории, блок автора и подвал."
            ),
            (
                "Корпоративный сайт",
                ["компани", "корпоратив", "бизнес", "агентств", "студия", "фирм"],
                "Главная, о компании, услуги, преимущества, команда, отзывы и контакты."
            ),
            (
                "Лендинг",
                ["лендинг", "landing", "продукт", "услуг", "реклам", "продаж"],
                "Сильный первый экран, описание предложения, преимущества, этапы работы, отзывы и призыв к действию."
            ),
            (
                "Портфолио",
                ["портфолио", "резюме", "личный сайт", "дизайнер", "разработчик"],
                "Первый экран, обо мне, навыки, проекты, достижения и контакты."
            )
        ]

        for name, keywords, structure in types:
            if any(word in text for word in keywords):
                return name, structure

        return (
            "Универсальный сайт",
            "Главная, информация о проекте, преимущества, основные разделы и контакты."
        )

    def ask_model(self, prompt, max_tokens=700):
        last_error = None

        for attempt in range(2):
            try:
                response = httpx.post(
                    self.api,
                    headers=MODEL_API_HEADERS,
                    json={
                        "model": MODEL_NAME,
                        "messages": [
                            {
                                "role": "system",
                                "content": (
                                    "/no_think\n"
                                    "Ты профессиональный веб-разработчик NOVA. "
                                    "Возвращай только готовый код. "
                                    "Без Markdown и объяснений. "
                                    "Не сокращай код многоточиями. "
                                    "Не пропускай закрывающие теги и скобки."
                                )
                            },
                            {"role": "user", "content": prompt}
                        ],
                        "temperature": 0.3,
                        "max_tokens": max_tokens,
                        **({"reasoning_effort": "none"} if MODEL_IS_LOCAL else {}),
                        "stream": False,
                    },
                    timeout=httpx.Timeout(360.0, connect=10.0)
                )

                response.raise_for_status()
                data = response.json()
                record_model_usage(data.get("usage"), MODEL_NAME)
                message = data["choices"][0]["message"]
                answer = (message.get("content") or "").strip()

                if "</think>" in answer:
                    answer = answer.split("</think>", 1)[1].strip()

                answer = re.sub(
                    r"^```[a-zA-Z0-9_-]*\s*",
                    "",
                    answer
                )
                answer = re.sub(r"\s*```$", "", answer)

                if not answer:
                    if message.get("reasoning") or message.get("thinking"):
                        raise ValueError(
                            "Ollama вернула только рассуждение без кода. "
                            "Проверьте поддержку reasoning_effort=none."
                        )
                    raise ValueError("Модель вернула пустой ответ.")

                return answer.strip()

            except httpx.TimeoutException as error:
                raise RuntimeError(
                    f"Модель не завершила генерацию за отведённое время: {error}"
                ) from error

            except httpx.ConnectError as error:
                last_error = error

                if attempt == 0:
                    print(f"NOVA: Сервер временно недоступен: {error}. Повтор через 2 секунды...")
                    time.sleep(2)
                else:
                    raise

            except httpx.HTTPStatusError as error:
                print("NOVA API STATUS:", error.response.status_code)

                if error.response.status_code not in (429, 500, 502, 503, 504):
                    raise

                last_error = error

                if attempt == 0:
                    print("NOVA: Серверная ошибка API. Повтор через 2 секунды...")
                    time.sleep(2)
                else:
                    raise

        raise last_error

    def generate_html(self, prompt, site_type, structure, design_brief=None):
        request = f"""
Создай компактный, но полноценный index.html для сайта NOVA.

Тип сайта: {site_type}
Описание: {prompt}
Дизайн: {design_brief}
Структура: {structure}

Требования:
- Валидный HTML5 на русском языке.
- Семантические header, nav, main, section, footer.
- Заголовок, описание и главная кнопка на первом экране.
- Несколько содержательных разделов по теме сайта.
- Подключи style.css и script.js.
- Добавь title, meta description и адаптивный viewport.
- Не используй Lorem Ipsum и выдуманные отзывы.
- Не выдумывай реальные адреса, телефоны, email, цены и часы работы. Если данных нет, используй явно обозначенные демонстрационные заполнители.
- Закрой все HTML-теги.
- Верни только полный HTML-код, включая </html>.
"""
        html = self.ask_model(request, 1200)

        for attempt in range(4):
            if "</html>" in html.lower():
                return html

            print(f"NOVA: Продолжаю HTML ({attempt + 1}/4)...")

            continuation = self.ask_model(
                "Продолжи HTML строго с места остановки. "
                "Не повторяй код. Заверши документ тегом </html>. "
                "Верни только HTML-код.\n\n"
                + html[-1800:],
                700
            )

            if not continuation.strip():
                break

            if "<html" in continuation.lower() and "</html>" in continuation.lower():
                html = continuation
                break

            html += "\n" + continuation

        if "</html>" not in html.lower():
            raise ValueError("HTML-документ не завершён.")

        return html

    def project_folder(self, prompt):
        project_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:10]
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", prompt[:30].lower()).strip("-") or "nova-site"
        return self.projects / f"{slug}-{project_hash}"

    def create_site(self, prompt, *, return_folder=False):
        prompt = prompt.strip()

        if not prompt:
            return "Напиши описание сайта."

        if len(prompt) > 2500:
            return "Промпт слишком длинный. Максимум 2500 символов."

        site_type, structure = self.detect_site_type(prompt)
        design_brief = self.design_engine.create_brief(site_type, prompt)

        folder = self.project_folder(prompt)
        folder.mkdir(parents=True, exist_ok=True)

        state_path = folder / "nova_state.json"

        state = {
            "prompt": prompt,
            "site_type": site_type,
            "html": False,
            "css": False,
            "js": False
        }

        if state_path.exists():
            try:
                saved_state = json.loads(
                    state_path.read_text(encoding="utf-8")
                )
                if saved_state.get("prompt") == prompt:
                    state.update(saved_state)
            except (json.JSONDecodeError, OSError):
                print("NOVA: Файл состояния повреждён. Проверяю файлы проекта.")

        def save_state():
            temporary = folder / "nova_state.tmp"
            temporary.write_text(
                json.dumps(state, ensure_ascii=False, indent=2),
                encoding="utf-8"
            )
            temporary.replace(state_path)

        def read_file(name):
            file_path = folder / name
            if not file_path.exists():
                return ""
            try:
                return file_path.read_text(encoding="utf-8").strip()
            except (OSError, UnicodeDecodeError):
                return ""

        try:
            print(f"NOVA: Тип сайта — {site_type}")
            print(f"NOVA: Проект — {folder.name}")

            # ЭТАП 1: HTML
            html = read_file("index.html")

            html_valid = (
                "<html" in html.lower()
                and "</html>" in html.lower()
            )

            if html_valid:
                print("NOVA: Найден готовый HTML. Пропускаю генерацию.")
            else:
                print("NOVA: Создаю HTML...")
                html = self.generate_html(prompt, site_type, structure, design_brief)

            if "<html" not in html.lower() or "</html>" not in html.lower():
                return "Ошибка: модель вернула неполный HTML."

            if not re.search(r"style\.css", html, re.IGNORECASE):
                link = '  <link rel="stylesheet" href="style.css">\n'
                if re.search(r"</head\s*>", html, re.IGNORECASE):
                    html = re.sub(
                        r"</head\s*>",
                        lambda m: link + m.group(0),
                        html, count=1, flags=re.IGNORECASE
                    )
                elif re.search(r"<body\b", html, re.IGNORECASE):
                    html = re.sub(
                        r"<body\b",
                        link + "<body",
                        html, count=1, flags=re.IGNORECASE
                    )
                else:
                    html = html.replace("<html", "<html\n<head>\n" + link, 1)

            if not re.search(r"script\.js", html, re.IGNORECASE):
                script = '  <script src="script.js" defer></script>\n'
                if re.search(r"</head\s*>", html, re.IGNORECASE):
                    html = re.sub(
                        r"</head\s*>",
                        lambda m: script + m.group(0),
                        html, count=1, flags=re.IGNORECASE
                    )
                elif re.search(r"<body\b", html, re.IGNORECASE):
                    html = re.sub(
                        r"<body\b",
                        script + "<body",
                        html, count=1, flags=re.IGNORECASE
                    )
                else:
                    html = html.replace("</html>", "<head>\n" + script + "</head>\n</html>", 1)

            if "style.css" not in html or "script.js" not in html:
                return "Ошибка: не удалось добавить подключения CSS и JS."

            (folder / "index.html").write_text(
                html, encoding="utf-8"
            )
            state["html"] = True
            save_state()
            print("NOVA: HTML сохранён.")

            # ЭТАП 2: CSS
            css = read_file("style.css")

            css_valid = (
                bool(css)
                and css.count("{") == css.count("}")
                and "@media" in css
            )

            if css_valid:
                print("NOVA: Найден готовый CSS. Пропускаю генерацию.")
            else:
                print("NOVA: Создаю CSS...")
                css = self.ask_model(
                    f"""
Создай полный файл style.css для сайта.

Тип: {site_type}
Описание: {prompt}

ДИЗАЙН-КОНЦЕПЦИЯ:
{design_brief}

HTML-структура сайта:
{html[:600]}

Требования к дизайну:
- Создай цельную современную дизайн-систему, подходящую тематике сайта.
- Выбери согласованную палитру из основного, дополнительного, фонового и акцентного цветов.
- Объяви CSS-переменные в :root для цветов, шрифтов, отступов, радиусов и теней.
- Используй выразительную типографику и чёткую иерархию заголовков.
- Ограничивай ширину основного контента и соблюдай единые отступы.
- Создай аккуратные карточки, кнопки, поля форм и навигацию.
- Используй Flexbox и Grid там, где это уместно.
- Продумай композицию первого экрана и визуальные акценты.
- Сделай адаптивную вёрстку для телефонов, планшетов и компьютеров.
- Используй media queries и удобное мобильное меню.
- Добавь плавные, ненавязчивые hover и focus состояния.
- Обеспечь читаемый контраст текста и фона.
- Учитывай prefers-reduced-motion.
- Не перегружай страницу градиентами, тенями и анимациями.
- Не используй внешние CSS-библиотеки.
- Стили должны соответствовать реальным классам и элементам HTML.
- Не обрывай CSS и закрой все фигурные скобки.
- Верни только полный CSS-код.
""",
                    2400
                )

            if not css or css.count("{") != css.count("}"):
                return "Ошибка: CSS пустой или имеет незакрытые блоки."

            if "@media" not in css:
                return "Ошибка: CSS не содержит адаптивных правил @media."

            (folder / "style.css").write_text(
                css, encoding="utf-8"
            )
            state["css"] = True
            save_state()
            print("NOVA: CSS сохранён.")

            # ЭТАП 3: JavaScript
            js = read_file("script.js")

            js_valid = bool(js) and "```" not in js

            if js_valid:
                print("NOVA: Найден готовый JavaScript. Пропускаю генерацию.")
            else:
                print("NOVA: Создаю JavaScript...")
                js = self.ask_model(
                    f"""
Создай полный файл script.js для сайта.

Тип: {site_type}
Описание: {prompt}

HTML сайта:
{html[:4000]}

Требования:
- Используй addEventListener.
- Запускай код после DOMContentLoaded.
- Реализуй мобильное меню, если оно предусмотрено HTML.
- Реализуй интерактивные элементы, которые действительно присутствуют на странице.
- Добавь корректное открытие и закрытие меню с поддержкой клавиатуры.
- Для демонстрационной корзины используй только состояние в браузере.
- Не создавай фиктивную отправку форм на сервер.
- Проверяй наличие элементов перед обращением к ним.
- Обрабатывай ошибки и пустые значения там, где это необходимо.
- Не добавляй обработчики для несуществующих элементов.
- Не используй внешние библиотеки.
- Не выдумывай адреса, телефоны, email, цены и другие факты, которых нет в описании.
- Верни только полный JavaScript-код.
""",
                    1600
                )

            if not js:
                return "Ошибка: JavaScript пустой."

            if "```" in js:
                return "Ошибка: модель вернула JavaScript с лишним форматированием."

            (folder / "script.js").write_text(
                js, encoding="utf-8"
            )
            state["js"] = True
            save_state()
            print("NOVA: JavaScript сохранён.")

            # NOVA AUTO-FIX + QUALITY ENGINE
            from core.web_builder.auto_fix import NovaAutoFixEngine

            auto_fix_engine = NovaAutoFixEngine()
            fix_result = auto_fix_engine.fix(folder)

            if not fix_result.get("report"):
                return "Ошибка NOVA AUTO-FIX: отчёт проверки не получен."

            quality_report = fix_result["report"]

            print("NOVA AUTO-FIX:")
            for change in fix_result["changes"]:
                print("- " + change)

            print(auto_fix_engine.quality.format_report(quality_report))

            if not fix_result.get("success", False):
                return (
                    "NOVA: Генерация завершена с ошибками качества.\n\n"
                    + fix_result.get("summary", "Проверьте quality_report.json.")
                )

            report_path = folder / "quality_report.json"
            print(f"NOVA: Отчёт сохранён: {report_path}")

            if return_folder:
                return folder
            return (
                "NOVA MULTI-FILE BUILDER + RESUME ENGINE\n\n"
                f"Тип сайта: {site_type}\n"
                "Проект создан или восстановлен!\n\n"
                f"Папка: {folder}\n\n"
                "Файлы:\n"
                "- index.html\n"
                "- style.css\n"
                "- script.js\n"
                "- nova_state.json\n\n"
                "NOVA завершила генерацию."
            )

        except httpx.ConnectError:
            return model_connection_message()

        except httpx.TimeoutException:
            return "Ошибка: превышено время ожидания модели. Сохранённые этапы останутся в проекте."

        except Exception as error:
            return "Ошибка NOVA: " + str(error)

