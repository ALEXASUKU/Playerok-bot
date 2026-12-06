import asyncio
from logging import getLogger
from pathlib import Path
from tempfile import TemporaryDirectory

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.types import LinkPreviewOptions, Message

from lib.cfg import AppConf
from lib.db import AppDb
from pok.defs import RoomKind
from pok.transport import MutationOutcomeUnknown


router = Router(name='forum')
router.message.filter(F.chat.type.in_({'group', 'supergroup'}))
logger = getLogger('cxh.forum')
FORUM_COMMANDS = {'/forum_bind', '/forum_sync', '/forum_unbind'}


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
    user = next((person.username for person in (room.users or [])
                 if person and person.id != seller_id and person.username), '')
    return ('Playerok · ' + (user or room.id))[:120]


class ForumBridge:
    def __init__(self, bot):
        self.bot = bot
        self.state = AppDb.get('playerok_forum') or {}
        self.lock = asyncio.Lock()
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

    @staticmethod
    async def _telegram(call, **kwargs):
        try:
            return await call(**kwargs)
        except TelegramRetryAfter as error:
            if error.retry_after > 30:
                raise
            await asyncio.sleep(error.retry_after + 0.3)
            return await call(**kwargs)

    async def _topic(self, group_id, seller_id, room):
        topics = self.state['topics']
        topic = topics.get(room.id)
        if topic:
            return topic, False
        opened = await self._telegram(self.bot.create_forum_topic, chat_id=group_id, name=_topic_name(room, seller_id))
        topic = {'thread': opened.message_thread_id, 'incoming': [], 'outgoing': [], 'ready': False}
        topics[room.id] = topic
        self._save()
        return topic, True

    async def _send_to_topic(self, group_id, topic, text):
        await self._telegram(self.bot.send_message, chat_id=group_id, message_thread_id=topic['thread'],
                             text=text, link_preview_options=LinkPreviewOptions(is_disabled=True))

    async def publish(self, seller_id, room, incoming=None, *, target_group=None):
        from bot._forge import _build_plain
        if room.type != RoomKind.PM or not room.id:
            return False
        async with self.lock:
            group_id = self.group(seller_id)
            if group_id is None or (target_group is not None and group_id != target_group):
                return False
            topic, created = await self._topic(group_id, seller_id, room)
            try:
                if not topic.get('ready'):
                    await self._send_to_topic(group_id, topic,
                                              f'Чат Playerok · https://playerok.com/chats/{room.id}\n'
                                              'Текст и фото от администратора Velqo в этой теме отправляются покупателю.')
                    topic['ready'] = True
                    self._save()
                event = incoming or (room.last_message if created else None)
                if event is not None and event.id not in topic['incoming']:
                    sender = getattr(event.user, 'username', None) or 'Playerok'
                    if getattr(event.user, 'id', None) == seller_id:
                        sender = 'Вы'
                    body = _build_plain(event) or '[Сообщение без текста]'
                    await self._send_to_topic(group_id, topic, f'{sender[:60]}\n{body[:3800]}')
                    topic['incoming'] = [*topic['incoming'][-63:], event.id]
                    self._save()
            except TelegramBadRequest as error:
                if 'thread not found' in error.message.lower():
                    self.state['topics'].pop(room.id, None)
                    self._save()
                raise
            return created

    async def import_rooms(self, account, group_id):
        if self.syncing:
            return None
        self.syncing = True
        created = skipped = 0
        cursor = None
        visited = set()
        try:
            while self.group(account.id) == group_id:
                result = await asyncio.to_thread(account.load_chats, count=24, type=RoomKind.PM, after_cursor=cursor)
                for room in result.chats:
                    if self.group(account.id) != group_id:
                        break
                    if room is None:
                        continue
                    try:
                        created += await self.publish(account.id, room, target_group=group_id)
                    except TelegramAPIError as error:
                        skipped += 1
                        logger.warning('Импорт темы Telegram: %s', type(error).__name__)
                        if isinstance(error, TelegramRetryAfter):
                            return created, skipped
                info = result.page_info
                if not info or not info.has_next_page:
                    break
                cursor = info.end_cursor
                if not cursor or cursor in visited:
                    raise ValueError('Курсор чатов Playerok не изменился')
                visited.add(cursor)
            return created, skipped
        finally:
            self.syncing = False

    async def claim_reply(self, message, seller_id):
        async with self.lock:
            if self.group(seller_id) != message.chat.id or not message.message_thread_id:
                return None
            for room_id, topic in self.state['topics'].items():
                if topic['thread'] != message.message_thread_id:
                    continue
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
    await _reply(message, 'Группа привязана. Начинаю импорт чатов Playerok.')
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
    await _reply(message, f'Новых тем · {created}\nОшибок · {errors}\nДля повторного импорта используйте /forum_sync.')


@router.message(Command('forum_sync'))
async def forum_sync(message: Message):
    if not await _check_command_user(message):
        return
    engine, forum = _engine(), _forum()
    if not engine or not forum or forum.group(engine.account.id) != message.chat.id:
        return await _reply(message, 'Сначала привяжите эту группу командой /forum_bind.')
    await _import(message, forum, engine.account)


@router.message(Command('forum_unbind'))
async def forum_unbind(message: Message):
    if not await _check_command_user(message):
        return
    forum = _forum()
    if forum and await forum.unbind(message.chat.id):
        await _reply(message, 'Связь с магазином отключена. Темы остаются в группе.')
    else:
        await _reply(message, 'Эта группа пока не привязана к Velqo.')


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
        if message.photo:
            with TemporaryDirectory() as directory:
                photo = Path(directory) / 'photo.jpg'
                await message.bot.download(message.photo[-1], destination=photo)
                sent = await asyncio.to_thread(engine._push, room_id, text or None, str(photo), report_uncertain=True)
        else:
            sent = await asyncio.to_thread(engine._push, room_id, text, report_uncertain=True)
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


async def relay(forum, seller_id, room, message):
    try:
        await forum.publish(seller_id, room, message)
    except Exception as error:
        logger.warning('Сообщение не доставлено в тему Telegram: %s', type(error).__name__)
