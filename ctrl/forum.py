import asyncio
from collections import defaultdict
from copy import copy
from logging import getLogger
from pathlib import Path
from tempfile import TemporaryDirectory

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.types import BotCommand, BotCommandScopeChat, LinkPreviewOptions, Message

from lib.cfg import AppConf
from lib.db import AppDb
from lib import forum_history
from pok.defs import RoomKind
from pok.transport import MutationOutcomeUnknown
from .forum_cards import SPECIAL_TITLES, customer, message_buttons, message_card, message_image, profile_card


router = Router(name='forum')
router.message.filter(F.chat.type.in_({'group', 'supergroup'}))
logger = getLogger('cxh.forum')
FORUM_COMMANDS = {'/forum_bind', '/forum_sync', '/forum_unbind'}
FORUM_MENU = [
    BotCommand(command='start', description='Как пользоваться темами'),
    BotCommand(command='status', description='Состояние синхронизации Playerok'),
    BotCommand(command='forum_sync', description='Загрузить чаты и сообщения'),
    BotCommand(command='forum_bind', description='Подключить магазин к группе'),
    BotCommand(command='forum_unbind', description='Отключить пересылку в группу'),
]
FORUM_SYNC_INTERVAL = 60
ROOM_TYPES = {RoomKind.PM, *SPECIAL_TITLES}
SPECIAL_ROOMS = {'support_chat_id': RoomKind.SUPPORT, 'system_chat_id': RoomKind.NOTIFICATIONS}


def _engine():
    from bot.core import live_bridge
    return live_bridge()


def _forum():
    from .panel import get_panel
    panel = get_panel()
    return panel.forum if panel else None


def _admin(message):
    user = message.from_user
    return (user is not None and not user.is_bot and message.sender_chat is None
            and user.id in AppConf.read('config')['bot']['admins'])


def _bound_group(message: Message) -> bool:
    forum = _forum()
    return bool(forum and forum.state.get('active') and forum.state.get('group') == message.chat.id)


def handles_group_message(message: Message) -> bool:
    if message.chat.type not in ('group', 'supergroup'):
        return False
    words = (message.text or '').split(maxsplit=1)
    if words and words[0].partition('@')[0] in FORUM_COMMANDS:
        return True
    return _bound_group(message)


def _topic_name(room, seller_id):
    if room.type in SPECIAL_TITLES:
        return SPECIAL_TITLES[room.type]
    return ('💬 ' + (getattr(customer(room, seller_id), 'username', None) or room.id))[:120]


def room_kind(account, room):
    for field, kind in SPECIAL_ROOMS.items():
        if room.id and room.id == getattr(account, field, None):
            return kind
    return room.type


def _normalized_room(account, room):
    kind = room_kind(account, room)
    if kind == room.type:
        return room
    normalized = copy(room)
    normalized.type = kind
    return normalized


