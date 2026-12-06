import asyncio
from threading import Lock
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from bot.core import MarketBridge
from lib import session, util
from lib.pricing import quoted_price
from main import CXHBot
from pok.defs import UnauthorizedError
from pok.transport import MutationOutcomeUnknown


@pytest.mark.parametrize(('entry', 'result'), [('850', 850), ('-15%', 85), ('−5%', 95), ('99%', 1)])
def test_quote(entry, result):
    assert quoted_price(100, entry) == result


@pytest.mark.parametrize('entry', ['0', '100', '0%', '100%', '-1', '123456789012', '1e3', '2.5%'])
def test_invalid_quote(entry):
    with pytest.raises(ValueError):
        quoted_price(100, entry)


def price_engine(*cards):
    engine = object.__new__(MarketBridge)
    engine._mutation_guard = Lock()
    engine.account = Mock()
    engine.listing_card = Mock(side_effect=[
        SimpleNamespace(price=value, raw_price=value, is_editable=editable) for value, editable in cards
    ])
    return engine


@pytest.mark.parametrize('card', [(210, True), (200, False)])
def test_stale_price_or_disabled_edit(card):
    engine = price_engine(card)
    with pytest.raises(ValueError):
        engine.set_listing_price('lot', 200, 190)
    engine.account.edit_listing.assert_not_called()


@pytest.mark.parametrize('actual', [180, 200])
def test_unknown_result_reads_back_without_repeating(actual):
    engine = price_engine((200, True), (actual, True))
    engine.account.edit_listing.side_effect = MutationOutcomeUnknown('updateItem')
    if actual == 180:
        assert engine.set_listing_price('lot', 200, 180).raw_price == 180
    else:
        with pytest.raises(MutationOutcomeUnknown):
            engine.set_listing_price('lot', 200, 180)
    engine.account.edit_listing.assert_called_once_with('lot', price=180)


def test_failed_session_replacement_preserves_configuration(monkeypatch):
    account = {'token': 'old', 'cookies': 'old'}
    monkeypatch.setattr(session.AppConf, 'read', lambda _: {'account': account.copy()})
    write = Mock()
    monkeypatch.setattr(session.AppConf, 'write', write)
    monkeypatch.setattr('builtins.input', lambda _: 'YQ.Yg.Yw')
    conn = Mock()
    conn.get.side_effect = UnauthorizedError()
    monkeypatch.setattr(session, 'build_account_conn', lambda cfg: conn)
    assert session.replace_session() == 1
    write.assert_not_called()
    conn.close.assert_called_once()


def test_rejected_session_waits_for_change_then_connects(monkeypatch):
    import bot.core as core
    config = {'token': 'old'}
    monkeypatch.setattr(session.AppConf, 'read', lambda _: {'account': config.copy()})
    app = CXHBot()
    async def run():
        app._shutdown_event = asyncio.Event()
        bridge = Mock(start=AsyncMock(side_effect=app._shutdown_event.set))
        make = Mock(side_effect=[UnauthorizedError(), bridge])
        monkeypatch.setattr(core, 'make_bridge', make)
        async def change(_):
            config['token'] = 'updated'
            return False
        monkeypatch.setattr(app, '_wait_for_stop', change)
        await asyncio.wait_for(app._launch_market_engine(), 2)
        assert make.call_count == 2
        bridge.start.assert_awaited_once()
    asyncio.run(run())


def test_visible_input_is_read_without_logging_answer(monkeypatch, caplog):
    monkeypatch.setattr('builtins.input', lambda _: '  test-only-secret  ')
    assert util.setup_prompt(1, 5, 'Токен бота Telegram', []) == 'test-only-secret'
    assert 'test-only-secret' not in caplog.text
