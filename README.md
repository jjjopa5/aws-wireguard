# aws-wireguard

Личная инфраструктура WireGuard в AWS (`us-east-1`, Virginia, аккаунт `347288885877`). Клиенты подключаются по UDP/IPv4.

| Сервер | Endpoint | Сети внутри туннеля | Режимы Mac |
|---|---|---|---|
| **Virginia (основной)** | `23.23.214.1:51820` | `10.9.0.0/24`, `fd00:9::/64` | `split` (`10.9.0.2`, автостарт) и `full` (`10.9.0.4`) |
| **Virginia (резервный)** | `100.25.78.161:51820` | `10.77.0.0/24`, `fd00:77::/64` | `reserve` (`0.0.0.0/0, ::/0`, ручной запуск) |

Исходящий IPv4 идёт через Internet Gateway, IPv6 — через egress-only Internet Gateway.
*(Старый сервер во Франкфурте `eu-central-1` / `63.188.144.22` выведен из эксплуатации и удалён 2026-12-09.)*

## Где что лежит

- `virginia/` — автономный Terraform-стек для `us-east-1` (основной сервер в `ec2.tf`, резервный — в `full.tf`).
  State хранится в S3: `s3://k8s-lab-tfstate-347288885877/wireguard/us-east-1/terraform.tfstate` (шифрование + нативный `use_lockfile`, требует Terraform >= 1.11).
- `vpn-routes-virginia.txt` — список сетей split-туннеля. Для изменения маршрутов добавь или убери `/32` или `/128` в этом файле, запушь в `main` и запусти `sudo wg-vpn sync`. Обновлятор читает [опубликованный список](https://raw.githubusercontent.com/jjjopa5/aws-wireguard/main/vpn-routes-virginia.txt).
- `virginia/macos/` — системные скрипты Mac (`wg-vpn`, `update-routes.py`, LaunchDaemon `.plist`, `newsyslog-wireguard-virginia.conf`, `install.sh`).

Проверка Terraform из корня репозитория:

```bash
~/bin/terraform -chdir=virginia validate
~/bin/terraform -chdir=virginia plan
```

## Управление на Mac

### Автозапуск и горячее обновление маршрутов (DNS-сторож)
- При загрузке LaunchDaemon `com.wireguard.virginia` поднимает `/etc/wireguard/virginia.conf` (split на `23.23.214.1`).
- LaunchDaemon `com.vpn.update-routes-virginia` запускает `/etc/wireguard/update-routes-virginia.py --fast-dns` каждые **10 минут** (`StartInterval = 600`), при загрузке и мгновенно при смене сети/пробуждении (`WatchPaths` на `/var/run/resolv.conf`):
  - Резолвит `A` и `AAAA` (через системный DNS, DHCP `en0` и `1.1.1.1`) для `accounts.google.com`, `oauth2.googleapis.com`, `myaccount.google.com`, `one.google.com`, `antigravity.google`, `cloudcode-pa.googleapis.com`, `daily-cloudcode-pa.googleapis.com`, `generativelanguage.googleapis.com`.
  - Хранит rolling-кэш увиденных `/32` и `/128` с TTL **7 дней** в `/etc/wireguard/virginia-dns-cache.json` (защита от Round-Robin DNS). Если все текущие IP уже покрыты — мгновенно завершается (`exit 0`).
  - Полную синхронизацию базового `vpn-routes-virginia.txt` с GitHub выполняет раз в **4 часа** (кэшируя в `/etc/wireguard/virginia-base-routes.txt`) либо принудительно по `sudo wg-vpn sync`.
  - **Без fail-open окна:** новые `/32` и `/128` докидываются **на горячую** в живой `utun*` (`wg set ... allowed-ips` + `route -n add`) без перезапуска `wg-quick down/up` и без потери пакетов.
- Если активен `full` или `reserve`, обновлятор обновляет `virginia.conf` на диске без вмешательства в активный туннель.
- Лог `/var/log/wireguard-virginia.log` ротируется нативным `newsyslog` (`/etc/newsyslog.d/wireguard-virginia.conf`, 512 KB, 5 bzip2-архивов).

### Переключение профилей (`wg-vpn`)
Единая команда `/usr/local/bin/wg-vpn` работает из `zsh` и `bash`, берёт общий lock `.virginia-routes.lock` и не затрагивает корпоративный OpenVPN (`~/bin/vpn-up|vpn-down`):

```bash
wg-vpn status        # показать активный профиль (с sudo — handshake и endpoint)
sudo wg-vpn split    # основной split на 23.23.214.1 (или sudo wg-vpn down)
sudo wg-vpn full     # full-туннель на том же 23.23.214.1 (k8s-lab не ломается)
sudo wg-vpn reserve  # резервный full-туннель на 100.25.78.161
sudo wg-vpn sync     # принудительно обновить split-маршруты из GitHub
```

При ошибке handshake в `full` или `reserve` скрипт автоматически откатывается назад на `split`.

### Переустановка скриптов и профилей на Mac

```bash
python3 virginia/mac-profile.py --mode split
python3 virginia/mac-profile.py --mode full
sudo install -o root -g wheel -m 755 virginia/macos/wg-vpn /usr/local/bin/wg-vpn
sudo install -o root -g wheel -m 644 virginia/macos/update-routes.py /etc/wireguard/update-routes-virginia.py
sudo install -o root -g wheel -m 644 virginia/macos/newsyslog-wireguard-virginia.conf /etc/newsyslog.d/wireguard-virginia.conf
sudo install -o root -g wheel -m 600 ~/.config/wireguard/virginia/virginia-full.conf /etc/wireguard/virginia-full.conf
```

## Пиры на основном сервере Virginia (`23.23.214.1`)

- `10.9.0.2/32, fd00:9::2/128` — Mac (split-туннель по умолчанию).
- `10.9.0.3/32, fd00:9::3/128` — телефон владельца (full-туннель `0.0.0.0/0, ::/0`, профиль и QR в `~/.config/wireguard/virginia/`).
- `10.9.0.4/32, fd00:9::4/128` — Mac (full-туннель `0.0.0.0/0, ::/0`, `DNS = 1.1.1.1`).

## Пиры на резервном сервере Virginia (`100.25.78.161`)

- `10.77.0.2/32, fd00:77::2/128` — Mac владельца (резервный full, `va-full.conf`).
- `10.77.0.3/32, fd00:77::3/128` — Owner phone 2.
- `10.77.0.4/32, fd00:77::4/128` — Maxim Mac (split, 107 маршрутов без `k8s-lab`, локальная копия в `~/.config/wireguard/virginia-full/maxim/maxim-va-split.conf`).
- `10.77.0.5/32, fd00:77::5/128` — Maxim Mac (full, `0.0.0.0/0, ::/0`, `DNS = 1.1.1.1`, локальная копия в `~/.config/wireguard/virginia-full/maxim/maxim-va-full.conf`).

## Восстановление серверов Virginia

Terraform создаёт EC2 и ставит WireGuard. Для первичной настройки нового сервера используй `virginia/setup-server.sh`:

```bash
client_pub=$(python3 virginia/mac-profile.py --public-key)
ssh -i ~/.ssh/personal ubuntu@23.23.214.1 "sudo bash -s -- '$client_pub' 51820" < virginia/setup-server.sh
```

Для резервного сервера (`100.25.78.161`) передай третьим аргументом `full`.
После восстановления основного сервера также добавь пиры телефона (`10.9.0.3`) и full-профиля Mac (`10.9.0.4`), а при смене EIP обнови allowlist API `k8s-lab`.