class ForumBridge:
    def __init__(self, bot):
        self.bot = bot
        self.state = AppDb.get('playerok_forum') or {}
        self.lock = asyncio.Lock()
        self.outbound = defaultdict(asyncio.Lock)
        self.syncing = False

    def _save(self):
        AppDb.set('playerok_forum', self.state)

    def group(self, account_id):
        if self.state.get('seller') == account_id and self.state.get('active'):
            return self.state['group']
        return None

    async def bind(self, group_id, account_id):
        async with self.lock:
            if self.state.get('active') and self.state.get('group') != group_id:
                return False
            if self.state.get('group') != group_id or self.state.get('seller') != account_id:
                self.state = {'group': group_id, 'seller': account_id, 'topics': {}}
            self.state['active'] = True
            self._save()
            return True

    async def unbind(self, group_id):
        async with self.lock:
            if self.state.get('group') != group_id or not self.state.get('active'):
                return False
            self.state['active'] = False
            self._save()
            return True

    async def set_commands(self, group_id, *, remove=False):
        scope = BotCommandScopeChat(chat_id=group_id)
        for language in (None, 'ru'):
            try:
                if remove:
                    await self.bot.delete_my_commands(scope=scope, language_code=language)
                else:
                    await self.bot.set_my_commands(FORUM_MENU, scope=scope, language_code=language)
            except TelegramAPIError as error:
                logger.warning('Меню команд Telegram-форума: %s', type(error).__name__)

    @staticmethod
    async def _telegram(call, **kwargs):
        while True:
            try:
                return await call(**kwargs)
            except TelegramRetryAfter as error:
                await asyncio.sleep(error.retry_after + 0.3)

    async def _topic(self, group_id, seller_id, room):
        topics = self.state['topics']
        topic = topics.get(room.id)
        if topic:
            return topic, False
        color = {RoomKind.SUPPORT: 0xFB6F5F, RoomKind.NOTIFICATIONS: 0xFFD67E}.get(room.type, 0x6FB9F0)
        opened = await self._telegram(self.bot.create_forum_topic, chat_id=group_id, name=_topic_name(room, seller_id),
                                      icon_color=color)
        topic = {'thread': opened.message_thread_id, 'outgoing': []}
        topics[room.id] = topic
        self._save()
        return topic, True

    async def _send_to_topic(self, group_id, topic, text, markup=None):
        return await self._telegram(self.bot.send_message, chat_id=group_id, message_thread_id=topic['thread'],
                                    text=text, parse_mode='HTML', reply_markup=markup,
                                    link_preview_options=LinkPreviewOptions(is_disabled=True))

    async def _profile(self, group_id, seller_id, room, topic, history):
        text, markup, avatar = profile_card(room, seller_id, history)
        card_id = topic.get('card_id')
        sent = None
        if card_id and (topic.get('card_photo') or not avatar):
            try:
                options = {'chat_id': group_id, 'message_id': card_id, 'parse_mode': 'HTML', 'reply_markup': markup}
                if topic.get('card_photo'):
                    await self._telegram(self.bot.edit_message_caption, **options, caption=text)
                else:
                    await self._telegram(self.bot.edit_message_text, **options, text=text,
                                         link_preview_options=LinkPreviewOptions(is_disabled=True))
                return
            except TelegramBadRequest as error:
                if 'message is not modified' in error.message.lower():
                    return
                if 'message to edit not found' not in error.message.lower():
                    raise
        if avatar:
            try:
                sent = await self._telegram(self.bot.send_photo, chat_id=group_id, message_thread_id=topic['thread'],
                                            photo=avatar, caption=text, parse_mode='HTML', reply_markup=markup)
            except TelegramBadRequest:
                logger.debug('Telegram не загрузил аватар покупателя по URL')
        topic['card_photo'] = sent is not None
        if sent is None:
            sent = await self._send_to_topic(group_id, topic, text, markup)
        topic['card_id'] = sent.message_id
        self._save()
        try:
            await self._telegram(self.bot.pin_chat_message, chat_id=group_id, message_id=sent.message_id,
                                 disable_notification=True)
            if card_id and card_id != sent.message_id:
                await self._telegram(self.bot.unpin_chat_message, chat_id=group_id, message_id=card_id)
        except TelegramAPIError:
            logger.debug('Telegram не разрешил закрепить карточку покупателя')

    async def publish(self, seller_id, room, incoming=None, *, target_group=None, history=None):
        if room.type not in ROOM_TYPES or not room.id:
            return False
        async with self.lock:
            group_id = self.group(seller_id)
            if group_id is None or (target_group is not None and group_id != target_group):
                return False
            topic, created = await self._topic(group_id, seller_id, room)
            try:
                status = getattr(room, 'is_texting_allowed', None)
                read_only = room.type == RoomKind.NOTIFICATIONS or status is False or (
                    status is None and topic.get('read_only', room.type == RoomKind.SUPPORT))
                if topic.get('read_only') != read_only:
                    topic['read_only'] = read_only
                    self._save()
                if 'incoming' in topic:
                    forum_history.record(group_id, topic['thread'], *topic['incoming'])
                    del topic['incoming']
                    self._save()
                is_new = (incoming is not None and incoming.id and not getattr(incoming, 'deleted_at', None)
                          and not forum_history.contains(group_id, topic['thread'], incoming.id))
                if not topic.get('card_id') or history is not None:
                    await self._profile(group_id, seller_id, room, topic, history or ())
                if is_new:
                    parts = message_card(room, incoming, seller_id)
                    image = message_image(incoming)
                    markup = message_buttons(room, incoming)
                    if image and len(parts[0]) <= 950:
                        try:
                            await self._telegram(self.bot.send_photo, chat_id=group_id, message_thread_id=topic['thread'],
                                                 photo=image, caption=parts[0], parse_mode='HTML', reply_markup=markup)
                            parts.pop(0)
                            markup = None
                        except TelegramBadRequest:
                            logger.debug('Telegram не загрузил изображение из сообщения Playerok')
                    for index, part in enumerate(parts):
                        await self._send_to_topic(group_id, topic, part, markup if index == 0 else None)
                    forum_history.record(group_id, topic['thread'], incoming.id)
            except TelegramBadRequest as error:
                if 'thread not found' in error.message.lower():
                    self.state['topics'].pop(room.id, None)
                    self._save()
                raise
            return created

    async def _history(self, account, room_id, group_id, stop_at=None):
        cursor = None
        visited = set()
        messages = []
        while self.group(account.id) == group_id:
            page = await asyncio.to_thread(account.load_messages, room_id, count=25 if stop_at else 50,
                                           after_cursor=cursor)
            for message in page.messages:
                if not message or not message.id:
                    continue
                if message.id == stop_at:
                    return messages
                if not message.deleted_at:
                    messages.append(message)
            info = page.page_info
            if not info or not info.has_next_page:
                return messages
            cursor = info.end_cursor
            if not cursor or cursor in visited:
                raise ValueError('Курсор истории Playerok не изменился')
            visited.add(cursor)
        return messages

    async def _import_room(self, account, room_id, summary, group_id, *, incremental):
        topic = self.state['topics'].get(room_id) or {}
        checkpoint = topic.get('history_head') if incremental and topic.get('card_id') else None
        if checkpoint and getattr(getattr(summary, 'last_message', None), 'id', None) == checkpoint:
            return False
        history = await self._history(account, room_id, group_id, stop_at=checkpoint)
        if self.group(account.id) != group_id or (checkpoint and not history):
            return False
        detailed = await asyncio.to_thread(account.load_chat, room_id) or summary
        if detailed is None:
            return False
        detailed = _normalized_room(account, detailed)
        refresh_card = not checkpoint or any(message.deal for message in history)
        created = await self.publish(account.id, detailed, target_group=group_id,
                                     history=history if refresh_card else None)
        for item in reversed(history):
            if self.group(account.id) != group_id:
                return created
            await relay(self, account.id, detailed, item, target_group=group_id, raise_errors=True)
        async with self.lock:
            topic = self.state['topics'].get(room_id) if self.group(account.id) == group_id else None
            if history and topic and topic.get('history_head') != history[0].id:
                topic['history_head'] = history[0].id
                self._save()
        return created

    async def _rooms(self, account, group_id):
        added = set()
        for field in SPECIAL_ROOMS:
            ref = getattr(account, field, None)
            if ref and ref not in added:
                added.add(ref)
                yield ref, None
        cursor = None
        visited = set()
        while self.group(account.id) == group_id:
            result = await asyncio.to_thread(account.load_chats, count=24, type=RoomKind.PM, after_cursor=cursor)
            for room in result.chats:
                if room and room.id not in added:
                    added.add(room.id)
                    yield room.id, room
            info = result.page_info
            if not info or not info.has_next_page:
                return
            cursor = info.end_cursor
            if not cursor or cursor in visited:
                raise ValueError('Курсор чатов Playerok не изменился')
            visited.add(cursor)

    async def import_rooms(self, account, group_id, *, incremental=False):
        if self.syncing:
            return None
        self.syncing = True
        created = skipped = 0
        try:
            async for room_id, room in self._rooms(account, group_id):
                if self.group(account.id) != group_id:
                    break
                try:
                    created += await self._import_room(account, room_id, room, group_id, incremental=incremental)
                except Exception as error:
                    skipped += 1
                    logger.warning('Импорт истории чата: %s', type(error).__name__)
                    if isinstance(error, TelegramRetryAfter):
                        return created, skipped
            if not skipped and self.group(account.id) == group_id and not self.state.get('history_version'):
                self.state['history_version'] = 1
                self._save()
            return created, skipped
        finally:
            self.syncing = False

    async def sync_forever(self):
        ready = False
        while True:
            engine = _engine()
            group_id = self.group(engine.account.id) if engine else None
            if group_id is not None:
                try:
                    counts = await self.import_rooms(engine.account, group_id, incremental=True)
                    if counts is not None and (not ready or any(counts)):
                        logger.info('Сверка Telegram-форума: новых тем %s, ошибок %s', *counts)
                    ready = counts is not None and not counts[1]
                except Exception as error:
                    ready = False
                    logger.warning('Сверка Telegram-форума: %s', type(error).__name__)
            else:
                ready = False
            await asyncio.sleep(FORUM_SYNC_INTERVAL if group_id is not None else 5)

    async def record_reply(self, message, seller_id, room_id, delivered_id):
        async with self.lock:
            if delivered_id and self.group(seller_id) == message.chat.id:
                topic = self.state['topics'].get(room_id)
                if topic and topic['thread'] == message.message_thread_id:
                    forum_history.record(message.chat.id, topic['thread'], delivered_id)

    async def claim_reply(self, message, seller_id):
        async with self.lock:
            if self.group(seller_id) != message.chat.id or not message.message_thread_id:
                return None
            for room_id, topic in self.state['topics'].items():
                if topic['thread'] != message.message_thread_id:
                    continue
                if topic.get('read_only'):
                    return None
                if message.message_id in topic['outgoing']:
                    return None
                topic['outgoing'] = [*topic['outgoing'][-127:], message.message_id]
                self._save()
                return room_id
        return None


