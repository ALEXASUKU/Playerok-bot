import asyncio
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock, Mock

from ctrl import cmd
from lib import orders
from pok.transport import MutationOutcomeUnknown
from tests.test_order_pipeline import CHAT_ID, DEAL_ID, SELLER, chat_updated_frame, dispatch, run_feed_frame


def test_restart_or_replay_does_not_consume_another_key(engine):
    for _ in range(2):
        dispatch(engine.engine, run_feed_frame(chat_updated_frame()))
    assert engine.sent.count((CHAT_ID, 'KEY-AAA')) == 1
    assert engine.store.files['auto_deliveries'][0]['goods'] == ['KEY-BBB']


def test_concurrent_claim_is_unique():
    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(lambda _: orders.claim(SELLER, DEAL_ID), range(8))) == 1


def test_payment_must_be_verified(engine):
    engine.account.load_deal.return_value = None
    dispatch(engine.engine, run_feed_frame(chat_updated_frame()))
    assert not engine.sent


def test_empty_bundle_stays_sold(engine):
    rule = engine.store.files['auto_deliveries'][0]
    rule['units'] = 3
    dispatch(engine.engine, run_feed_frame(chat_updated_frame()))
    assert len(rule['goods']) == 2
    thread = engine.deferred[0]
    assert thread.target(thread.args[0], [0]) == 'skip_stock'
    engine.account.patch_deal.assert_not_called()


def test_send_complete_bundle_and_hold_listing(engine):
    engine.store.files['auto_deliveries'][0]['units'] = 2
    dispatch(engine.engine, run_feed_frame(chat_updated_frame()))
    assert (CHAT_ID, 'KEY-AAA\nKEY-BBB') in engine.sent
    assert not engine.store.files['auto_deliveries'][0]['goods']
    thread = engine.deferred[0]
    assert thread.target(thread.args[0], [0]) == 'skip_stock'


def test_uncertain_delivery_keeps_key_off_shelf(engine, monkeypatch, tmp_path):
    monkeypatch.setattr('lib.util.project_root_dir', lambda: str(tmp_path))
    engine.engine._push = Mock(side_effect=MutationOutcomeUnknown('createChatMessage'))
    deal = engine.account.load_deal.return_value
    assert engine.engine._deliver(deal, CHAT_ID) == 'uncertain'
    assert engine.store.files['auto_deliveries'][0]['goods'] == ['KEY-BBB']
    assert DEAL_ID in (tmp_path / 'conf/lost_goods.txt').read_text(encoding='utf-8')


def test_telegram_block_stops_delivery(engine):
    engine.store.files['config'] = {'bot': {'admins': [7]}}
    message = Mock()
    message.text = '/block Buyer'
    message.from_user.id = 7
    message.answer = AsyncMock()
    asyncio.run(cmd.on_cmd_blocklist(message, AsyncMock()))
    dispatch(engine.engine, run_feed_frame(chat_updated_frame()))
    assert not engine.sent
    assert len(engine.store.files['auto_deliveries'][0]['goods']) == 2
