from bot import bot, ensure_basedisk


def main() -> None:
    ensure_basedisk()
    bot.infinity_polling(timeout=60, long_polling_timeout=60)


if __name__ == "__main__":
    main()
