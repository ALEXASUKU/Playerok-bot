from aiogram.types import BotCommand

PANEL_COMMANDS: dict[str, tuple[str, str]] = {
    'start': ('on_cmd_start', '🏠 Меню и панель'),
    'blocklist': ('on_cmd_blocklist', 'Чёрный список покупателей'),
    'block': ('on_cmd_blocklist', 'Добавить ник в чёрный список'),
    'unblock': ('on_cmd_blocklist', 'Убрать ник из чёрного списка'),
    'bundle': ('on_cmd_bundle', 'Количество ключей за одну сделку'),
    'status': ('on_cmd_status', '🟢 Состояние 24/7'),
    'logs': ('on_cmd_logs', '📁 Скачать логи'),
    'restart': ('on_cmd_restart', '🔄 Перезапуск бота'),
}


def panel_bot_command_list() -> list[BotCommand]:
    return [BotCommand(command=k, description=v[1]) for k, v in PANEL_COMMANDS.items()]
