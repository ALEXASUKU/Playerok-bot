import asyncio
from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from aiogram.types import Chat, Message, Update

from ctrl import forum
from pok.defs import RoomKind
from pok.gql import chat_message
from tests import test_panel_smoke as smoke


smoke_panel = smoke.smoke_panel


def test_import_and_outbound_deduplicate_across_restarts(monkeypatch, tmp_path):
    stored = {}
    monkeypatch.setattr(forum.AppDb, 'set', lambda name, data: stored.update({name: deepcopy(data)}))
    monkeypatch.setattr(forum.AppDb, 'get', lambda name: deepcopy(stored.get(name)))
    monkeypatch.setattr(forum.forum_history, 'DATABASE', tmp_path / 'history.sqlite3')
    buyer = SimpleNamespace(id='buyer', username='buyer', avatar_url='https://i.playerok.com/avatar.png')
    latest = chat_message({'id': 'message-1', 'text': 'Есть в наличии?', 'user': {'id': 'buyer', 'username': 'buyer'}})
    earlier = chat_message({'id': 'message-0', 'text': 'Привет', 'user': {'id': 'buyer', 'username': 'buyer'}})
    from pok.defs import DealFlow, DealStage
    sale = SimpleNamespace(id='sale', direction=DealFlow.OUT, status=DealStage.PAID, has_problem=False,
                           item=SimpleNamespace(name='Ключ Steam', price=120))
    room = SimpleNamespace(id='room', type=RoomKind.PM, users=[buyer], deals=[sale])
    account = SimpleNamespace(id='seller', load_chats=Mock(side_effect=[
        SimpleNamespace(chats=[room], page_info=SimpleNamespace(end_cursor='p2', has_next_page=True)),
        SimpleNamespace(chats=[], page_info=None),
        SimpleNamespace(chats=[room], page_info=None),
    ]))
    account.load_chat = Mock(return_value=room)
    account.load_messages = Mock(return_value=SimpleNamespace(messages=[latest, earlier], page_info=None))
    bot = SimpleNamespace(create_forum_topic=AsyncMock(return_value=SimpleNamespace(message_thread_id=10)),
                          send_message=AsyncMock(), send_photo=AsyncMock(return_value=SimpleNamespace(message_id=99)),
                          pin_chat_message=AsyncMock(), edit_message_caption=AsyncMock())
    message = SimpleNamespace(chat=SimpleNamespace(id=-100), message_thread_id=10, message_id=55)

    async def run():
        bridge = forum.ForumBridge(bot)
        assert await bridge.bind(-100, 'seller')
        assert await bridge.import_rooms(account, -100) == (1, 0)
        assert await bridge.claim_reply(message, 'different-account') is None
        assert await bridge.claim_reply(message, 'seller') == 'room'
        restarted = forum.ForumBridge(bot)
        assert await restarted.import_rooms(account, -100) == (0, 0)
        assert await restarted.claim_reply(message, 'seller') is None
        await restarted.publish('seller', room, latest)
        message.chat.id = -999
        assert await restarted.claim_reply(message, 'seller') is None
        assert await restarted.unbind(-100)
        assert restarted.group('seller') is None

    asyncio.run(run())
    bot.create_forum_topic.assert_awaited_once()
    bot.send_photo.assert_awaited_once()
    assert 'Ключ Steam' in bot.send_photo.call_args.kwargs['caption']
    assert bot.send_photo.call_args.kwargs['photo'] == buyer.avatar_url
    assert 'buyer' in bot.send_message.call_args_list[0].kwargs['text']
    assert 'Привет' in bot.send_message.call_args_list[0].kwargs['text']
    assert 'Есть в наличии?' in bot.send_message.call_args_list[1].kwargs['text']
    assert bot.send_message.await_count == 2
    assert account.load_chats.call_args_list[1].kwargs['after_cursor'] == 'p2'


