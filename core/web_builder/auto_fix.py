from pathlib import Path
import re
import shutil
import json

from core.web_builder.quality import NovaQualityEngine


class NovaAutoFixEngine:

    def __init__(self):
        self.quality = NovaQualityEngine()

    def backup(self, path):
        backup = path.with_suffix(path.suffix + ".autofix.bak")
        index = 1

        while backup.exists():
            backup = path.with_suffix(
                path.suffix + f".autofix.{index}.bak"
            )
            index += 1

        shutil.copy2(path, backup)
        return backup

    def fix(self, project_folder):
        folder = Path(project_folder)
        changes = []

        html_path = folder / "index.html"
        css_path = folder / "style.css"
        js_path = folder / "script.js"

        if not html_path.is_file():
            return {
                "success": False,
                "changes": [],
                "error": "index.html не найден."
            }

        html = html_path.read_text(encoding="utf-8")
        html_backup_created = False

        # Добавляем CSS-подключение, если файл существует.
        if css_path.is_file() and not re.search(
            r"""href=["'][^"']*style\.css(?:[?#][^"']*)?["']""",
            html,
            re.I
        ):
            if re.search(r"</head\s*>", html, re.I):
                self.backup(html_path)
                html_backup_created = True
                html = re.sub(
                    r"</head\s*>",
                    '  <link rel="stylesheet" href="style.css">\n</head>',
                    html,
                    count=1,
                    flags=re.I
                )
                changes.append("Добавлено подключение style.css.")

        # Добавляем JavaScript-подключение, если файл существует.
        if js_path.is_file() and not re.search(
            r"""src=["'][^"']*script\.js(?:[?#][^"']*)?["']""",
            html,
            re.I
        ):
            if re.search(r"</head\s*>", html, re.I):
                if not html_backup_created:
                    self.backup(html_path)
                    html_backup_created = True

                html = re.sub(
                    r"</head\s*>",
                    '  <script src="script.js" defer></script>\n</head>',
                    html,
                    count=1,
                    flags=re.I
                )
                changes.append("Добавлено подключение script.js.")

        if html != html_path.read_text(encoding="utf-8"):
            html_path.write_text(html, encoding="utf-8")

        # Respect the user's reduced-motion accessibility preference.
        if css_path.is_file():
            css = css_path.read_text(encoding="utf-8")
            if not re.search(r"prefers-reduced-motion", css, re.I):
                self.backup(css_path)
                css += (
                    "\n\n@media (prefers-reduced-motion: reduce) {\n"
                    "  *,\n"
                    "  *::before,\n"
                    "  *::after {\n"
                    "    scroll-behavior: auto !important;\n"
                    "    animation-duration: 0.01ms !important;\n"
                    "    animation-iteration-count: 1 !important;\n"
                    "    transition-duration: 0.01ms !important;\n"
                    "  }\n"
                    "}\n"
                )
                css_path.write_text(css, encoding="utf-8")
                changes.append("Добавлена поддержка prefers-reduced-motion.")

        # Убираем только внешние Markdown-ограждения JS.
        if js_path.is_file():
            js = js_path.read_text(encoding="utf-8")
            cleaned = re.sub(
                r"\A\s*```(?:javascript|js)?\s*\n(.*?)\n```\s*\Z",
                r"\1",
                js,
                flags=re.I | re.S
            )

            if cleaned != js:
                self.backup(js_path)
                js_path.write_text(cleaned, encoding="utf-8")
                changes.append("Удалены Markdown-ограждения JavaScript.")

        # Повторная проверка.
        report = self.quality.inspect(folder)

        report_path = folder / "quality_report.json"
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8"
        )

        return {
            "success": not report["errors"],
            "changes": changes,
            "report": report,
            "summary": self.quality.format_report(report)
        }
