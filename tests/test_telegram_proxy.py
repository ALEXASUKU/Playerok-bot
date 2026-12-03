import pytest
from lib import telegram


@pytest.mark.parametrize('configured, system, expected', [
    ('', {}, None),
    (None, {'https': 'http://127.0.0.1:8080'}, 'http://127.0.0.1:8080'),
    ('http://local:8000', {'https': 'http://system:9000'}, 'http://local:8000'),
    ('https://gateway:443', {}, 'https://gateway:443'),
    ('socks5h://127.0.0.1:1080', {}, 'socks5://127.0.0.1:1080'),
])
def test_telegram_session_route(monkeypatch, configured, system, expected):
    monkeypatch.setattr(telegram, 'get_environ_proxies', lambda target: system)
    bot = telegram.create_telegram_bot('123456:test', configured)
    assert getattr(bot.session, 'proxy_url', bot.session.proxy) == expected
