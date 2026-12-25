from pathlib import Path
import re


class NovaQualityEngine:

    def inspect(self, project_folder):
        folder = Path(project_folder)

        report = {
            "project": folder.name,
            "score": 0,
            "status": "Проверка не завершена",
            "checks": [],
            "errors": [],
            "warnings": []
        }

        def check(name, passed, message, warning=False):
            report["checks"].append({
                "name": name,
                "passed": passed,
                "message": message
            })

            if passed:
                report["score"] += 1
            elif warning:
                report["warnings"].append(message)
            else:
                report["errors"].append(message)

        html_path = folder / "index.html"
        css_path = folder / "style.css"
        js_path = folder / "script.js"

        html = html_path.read_text(encoding="utf-8") if html_path.is_file() else ""
        css = css_path.read_text(encoding="utf-8") if css_path.is_file() else ""
        js = js_path.read_text(encoding="utf-8") if js_path.is_file() else ""

        check("HTML", bool(html.strip()), "HTML отсутствует или пуст.")
        check(
            "HTML document",
            "<html" in html.lower() and "</html>" in html.lower(),
            "HTML-документ неполный."
        )

        check(
            "CSS connection",
            bool(re.search(r"""href=["'][^"']*style\.css(?:[?#][^"']*)?["']""", html, re.I)),
            "В HTML не найдено подключение style.css."
        )

        check(
            "JS connection",
            bool(re.search(r"""src=["'][^"']*script\.js(?:[?#][^"']*)?["']""", html, re.I)),
            "В HTML не найдено подключение script.js."
        )

        check("CSS", bool(css.strip()), "CSS отсутствует или пуст.")
        check(
            "CSS braces",
            bool(css.strip()) and css.count("{") == css.count("}"),
            "Количество открывающих и закрывающих CSS-скобок не совпадает."
        )

        check(
            "Responsive CSS",
            "@media" in css,
            "Не найдены адаптивные правила @media.",
            warning=True
        )

        check("JavaScript", bool(js.strip()), "JavaScript отсутствует или пуст.")
        check(
            "JavaScript formatting",
            bool(js.strip()) and "```" not in js,
            "В JavaScript найдена Markdown-разметка."
        )

        # NOVA QUALITY ENGINE V2

        check(
            "SEO title",
            bool(re.search(r"<title\b[^>]*>.*?</title>", html, re.I | re.S)),
            "Не найден заголовок страницы title.",
            warning=True
        )

        check(
            "SEO description",
            bool(re.search(
                r"""<meta\b[^>]*name=["']description["'][^>]*content=["'][^"']+["']""",
                html,
                re.I
            )),
            "Не найден meta description.",
            warning=True
        )

        check(
            "Mobile viewport",
            bool(re.search(
                r"""<meta\b[^>]*name=["']viewport["']""",
                html,
                re.I
            )),
            "Не найден meta viewport для мобильных устройств.",
            warning=True
        )

        check(
            "Semantic HTML",
            all(
                re.search(r"<" + tag + r"\b", html, re.I)
                for tag in ("header", "main", "footer")
            ),
            "Рекомендуется использовать header, main и footer.",
            warning=True
        )

        images = re.findall(r"<img\b[^>]*>", html, re.I)

        check(
            "Image accessibility",
            all(
                re.search(r"\balt\s*=", image, re.I)
                for image in images
            ),
            "У некоторых изображений отсутствует атрибут alt.",
            warning=True
        )

        check(
            "Reduced motion",
            bool(re.search(r"prefers-reduced-motion", css, re.I)),
            "Рекомендуется учитывать настройку prefers-reduced-motion.",
            warning=True
        )

        # These are heuristics, not rendered accessibility or responsive tests.
        controls = re.findall(r"<(?:button|input|select|textarea)\b[^>]*>", html, re.I)
        check(
            "Focus styles",
            not controls or bool(re.search(r":focus(?:-visible|-within)?\b", css, re.I)),
            "У форм/кнопок не найдено явно заданное состояние фокуса; нужно проверить клавиатуру.",
            warning=True,
        )
        check(
            "Fluid layout cues",
            bool(re.search(r"(?:max-width\s*:|minmax\s*\(|clamp\s*\(|min\s*\(|width\s*:\s*[\d.]+%)", css, re.I)),
            "Не найдены явные признаки гибкой ширины; нужна проверка мобильного экрана.",
            warning=True,
        )
        check(
            "No disabled zoom",
            not re.search(r"user-scalable\s*=\s*(?:no|0)|maximum-scale\s*=", html, re.I),
            "Запрещено масштабирование страницы.",
        )

        total = len(report["checks"])
        passed = report["score"]

        if report["errors"]:
            report["status"] = "Найдены ошибки"
        elif report["warnings"]:
            report["status"] = "Есть замечания"
        else:
            report["status"] = "Проверка пройдена"

        report["summary"] = f"Успешно: {passed} из {total}"

        return report

    def format_report(self, report):
        lines = [
            "NOVA QUALITY ENGINE",
            f"Проект: {report['project']}",
            f"Статус: {report['status']}",
            report["summary"],
            "",
            "ПРОВЕРКИ:"
        ]

        for item in report["checks"]:
            symbol = "OK" if item["passed"] else "FAIL"
            message = (
                "Проверка пройдена"
                if item["passed"]
                else item["message"]
            )
            lines.append(f"[{symbol}] {item['name']}: {message}")

        if report["errors"]:
            lines.extend(["", "ОШИБКИ:"])
            lines.extend("- " + item for item in report["errors"])

        if report["warnings"]:
            lines.extend(["", "ПРЕДУПРЕЖДЕНИЯ:"])
            lines.extend("- " + item for item in report["warnings"])

        return "\n".join(lines)
