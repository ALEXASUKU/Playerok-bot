import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

from ctrl import keys, market
from pok.defs import DealFlow, DealStage, RoomKind
from tests import test_panel_smoke as smoke


smoke_panel = smoke.smoke_panel


def press(panel, *entries):
    async def run():
        for data in entries:
            await panel.dp.feed_update(panel.bot, smoke.callback_update(data.pack()))
    asyncio.run(run())


def test_chat_pages_use_playerok_cursors_and_reply_actions(smoke_panel, monkeypatch):
    instance, session = smoke_panel
    buyer = SimpleNamespace(id='buyer', username='alexa')
    chat = SimpleNamespace(id='chat-a', users=[buyer], unread_messages_counter=2, is_texting_allowed=True)
    m = SimpleNamespace(user=buyer, text='Текст <3', file=None, created_at=None)
    account = SimpleNamespace(
        id='seller',
        load_chats=Mock(return_value=SimpleNamespace(chats=[chat], page_info=None)),
        load_chat=Mock(return_value=chat),
        load_messages=Mock(side_effect=[
            SimpleNamespace(messages=[m], page_info=SimpleNamespace(has_next_page=True, end_cursor='old-page')),
            SimpleNamespace(messages=[m], page_info=None),
        ]),
    )
    monkeypatch.setattr(market, '_account', lambda: account)
    press(instance, keys.PduMarketList(section='chats'), keys.PduMarketCard(section='chats', ref='chat-a'),
          keys.PduMarketCard(section='chats', ref='chat-a', page=1))
    account.load_chats.assert_called_once_with(count=8, type=RoomKind.PM, after_cursor=None)
    assert account.load_messages.call_args.kwargs['after_cursor'] == 'old-page'
    assert 'Текст &lt;3' in session.texts[-1]
    assert keys.PduNickMemo(name='alexa', do='send_mess').pack() in session.buttons


def test_sales_filter_opens_card_with_existing_confirmation_actions(smoke_panel, monkeypatch):
    instance, session = smoke_panel
    sale = SimpleNamespace(id='deal-a', direction=DealFlow.OUT, status=DealStage.PAID,
                           has_problem=False, item=SimpleNamespace(name='Key <3', price=20),
                           user=SimpleNamespace(username='buyer'), created_at=None, review=None, chat=None)
    account = SimpleNamespace(id='seller',
                              load_deals=Mock(return_value=SimpleNamespace(deals=[sale], page_info=None)),
                              load_deal=Mock(return_value=sale))
    monkeypatch.setattr(market, '_account', lambda: account)
    press(instance, keys.PduMarketList(section='sales', selected='paid'),
          keys.PduMarketCard(section='sales', ref='deal-a'))
    assert account.load_deals.call_args.kwargs['statuses'] == [DealStage.PAID, DealStage.PENDING]
    assert 'Key &lt;3' in session.texts[-1]
    assert keys.PduDealMemo(de_id='deal-a', do='refund').pack() in session.buttons


def test_reviews_use_rating_filter_and_escape_customer_text(smoke_panel, monkeypatch):
    instance, session = smoke_panel
    entry = SimpleNamespace(creator=None, rating=2, text='<test>')
    account = SimpleNamespace(id='seller', load_reviews=Mock(
        return_value=SimpleNamespace(reviews=[entry], page_info=None)))
    monkeypatch.setattr(market, '_account', lambda: account)
    press(instance, keys.PduMarketList(section='reviews', selected='2'))
    account.load_reviews.assert_called_once_with(rating=2, after_cursor=None)
    assert '&lt;test&gt;' in session.texts[-1]
