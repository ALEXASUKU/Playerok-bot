import asyncio
from html import escape
from logging import getLogger
from urllib.parse import quote

from aiogram import Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from lib.util import iso_to_display_str
from pok.defs import DealFlow, DealStage, RoomKind
from . import keys
from .helpers import emit_overlay


router = Router(name='market')
logger = getLogger('cxh.ctrl')
STAGES = {
    DealStage.PAID: 'Оплачена',
    DealStage.PENDING: 'В ожидании',
    DealStage.SENT: 'Отправлена',
    DealStage.CONFIRMED: 'Завершена',
    DealStage.CONFIRMED_AUTOMATICALLY: 'Завершена автоматически',
    DealStage.ROLLED_BACK: 'Возврат',
    DealStage.HAS_PROBLEM: 'Спор',
    DealStage.FAILED: 'Отменена',
}
FILTERS = {
    'all': ('Все', None),
    'paid': ('К отправке', [DealStage.PAID, DealStage.PENDING]),
    'sent': ('Отправлены', [DealStage.SENT]),
    'done': ('Завершены', [DealStage.CONFIRMED, DealStage.CONFIRMED_AUTOMATICALLY]),
    'refund': ('Возвраты', [DealStage.ROLLED_BACK]),
}
REVIEW_FILTERS = {'all': ('Все', None), **{str(stars): (f'{stars} ★', stars) for stars in range(5, 0, -1)}}


def _account():
    from bot.core import live_bridge
    bridge = live_bridge()
    return bridge.account if bridge else None


def _peer(chat, seller_id):
    return next((user.username for user in (chat.users or [])
                 if user and user.id != seller_id and user.username), '')


def _status(deal):
    return 'Спор' if deal.has_problem else STAGES.get(deal.status, 'Неизвестен')


def _button(text, data):
    return InlineKeyboardButton(text=text, callback_data=data.pack())


def _home():
    return _button('⬅ Главное меню', keys.PduRootNav(to='default'))


async def _show(callback, state, text, rows):
    await emit_overlay(state, callback.message, text, InlineKeyboardMarkup(inline_keyboard=rows), callback)


class CursorPages:
    def __init__(self, state, data, context, page, make_callback):
        self.state = state
        self.marks = data.get('market_cursors') or {}
        self.context = context
        self.entries = self.marks.get(context) or [None]
        self.page = page
        self.callback = make_callback

    def cursor(self):
        if not 0 <= self.page < len(self.entries):
            raise ValueError('Устаревшая страница')
        return self.entries[self.page]

    async def keyboard(self, info, previous='◀ Назад', following='Далее ▶'):
        page = self.page
        row = [_button(previous, self.callback(page - 1))] if page else []
        cursor = getattr(info, 'end_cursor', None) if getattr(info, 'has_next_page', False) else None
        entries = self.entries[:page + 1]
        if page < 100 and cursor and cursor not in entries:
            entries.append(cursor)
            row.append(_button(following, self.callback(page + 1)))
        self.marks.pop(self.context, None)
        self.marks[self.context] = entries
        await self.state.update_data(market_cursors=dict(list(self.marks.items())[-12:]))
        return [row] if row else []


@router.callback_query(keys.PduMarketList.filter())
async def market_list(callback: CallbackQuery, state: FSMContext, callback_data: keys.PduMarketList):
    await state.set_state(None)
    section, selected, page = callback_data.section, callback_data.selected, callback_data.page
    filters = REVIEW_FILTERS if section == 'reviews' else FILTERS
    if section not in ('chats', 'sales', 'reviews') or selected not in filters:
        return await callback.answer('Раздел устарел. Откройте главное меню.', show_alert=True)
    account = _account()
    if account is None:
        return await callback.answer('Playerok ещё подключается. Проверьте /status.', show_alert=True)

    def at_page(number):
        return keys.PduMarketList(section=section, selected=selected, page=number)

    pages = CursorPages(state, await state.get_data(), f'{account.id}/{section}/{selected}', page, at_page)
    rows = []
    details = []
    try:
        cursor = pages.cursor()
        if section == 'chats':
            result = await asyncio.to_thread(account.load_chats, count=8, type=RoomKind.PM, after_cursor=cursor)
            title = '💬 <b>Чаты с покупателями</b>'
            for room in result.chats:
                if room and room.id:
                    name = _peer(room, account.id) or 'Чат Playerok'
                    unread = f' · {room.unread_messages_counter} новых' if room.unread_messages_counter else ''
                    rows.append([_button(name[:42] + unread, keys.PduMarketCard(section='chats', ref=room.id))])
            has_records = bool(result.chats)
        elif section == 'reviews':
            label, rating = REVIEW_FILTERS[selected]
            result = await asyncio.to_thread(account.load_reviews, rating=rating, after_cursor=cursor)
            title = f'⭐ <b>Отзывы магазина</b> · {label}'
            buttons = [_button(f'✓ {label}' if key == selected else label, keys.PduMarketList(section=section, selected=key))
                       for key, (label, _) in REVIEW_FILTERS.items()]
            rows.extend([buttons[:3], buttons[3:]])
            for entry in result.reviews:
                if entry is None:
                    continue
                author = escape((getattr(entry.creator, 'username', None) or 'Покупатель')[:45])
                comment = escape((entry.text or 'Без комментария')[:240])
                details.append(f'<b>{entry.rating or "—"} ★ · {author}</b>\n{comment}')
            has_records = bool(details)
        else:
            label, stages = FILTERS[selected]
            result = await asyncio.to_thread(account.load_deals, count=8, direction=DealFlow.OUT,
                                             statuses=stages, after_cursor=cursor)
            title = f'🧾 <b>Продажи</b> · {label}'
            filters = [_button(f'✓ {label}' if key == selected else label, keys.PduMarketList(section=section, selected=key))
                       for key, (label, _) in FILTERS.items()]
            rows.extend([filters[:3], filters[3:]])
            for deal in result.deals:
                if deal and deal.id:
                    item = getattr(deal.item, 'name', None) or 'Объявление'
                    rows.append([_button(f'{item[:30]} · {_status(deal)}', keys.PduMarketCard(section='sales', ref=deal.id))])
            has_records = bool(result.deals)
    except Exception as error:
        logger.warning('Раздел %s: %s', section, type(error).__name__)
        return await _show(callback, state, 'Список недоступен. Откройте первую страницу.',
                           [[_button('Обновить', at_page(0))], [_home()]])
    rows.extend(await pages.keyboard(result.page_info))
    rows.extend([[_button('🔄 Обновить список', at_page(0))], [_home()]])
    await state.update_data(market_return=at_page(page).pack(), market_return_section=section)
    summary = f'Страница {page + 1}.' if has_records else 'Пока пусто.'
    return await _show(callback, state, '\n\n'.join([f'{title}\n{summary}', *details]), rows)