def test_background_sync_restores_missing_topics_and_messages(monkeypatch, tmp_path):
    stored = {'playerok_forum': {'group': -100, 'seller': 'shop', 'active': True,
                                 'topics': {'old': {'thread': 10, 'card_id': 50, 'outgoing': []}},
                                 'history_version': 1}}
    monkeypatch.setattr(forum.AppDb, 'set', lambda name, data: stored.update({name: deepcopy(data)}))
    monkeypatch.setattr(forum.AppDb, 'get', lambda name: deepcopy(stored.get(name)))
    monkeypatch.setattr(forum.forum_history, 'DATABASE', tmp_path / 'history.sqlite3')
    seen = chat_message({'id': 'seen', 'text': 'Уже в Telegram'})
    missed = chat_message({'id': 'missed', 'text': 'Пропущенное сообщение'})
    fresh = chat_message({'id': 'fresh', 'text': 'Новое сообщение'})
    later = chat_message({'id': 'later', 'text': 'Второе новое сообщение'})
    old_room = SimpleNamespace(id='old', type=RoomKind.PM, users=[], last_message=missed)
    new_room = SimpleNamespace(id='new', type=RoomKind.PM, users=[], last_message=fresh)
    histories = {'old': [missed, seen], 'new': [fresh]}

    def page(room_id, **kwargs):
        return SimpleNamespace(messages=histories[room_id], page_info=None)

    account = SimpleNamespace(id='shop', load_chats=Mock(return_value=SimpleNamespace(
        chats=[old_room, new_room], page_info=None)), load_messages=Mock(side_effect=page),
        load_chat=Mock(side_effect={'old': old_room, 'new': new_room}.get))
    bot = SimpleNamespace(create_forum_topic=AsyncMock(return_value=SimpleNamespace(message_thread_id=11)),
                          send_message=AsyncMock(return_value=SimpleNamespace(message_id=51)),
                          edit_message_text=AsyncMock(), pin_chat_message=AsyncMock())
    forum.forum_history.record(-100, 10, seen.id)

    async def run():
        bridge = forum.ForumBridge(bot)
        assert await bridge.import_rooms(account, -100, incremental=True) == (1, 0)
        assert forum.forum_history.contains(-100, 10, missed.id)
        assert forum.forum_history.contains(-100, 11, fresh.id)
        assert stored['playerok_forum']['topics']['old']['history_head'] == missed.id
        assert account.load_messages.call_count == 2
        restarted = forum.ForumBridge(bot)
        assert await restarted.import_rooms(account, -100, incremental=True) == (0, 0)
        assert account.load_messages.call_count == 2
        old_room.last_message = later
        histories['old'].insert(0, later)
        assert await restarted.import_rooms(account, -100, incremental=True) == (0, 0)
        assert forum.forum_history.contains(-100, 10, later.id)
        assert account.load_messages.call_args.kwargs['count'] == 25

    asyncio.run(run())
    bot.create_forum_topic.assert_awaited_once()
    messages = [call.kwargs['text'] for call in bot.send_message.call_args_list]
    assert sum('Пропущенное сообщение' in text for text in messages) == 1
    assert sum('Второе новое сообщение' in text for text in messages) == 1
    assert not any('Уже в Telegram' in text for text in messages)


def test_only_configured_admin_can_reply_and_room_id_controls_routing(monkeypatch):
    monkeypatch.setattr(forum.AppConf, 'read', lambda _: {'bot': {'admins': [10]}})
    engine = SimpleNamespace(account=SimpleNamespace(id='seller'), _push=Mock(return_value=True))
    from collections import defaultdict
    bridge = SimpleNamespace(claim_reply=AsyncMock(return_value='exact-room'),
                             outbound=defaultdict(asyncio.Lock), record_reply=AsyncMock())
    monkeypatch.setattr(forum, '_engine', lambda: engine)
    monkeypatch.setattr(forum, '_forum', lambda: bridge)
    bot = SimpleNamespace(send_message=AsyncMock())
    user = SimpleNamespace(id=11, is_bot=False)
    message = SimpleNamespace(chat=SimpleNamespace(id=-100), from_user=user, bot=bot, is_topic_message=True,
                              sender_chat=None, message_thread_id=5, message_id=6, text='Готово', caption=None, photo=[])
    asyncio.run(forum.forum_reply(message))
    engine._push.assert_not_called()
    user.id = 10
    asyncio.run(forum.forum_reply(message))
    engine._push.assert_called_once_with('exact-room', 'Готово', report_uncertain=True)


def test_anonymous_bind_gets_instructions_in_general(monkeypatch):
    bot = SimpleNamespace(send_message=AsyncMock(), get_chat_member=AsyncMock())
    message = SimpleNamespace(chat=SimpleNamespace(id=-100), from_user=None, sender_chat=object(),
                              bot=bot, message_thread_id=1)
    asyncio.run(forum.forum_bind(message))
    assert 'от своего аккаунта' in bot.send_message.call_args.kwargs['text']
    assert bot.send_message.call_args.kwargs['message_thread_id'] is None
    bot.get_chat_member.assert_not_called()


