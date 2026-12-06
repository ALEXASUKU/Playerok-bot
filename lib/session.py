import argparse
from pathlib import Path

from .cfg import AppConf
from .util import build_account_conn, cookie_header_from_jar, token_ok
from pok.cookies import load_cookie_file, parse_cookies


def session_fields(jar: dict[str, str]) -> dict[str, str]:
    token = jar.get('token') or ''
    if not token_ok(token):
        raise ValueError('Cookie не содержат действительного token')
    return dict(token=token, cookies=cookie_header_from_jar(jar), ddg5=jar.get('__ddg5_', ''))


def parse_session(raw: str) -> dict[str, str]:
    return session_fields({'token': raw} if token_ok(raw) else parse_cookies(raw))


def replace_session(export_path: Path | None = None) -> int:
    print('Velqo  /  Подключение магазина\n')
    print('Войдите в свой магазин на playerok.com. На этой вкладке откройте расширение Cookie-Editor.')
    print('Используйте Export → Header String или передайте файл JSON из Cookie-Editor.')
    print('Можно также вставить Value записи token. Введённые символы видны в терминале.')
    try:
        if export_path is not None:
            new_auth = session_fields(load_cookie_file(export_path))
        else:
            raw = input('  Cookie Playerok (Enter — отмена) > ').strip()
            if not raw:
                return 0
            new_auth = parse_session(raw)
    except (OSError, ValueError, TypeError):
        print('Не удалось прочитать Cookie. Скопируйте Header String или сохраните экспорт JSON.')
        return 1
    account = AppConf.read('config')['account']
    conn = None
    try:
        conn = build_account_conn({**account, **new_auth})
        conn.get()
        if conn.is_blocked:
            print('Доступ магазина к Playerok ограничен. Проверьте аккаунт на сайте.')
            return 1
        if not conn.token:
            print('Playerok завершил сессию во время проверки. Войдите в магазин заново.')
            return 1
        new_auth.update(token=conn.token, cookies=conn._cookie_header(), ddg5=conn.cookies.get('__ddg5_', ''))
    except Exception as exc:
        print(f'Проверка не прошла ({type(exc).__name__}). Проверьте вход на сайт и сеть.')
        return 1
    finally:
        if conn is not None:
            conn.close()
    config = AppConf.read('config')
    if config['account'] != account:
        print('Настройки подключения изменились во время проверки. Запустите команду ещё раз.')
        return 1
    config['account'].update(new_auth)
    AppConf.write('config', config)
    print('Сессия проверена и сохранена. Проверьте подключение командой /status в Telegram.')
    return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Проверка и сохранение сессии Playerok')
    parser.add_argument('export', nargs='?', type=Path, help='Путь к файлу экспорта Cookie-Editor')
    raise SystemExit(replace_session(parser.parse_args().export))
