"""Пример расширения Velqo. Записывает номер заказа в обычный журнал бота."""
import logging

from pok.defs import MarketEvent

PREFIX = 'order_log'
VERSION = '1.0'
NAME = 'Журнал заказов'
DESCRIPTION = 'Добавляет отдельную строку в журнал при поступлении заказа.'
AUTHORS = 'Velqo'
LINKS = 'https://github.com/ALEXASUKU/Playerok-bot'


async def log_order(bridge, event):
    logging.getLogger('velqo.orders').info('В магазине %s новый заказ %s', bridge.account.username, event.deal.id)


MKT_WIRE = {MarketEvent.NEW_DEAL: [log_order]}