def test_forum_bind_points_unregistered_user_to_private_login(monkeypatch):
    monkeypatch.setattr(forum.AppConf, 'read', lambda _: {'bot': {'admins': [7]}})
    bot = SimpleNamespace(send_message=AsyncMock(), get_chat_member=AsyncMock(),
                          me=AsyncMock(return_value=SimpleNamespace(username='example_bot')))
    message = SimpleNamespace(chat=SimpleNamespace(id=-100), from_user=SimpleNamespace(id=8, is_bot=False),
                              sender_chat=None, bot=bot, message_thread_id=None)
    asyncio.run(forum.forum_bind(message))
    assert '@example_bot' in bot.send_message.call_args.kwargs['text']
    bot.get_chat_member.assert_not_called()


def test_service_topics_are_labeled_and_notifications_cannot_send(monkeypatch, tmp_path):
    monkeypatch.setattr(forum.AppDb, 'set', Mock())
    monkeypatch.setattr(forum.AppDb, 'get', lambda _: {})
    monkeypatch.setattr(forum.forum_history, 'DATABASE', tmp_path / 'history.sqlite3')
    bot = SimpleNamespace(create_forum_topic=AsyncMock(side_effect=[
        SimpleNamespace(message_thread_id=10), SimpleNamespace(message_thread_id=11),
    ]), send_message=AsyncMock(return_value=SimpleNamespace(message_id=50)), pin_chat_message=AsyncMock())
    account = SimpleNamespace(id='seller', support_chat_id='support', system_chat_id='notifications')
    support = SimpleNamespace(id='support', type=None, users=[], is_texting_allowed=True)
    notifications = SimpleNamespace(id='notifications', type=None, users=[], is_texting_allowed=True)
    sent = chat_message({'id': 'support-message', 'text': 'Заявка принята', 'buttons': [
        {'type': 'REDIRECT', 'text': 'Чек-лист', 'url': 'https://playerok.com/terms-of-sale'},
        {'type': 'CURRENT_BALANCE', 'text': 'Баланс', 'url': None},
    ]})

    async def run():
        bridge = forum.ForumBridge(bot)
        await bridge.bind(-100, 'seller')
        await forum.relay(bridge, 'seller', support, sent, account=SimpleNamespace(
            **vars(account), load_chat=Mock(return_value=support)), raise_errors=True)
        await bridge.publish('seller', forum._normalized_room(account, notifications))
        target = SimpleNamespace(chat=SimpleNamespace(id=-100), message_thread_id=11, message_id=15)
        assert await bridge.claim_reply(target, 'seller') is None
        target.message_thread_id = 10
        assert await bridge.claim_reply(target, 'seller') == 'support'

    asyncio.run(run())
    assert bot.create_forum_topic.call_args_list[0].kwargs['icon_color'] == 0xFB6F5F
    assert '🔴 Поддержка Playerok' in bot.send_message.call_args_list[1].kwargs['text']
    buttons = bot.send_message.call_args_list[1].kwargs['reply_markup'].inline_keyboard
    assert buttons[0][0].text == 'Чек-лист' and buttons[0][0].url == 'https://playerok.com/terms-of-sale'
    assert buttons[1][0].text == 'Баланс' and buttons[1][0].url == 'https://playerok.com/chats/support'


def test_group_bind_reaches_router_but_group_admin_panel_stays_private(smoke_panel, monkeypatch):
    instance, session = smoke_panel
    result = SimpleNamespace(chats=[], page_info=None)
    account = SimpleNamespace(id='shop', load_chats=Mock(return_value=result))
    monkeypatch.setattr(forum, '_engine', lambda: SimpleNamespace(account=account))
    member = AsyncMock(side_effect=[SimpleNamespace(status='creator'), SimpleNamespace(can_manage_topics=True)])
    monkeypatch.setattr(instance.bot, 'get_chat_member', member)
    group = Chat(id=-100335, type='supergroup', is_forum=True)

    async def run():
        for update_id, text in enumerate(('/start', '/forum_bind@smoke_bot', '/logs',
                                          '/start@smoke_bot', '/status', '/forum_sync'), 77):
            message = Message(message_id=update_id, date=datetime.now(timezone.utc), chat=group,
                              from_user=smoke.user(), text=text)
            await instance.dp.feed_update(instance.bot, Update(update_id=update_id, message=message))

    asyncio.run(run())
    assert instance.forum.group('shop') == group.id
    assert member.await_count == 2
    assert session.calls.count('SendMessage') == 5
    assert session.calls.count('SetMyCommands') == 2
    assert any('Группа привязана' in text for text in session.texts)
    assert any('Откройте тему покупателя' in text for text in session.texts)
    assert any('Подключено тем' in text for text in session.texts)