async def _reply(message, text):
    thread = message.message_thread_id if message.message_thread_id not in (None, 1) else None
    try:
        await message.bot.send_message(chat_id=message.chat.id, message_thread_id=thread, text=text)
    except TelegramBadRequest as error:
        if thread is None or 'thread not found' not in error.message.lower():
            raise
        await message.bot.send_message(chat_id=message.chat.id, text=text)


async def _check_command_user(message):
    if message.sender_chat is not None:
        logger.info('Команда форума получена от имени чата')
        await _reply(message, 'Отправьте команду от своего аккаунта. Выберите свой профиль рядом со строкой ввода '
                              'или отключите «Анонимность» в правах своего аккаунта в этой группе.')
        return False
    if not _admin(message):
        logger.info('Команда форума получена без доступа к Velqo')
        username = (await message.bot.me()).username
        await _reply(message, f'Сначала откройте @{username} в личном чате и войдите в Velqo через /start. '
                              'Затем повторите команду в группе.')
        return False
    return True


@router.message(Command('forum_bind'))
async def forum_bind(message: Message):
    if not await _check_command_user(message):
        return
    logger.info('Получена команда /forum_bind')
    if not message.chat.is_forum:
        return await _reply(message, 'Включите «Темы» в настройках этой группы и повторите /forum_bind.')
    try:
        admin = await message.bot.get_chat_member(message.chat.id, message.from_user.id)
        bot = await message.bot.get_chat_member(message.chat.id, message.bot.id)
    except TelegramAPIError:
        return await _reply(message, 'Не удалось проверить права. Добавьте бота администратором и повторите команду.')
    if admin.status not in ('creator', 'administrator'):
        return await _reply(message, 'Команду должен выполнить администратор группы с доступом к Velqo.')
    if not getattr(bot, 'can_manage_topics', False):
        return await _reply(message, 'Дайте боту право «Управление темами» и повторите /forum_bind.')
    engine, forum = _engine(), _forum()
    if not engine or not forum:
        return await _reply(message, 'Playerok ещё подключается. Проверьте /status в личном чате с ботом.')
    if not await forum.bind(message.chat.id, engine.account.id):
        return await _reply(message, 'Магазин уже привязан к другой группе. Сначала выполните там /forum_unbind.')
    await _reply(message, 'Группа привязана. Загружаю переписки, карточки покупателей и заказы.')
    await forum.set_commands(message.chat.id)
    await _import(message, forum, engine.account)


