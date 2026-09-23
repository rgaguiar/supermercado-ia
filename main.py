import os

from dotenv import load_dotenv
from telegram.ext import Application

from bot.catalog import carregar_catalogo
from bot.handlers import registrar_handlers


def main():
    load_dotenv()

    token = os.environ.get("TELEGRAM_TOKEN")
    if not token:
        raise SystemExit(
            "TELEGRAM_TOKEN não encontrado no .env. Crie um bot com o "
            "@BotFather no Telegram e adicione o token ao .env."
        )
    app = Application.builder().token(token).build()
    app.bot_data["catalogo"] = carregar_catalogo()
    registrar_handlers(app)

    print("Bot rodando. Ctrl+C para parar.")
    app.run_polling()


if __name__ == "__main__":
    main()
