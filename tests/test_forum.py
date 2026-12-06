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


def test_import_and_outbound_deduplicate_across_restarts(monkeypatch):
    stored = {}
    monkeypatch.setattr(forum.AppDb, 'set', lambda name, data: stored.update({name: deepcopy(data)}))
    monkeypatch.setattr(forum.AppDb, 'get', lambda name: deepcopy(stored.get(name)))
    buyer = SimpleNamespace(id='buyer', username='buyer')
    latest = chat_message({'id': 'message-1', 'text': 'Есть в наличии?', 'user': {'id': 'buyer', 'username': 'buyer'}})
    room = SimpleNamespace(id='room', type=RoomKind.PM, users=[buyer], last_message=latest)
    account = SimpleNamespace(id='seller', load_chats=Mock(side_effect=[
        SimpleNamespace(chats=[room], page_info=SimpleNamespace(end_cursor='p2', has_next_page=True)),
        SimpleNamespace(chats=[], page_info=None),
        SimpleNamespace(chats=[room], page_info=None),
    ]))
    bot = SimpleNamespace(create_forum_topic=AsyncMock(return_value=SimpleNamespace(message_thread_id=10)),
                          send_message=AsyncMock())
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
    assert bot.send_message.await_count == 2
    assert account.load_chats.call_args_list[1].kwargs['after_cursor'] == 'p2'


def test_only_configured_admin_can_reply_and_room_id_controls_routing(monkeypatch):
    monkeypatch.setattr(forum.AppConf, 'read', lambda _: {'bot': {'admins': [10]}})
    engine = SimpleNamespace(account=SimpleNamespace(id='seller'), _push=Mock(return_value=True))
    bridge = SimpleNamespace(claim_reply=AsyncMock(return_value='exact-room'))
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


def test_group_bind_reaches_router_but_group_admin_panel_stays_private(smoke_panel, monkeypatch):
    instance, session = smoke_panel
    result = SimpleNamespace(chats=[], page_info=None)
    account = SimpleNamespace(id='shop', load_chats=Mock(return_value=result))
    monkeypatch.setattr(forum, '_engine', lambda: SimpleNamespace(account=account))
    member = AsyncMock(side_effect=[SimpleNamespace(status='creator'), SimpleNamespace(can_manage_topics=True)])
    monkeypatch.setattr(instance.bot, 'get_chat_member', member)
    group = Chat(id=-100335, type='supergroup', is_forum=True)

    async def run():
        for update_id, text in enumerate(('/start', '/forum_bind@smoke_bot', '/logs'), 77):
            message = Message(message_id=update_id, date=datetime.now(timezone.utc), chat=group,
                              from_user=smoke.user(), text=text)
            await instance.dp.feed_update(instance.bot, Update(update_id=update_id, message=message))

    asyncio.run(run())
    assert instance.forum.group('shop') == group.id
    assert member.await_count == 2
    assert session.calls.count('SendMessage') == 2
    assert any('Группа привязана' in text for text in session.texts)