async def _import(message, forum, account):
    try:
        counts = await forum.import_rooms(account, message.chat.id)
    except Exception as error:
        logger.warning('Импорт чатов Playerok: %s', type(error).__name__)
        return await _reply(message, 'Импорт прервался. Готовые темы сохранены. Повторите /forum_sync.')
    if counts is None:
        return await _reply(message, 'Импорт уже идёт.')
    created, errors = counts
    await _reply(message, f'Новых тем · {created}\nОшибок импорта · {errors}\nОбновить переписки можно через /forum_sync.')


@router.message(Command('forum_sync'))
async def forum_sync(message: Message):
    if not await _check_command_user(message):
        return
    engine, forum = _engine(), _forum()
    if not _bound_group(message):
        return await _reply(message, 'Сначала привяжите эту группу командой /forum_bind.')
    if not engine or forum.group(engine.account.id) != message.chat.id:
        return await _reply(message, 'Playerok ещё подключается. Проверьте /status.')
    await _import(message, forum, engine.account)


@router.message(Command('forum_unbind'))
async def forum_unbind(message: Message):
    if not await _check_command_user(message):
        return
    forum = _forum()
    if forum and await forum.unbind(message.chat.id):
        await _reply(message, 'Связь с магазином отключена. Темы остаются в группе.')
        await forum.set_commands(message.chat.id, remove=True)
    else:
        await _reply(message, 'Эта группа пока не привязана к Velqo.')


