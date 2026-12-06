from .cfg import AppConf
from .util import build_account_conn, token_ok


def replace_session() -> int:
    print('Velqo  /  Подключение магазина\n')
    print('Войдите в свой магазин на playerok.com. На этой вкладке откройте расширение Cookie-Editor.')
    print('Найдите запись token и скопируйте её Value целиком. Ввод виден в этом окне.')
    print('Ссылка на расширение и инструкция — в README, раздел «Где взять токен сессии Playerok».')
    token = input('  Новый токен (Enter — отмена) > ').strip()
    if not token:
        return 0
    if not token_ok(token):
        print('Формат не подходит. Скопируйте значение token целиком.')
        return 1
    account = AppConf.read('config')['account']
    new_auth = dict(token=token, cookies='', ddg5='')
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
    raise SystemExit(replace_session())
