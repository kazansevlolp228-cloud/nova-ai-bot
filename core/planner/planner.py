class NovaPlanner:

    def create_plan(self, task):
        task = task.strip()

        if not task:
            return ["Задача не указана"]

        return [
            f"Проанализировать задачу: {task}",
            "Определить необходимые инструменты",
            "Разбить работу на отдельные этапы",
            "Выполнить каждый этап",
            "Проверить результат",
            "Подготовить отчёт"
        ]


if __name__ == "__main__":
    planner = NovaPlanner()

    plan = planner.create_plan(
        "Создать Telegram-бота"
    )

    print("🧠 NOVA PLANNER")
    print("================")

    for number, step in enumerate(plan, 1):
        print(f"{number}. {step}")