@router.callback_query(keys.PduMarketCard.filter())
async def market_card(callback: CallbackQuery, state: FSMContext, callback_data: keys.PduMarketCard):
    await state.set_state(None)
    section, ref, page = callback_data.section, callback_data.ref, callback_data.page
    if section not in ('chats', 'sales') or not ref:
        return await callback.answer('Карточка устарела. Откройте список.', show_alert=True)
    account = _account()
    if account is None:
        return await callback.answer('Playerok ещё подключается. Проверьте /status.', show_alert=True)
    data = await state.get_data()
    back = keys.PduMarketList(section=section).pack()
    if data.get('market_return_section') == section:
        back = data.get('market_return') or back
    try:
        if section == 'chats':
            text, rows = await _chat_card(account, state, data, ref, page)
        else:
            text, rows = await _sale_card(account, ref)
    except Exception as error:
        logger.warning('Карточка %s: %s', section, type(error).__name__)
        text, rows = 'Карточка недоступна. Откройте её из списка ещё раз.', []
    return await _show(callback, state, text, [*rows, [InlineKeyboardButton(text='⬅ К списку', callback_data=back), _home()]])


async def _chat_card(account, state, data, ref, page):
    pages = CursorPages(state, data, f'{account.id}/chat/{ref}', page,
                       lambda number: keys.PduMarketCard(section='chats', ref=ref, page=number))
    cursor = pages.cursor()
    chat = await asyncio.to_thread(account.load_chat, ref)
    if chat is None or chat.id != ref:
        raise ValueError('Чат недоступен')
    result = await asyncio.to_thread(account.load_messages, ref, count=6, after_cursor=cursor)
    name = _peer(chat, account.id)
    rows = await pages.keyboard(result.page_info, '◀ Новее', 'Раньше ▶')
    rows.append([InlineKeyboardButton(text='↗ Открыть на Playerok', url=f'https://playerok.com/chats/{quote(ref, safe="")}')])
    if name and chat.is_texting_allowed is not False:
        rows.append([_button('💬 Ответить', keys.PduNickMemo(name=name, do='send_mess')),
                     _button('📋 Шаблоны', keys.PduNickMemo(name=name, do='tpl_list'))])
    lines = [f'💬 <b>{escape(name or "Чат Playerok")}</b> · экран {page + 1}']
    for msg in reversed(result.messages):
        sender = getattr(msg.user, 'username', None) or 'Playerok'
        if getattr(msg.user, 'id', None) == account.id:
            sender = 'Вы'
        date = iso_to_display_str(msg.created_at) if msg.created_at else ''
        body = escape((msg.text or ('[Вложение]' if msg.file else '[Событие]'))[:350])
        lines.append(f'<b>{escape(sender[:40])}</b> {escape(date or "")}\n{body}')
    if len(lines) == 1:
        lines.append('Сообщений нет.')
    return '\n\n'.join(lines), rows


async def _sale_card(account, ref):
    deal = await asyncio.to_thread(account.load_deal, ref)
    if deal is None or deal.id != ref or deal.direction != DealFlow.OUT:
        raise ValueError('Продажа недоступна')
    name = getattr(deal.item, 'name', None) or 'Объявление'
    buyer = getattr(deal.user, 'username', None) or '—'
    price = getattr(deal.item, 'price', None)
    lines = [f'🧾 <b>{escape(name[:100])}</b>', f'Статус · <b>{_status(deal)}</b>', f'Покупатель · {escape(buyer)}']
    if price is not None:
        lines.append(f'Цена лота · {escape(str(price))} ₽')
    if deal.created_at:
        lines.append(f'Создана · {escape(iso_to_display_str(deal.created_at) or "—")}')
    if deal.review and deal.review.rating:
        lines.append(f'Отзыв · {deal.review.rating}/5')
        if deal.review.text:
            lines.append(f'<blockquote>{escape(deal.review.text[:500])}</blockquote>')
    rows = [[InlineKeyboardButton(text='↗ Сделка на Playerok', url=f'https://playerok.com/deal/{quote(ref, safe="")}')]]
    if deal.chat and deal.chat.id:
        rows.append([_button('💬 Чат', keys.PduMarketCard(section='chats', ref=deal.chat.id))])
    if deal.status in (DealStage.PAID, DealStage.PENDING, DealStage.SENT) and not deal.has_problem:
        actions = [_button('↩ Возврат', keys.PduDealMemo(de_id=ref, do='refund'))]
        if deal.status != DealStage.SENT:
            actions.insert(0, _button('✓ Отметить отправленным', keys.PduDealMemo(de_id=ref, do='complete')))
        rows.append(actions)
    return '\n'.join(lines), rows
