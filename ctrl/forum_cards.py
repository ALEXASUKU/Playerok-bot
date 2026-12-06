from html import escape
from urllib.parse import quote, urlsplit

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot._forge import BUTTON_LABELS, _build_plain
from lib.util import iso_to_display_str
from pok.defs import DealFlow, RoomKind
from pok.response import system_event_name
from .market import _status


SPECIAL_TITLES = {
    RoomKind.SUPPORT: '🔴 Поддержка Playerok',
    RoomKind.NOTIFICATIONS: '🔔 Уведомления Playerok',
}


def customer(room, seller_id):
    return next((person for person in (room.users or [])
                 if person and person.id != seller_id and person.username), None)


def chat_url(room_id):
    return f'https://playerok.com/chats/{quote(room_id, safe="")}'


def deal_url(deal_id):
    return f'https://playerok.com/deal/{quote(deal_id, safe="")}'


def public_image(url):
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url)
        if parts.scheme == 'https' and parts.hostname in {'playerok.com', 'i.playerok.com'} and not parts.username:
            return url
    except ValueError:
        pass
    return None


def _sale_item(deal):
    if deal and deal.id and deal.direction != DealFlow.IN:
        return getattr(deal, 'item', None)
    return None


def profile_card(room, seller_id, history=()):
    keys = [[InlineKeyboardButton(text='Открыть чат в Playerok', url=chat_url(room.id))]]
    if room.type in SPECIAL_TITLES:
        detail = ('Сообщения площадки.' if room.type == RoomKind.NOTIFICATIONS else 'Переписка магазина с поддержкой.')
        if room.type == RoomKind.SUPPORT:
            keys = [
                [InlineKeyboardButton(text='💬 Выбрать тему на Playerok', url=chat_url(room.id))],
                [
                    InlineKeyboardButton(text='📦 Условия продажи', url='https://playerok.com/terms-of-sale'),
                    InlineKeyboardButton(text='💳 Безопасная сделка', url='https://playerok.com/service-agreement'),
                ],
                [
                    InlineKeyboardButton(text='🔐 Контакты и безопасность', url='https://playerok.com/contacts'),
                    InlineKeyboardButton(text='🏪 Официальные товары', url='https://playerok.com/official'),
                ],
            ]
        return f'<b>{SPECIAL_TITLES[room.type]}</b>\n\n{detail}', InlineKeyboardMarkup(inline_keyboard=keys), None
    buyer = customer(room, seller_id)
    name = getattr(buyer, 'username', None) or 'Покупатель Playerok'
    sales = {}
    for msg in history:
        deal = getattr(msg, 'deal', None)
        if _sale_item(deal):
            sales.setdefault(deal.id, deal)
    for deal in getattr(room, 'deals', None) or []:
        if _sale_item(deal):
            sales[deal.id] = deal
    shown = list(sales.values())[:4]
    lines = [f'👤 <b>{escape(name[:75])}</b> · Playerok']
    if getattr(buyer, 'reviews_count', 0):
        lines.append(f'⭐ {getattr(buyer, "rating", "—")} · отзывов {buyer.reviews_count}')
    lines.extend(['', '<b>🛍 Товары и сделки</b>'])
    if shown:
        for deal in shown:
            item = deal.item
            title = escape((item.name or 'Объявление')[:100])
            price = f' · {item.price} ₽' if isinstance(item.price, (int, float)) else ''
            lines.append(f'• <a href="{deal_url(deal.id)}">{title}</a>{price} · {_status(deal)}')
        if len(sales) > len(shown):
            lines.append(f'Ещё сделок в переписке · {len(sales) - len(shown)}')
    else:
        lines.append('По этому чату пока нет сведений о сделке.')
    if shown:
        keys.append([InlineKeyboardButton(text='Открыть сделку', url=deal_url(shown[0].id))])
    return '\n'.join(lines), InlineKeyboardMarkup(inline_keyboard=keys), public_image(getattr(buyer, 'avatar_url', None))


def message_card(room, message, seller_id):
    sender = getattr(message.user, 'username', None)
    if getattr(message.user, 'id', None) == seller_id:
        sender = f'↗ Продавец · {sender}' if sender else '↗ Продавец'
    elif room.type in SPECIAL_TITLES:
        sender = SPECIAL_TITLES[room.type]
    elif sender:
        sender = f'👤 {sender}'
    else:
        sender = '⚙ Playerok'
    date = iso_to_display_str(message.created_at) if message.created_at else ''
    lines = [f'<b>{escape(sender[:80])}</b>' + (f'  ·  <i>{escape(date[:35])}</i>' if date else '')]
    body = _build_plain(message, include_buttons=False) or '[Сообщение без текста]'
    deal = message.deal
    item = _sale_item(deal)
    if item and system_event_name(message):
        lines.extend([f'🛍 <b>{escape((item.name or "Товар")[:120])}</b>',
                      f'<a href="{deal_url(deal.id)}">Сделка</a> · {_status(deal)}'])
    first, *rest = [body[index:index + 1800] for index in range(0, len(body), 1800)]
    return ['\n'.join([*lines, '', escape(first)]), *(escape(part) for part in rest)]


def message_image(message):
    images = list(message.images or ())
    if message.file and (getattr(message.file, 'mime', None) or '').startswith('image/'):
        images.append(message.file)
    return next((url for image in images if (url := public_image(getattr(image, 'url', None)))), None)


def message_buttons(room, message):
    rows = []
    for action in (button for button in (message.buttons or []) if button):
        target = action.url or ''
        if target.startswith('/') and not target.startswith('//'):
            target = 'https://playerok.com' + target
        try:
            url = urlsplit(target)
            if url.scheme not in ('http', 'https') or not url.hostname or url.username:
                target = chat_url(room.id)
        except ValueError:
            target = chat_url(room.id)
        kind = getattr(action.type, 'name', None)
        label = (action.text or BUTTON_LABELS.get(kind) or 'Открыть на Playerok').strip()[:60]
        rows.append([InlineKeyboardButton(text=label or 'Открыть на Playerok', url=target)])
    return InlineKeyboardMarkup(inline_keyboard=rows[:24]) if rows else None