@router.message(Command('start', 'help', 'menu'), _bound_group)
async def forum_help(message: Message):
    if not await _check_command_user(message):
        return
    username = (await message.bot.me()).username
    await _reply(message, 'Эта группа подключена к Playerok. Откройте тему покупателя и напишите ответ прямо в ней.\n\n'
                          '/status — состояние связи и число тем\n'
                          '/forum_sync — сверить чаты и историю\n'
                          f'Управление магазином — в личном чате с @{username}.')


@router.message(Command('status', 'online'), _bound_group)
async def forum_status(message: Message):
    if not await _check_command_user(message):
        return
    engine, forum = _engine(), _forum()
    connected = engine and forum.group(engine.account.id) == message.chat.id
    connection = 'подключён' if connected else 'ожидается подключение'
    sync = 'идёт сверка' if forum.syncing else 'включена'
    await _reply(message, f'Playerok · {connection}\nПодключено тем · {len(forum.state["topics"])}\n'
                          f'Синхронизация · {sync}')


@router.message(F.text | F.photo, _bound_group)
async def forum_reply(message: Message):
    if not _admin(message) or not message.is_topic_message or (message.text or '').startswith('/'):
        return
    engine, forum = _engine(), _forum()
    if not engine or not forum:
        return
    text = (message.text or message.caption or '').strip()
    if not text and not message.photo:
        return
    room_id = await forum.claim_reply(message, engine.account.id)
    if not room_id:
        return
    try:
        async with forum.outbound[room_id]:
            if message.photo:
                with TemporaryDirectory() as directory:
                    photo = Path(directory) / 'photo.jpg'
                    await message.bot.download(message.photo[-1], destination=photo)
                    sent = await asyncio.to_thread(engine._push, room_id, text or None, str(photo), report_uncertain=True)
            else:
                sent = await asyncio.to_thread(engine._push, room_id, text, report_uncertain=True)
            if sent:
                await forum.record_reply(message, engine.account.id, room_id, getattr(sent, 'id', None))
    except MutationOutcomeUnknown:
        return await _reply(message, 'Playerok не подтвердил отправку. Проверьте сообщение в чате перед повтором.')
    except Exception as error:
        logger.warning('Ответ из Telegram: %s', type(error).__name__)
        return await _reply(message, 'Не удалось отправить сообщение в Playerok.')
    await _reply(message, '✓ Отправлено в Playerok.' if sent else 'Playerok не принял сообщение.')


@router.message(_bound_group)
async def forum_ignore_other_formats(message: Message):
    if _admin(message) and message.is_topic_message and (message.document or message.video or message.voice):
        forum, engine = _forum(), _engine()
        if forum and engine and forum.group(engine.account.id) == message.chat.id:
            await _reply(message, 'Для ответа покупателю отправьте текст или фото.')


async def relay(forum, seller_id, room, message, *, target_group=None, raise_errors=False, account=None):
    try:
        group_id = forum.group(seller_id)
        if group_id is None or (target_group is not None and target_group != group_id):
            return
        refresh_card = None
        if account is not None:
            room = _normalized_room(account, room)
            topic = forum.state.get('topics', {}).get(room.id) or {}
            if not topic.get('card_id') or message.deal:
                try:
                    detailed = await asyncio.to_thread(account.load_chat, room.id)
                except Exception:
                    detailed = None
                if detailed:
                    room = _normalized_room(account, detailed)
                if message.deal:
                    refresh_card = [message]
        if getattr(message.user, 'id', None) == seller_id:
            async with forum.outbound[room.id]:
                await forum.publish(seller_id, room, message, target_group=group_id, history=refresh_card)
        else:
            await forum.publish(seller_id, room, message, target_group=group_id, history=refresh_card)
    except Exception as error:
        if raise_errors:
            raise
        logger.warning('Сообщение не доставлено в тему Telegram: %s', type(error).__name__)
