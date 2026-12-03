from urllib.parse import urlsplit

from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiohttp import ClientSession
from requests.utils import get_environ_proxies, select_proxy

from lib.util import proxy_url_for_aiogram


class HttpProxySession(AiohttpSession):
    """Use aiohttp's HTTP CONNECT transport for HTTP and HTTPS proxies."""

    def __init__(self, proxy_url: str):
        super().__init__()
        self.proxy_url = proxy_url

    async def create_session(self) -> ClientSession:
        if self._session is None or self._session.closed:
            self._session = ClientSession(proxy=self.proxy_url)
        return self._session


def create_telegram_bot(token: str, configured_proxy: str | None) -> Bot:
    target = 'https://api.telegram.org'
    proxy = configured_proxy or select_proxy(target, get_environ_proxies(target))
    proxy_url = proxy_url_for_aiogram(proxy) if proxy else None
    if proxy and not proxy_url:
        raise ValueError('Некорректный адрес прокси Telegram')
    if proxy_url and urlsplit(proxy_url).scheme in ('http', 'https'):
        session = HttpProxySession(proxy_url)
    else:
        session = AiohttpSession(proxy=proxy_url)
    return Bot(token=token, session=session)
