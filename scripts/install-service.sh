#!/usr/bin/env bash
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")/.."
if [[ "$EUID" == 0 || "$(pwd -P)" != "$(realpath -m "$HOME/velqo")" ]]; then
    echo 'Запустите установщик обычным пользователем из его папки ~/velqo.' >&2
    exit 1
fi
if systemctl --user is-active --quiet velqo.service; then
    echo 'Velqo уже работает. Для обновления см. docs/hosting.md.'
    exit 0
fi
python3.12 -m venv .venv
.venv/bin/python -m pip install --disable-pip-version-check -r requirements.lock
.venv/bin/python -m pip check
.venv/bin/python main.py --setup
if [[ "$(loginctl show-user "$USER" -p Linger --value)" != yes ]]; then
    sudo loginctl enable-linger "$USER"
fi
unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
install -Dm644 deploy/velqo.service "$unit_dir/velqo.service"
systemctl --user daemon-reload
systemctl --user enable --now velqo.service
echo 'Проверьте /status в Telegram. Журнал: journalctl --user -u velqo -f'
