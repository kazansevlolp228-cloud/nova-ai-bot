from core.agent import NovaAgent

nova = NovaAgent()

print("=" * 35)
print("       NOVA AI CORE")
print("       Система запущена")
print("=" * 35)
print("Напиши 'помощь' для списка команд.")
print("Для выхода введи exit.")

while True:
    try:
        message = input("\nТы: ").strip()

        if message.lower() == "exit":
            print("NOVA: До встречи!")
            break

        if message:
            print("\nNOVA:", nova.think(message))

    except KeyboardInterrupt:
        print("\nNOVA: Завершение работы.")
        break
