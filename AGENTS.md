# Работа с aws-wireguard

Эти инструкции относятся ко всему репозиторию. Перед работой прочитай AGENTS.md и CLAUDE.md.
При изменении договорённостей, устройства туннеля или отложенных задач обновляй оба файла в одной правке.
Проверка синхронности из корня — `diff -u AGENTS.md CLAUDE.md`.

## Окружение

- Инфраструктура WireGuard находится в AWS-аккаунте `347288885877`, профиль `k8s-lab-admin`,
  регион `us-east-1`, зона `us-east-1a` (каталог `virginia/`).
  Перед операциями с AWS сверь ID через `aws sts get-caller-identity --profile k8s-lab-admin --query Account`.
- Terraform state хранится в S3-бакете `k8s-lab-tfstate-347288885877` (регион `eu-central-1`),
  ключ `wireguard/us-east-1/terraform.tfstate`.
  Нужен Terraform >= 1.11. На Mac проверку проходил `~/bin/terraform` версии 1.15.9.
- Старый стек Франкфурта (`eu-central-1`, `63.188.144.22`) уничтожен 2026-12-09 через `terraform destroy`.
- Terraform управляет AWS-ресурсами, пакетами и форвардингом при создании EC2. Ключи и конфигурация пиров
  находятся в `/etc/wireguard`. Подробности — в README.md. Конфиги с ключами храни вне Git.

## Маршруты и клиенты

- Основной split-профиль Mac — `/etc/wireguard/virginia.conf`, endpoint `23.23.214.1:51820`,
  адреса `10.9.0.2/32` и `fd00:9::2/128`. Автостарт — `com.wireguard.virginia`.
- Full-профиль Mac на **том же** основном сервере Virginia (`23.23.214.1:51820`) —
  `/etc/wireguard/virginia-full.conf`, отдельный пир `10.9.0.4/32` и `fd00:9::4/128` (`DNS = 1.1.1.1`).
  Сохраняет единый исходящий IPv4 `23.23.214.1` (в том числе для allowlist `k8s-lab`).
- Резервный сервер Virginia — `virginia/full.tf` в том же US state, endpoint `100.25.78.161:51820`,
  профиль `/etc/wireguard/va-full.conf`, внутренние сети `10.77.0.0/24` и `fd00:77::/64`.
- Единый переключатель на Mac — `/usr/local/bin/wg-vpn <status|split|full|reserve|down|sync>`
  (исходник `virginia/macos/wg-vpn`, работает из zsh и bash, не затрагивает корпоративный OpenVPN).
  Автостарт принадлежит основному `split`. Лог `/var/log/wireguard-virginia.log` ротируется через
  `/etc/newsyslog.d/wireguard-virginia.conf` (исходник `virginia/macos/newsyslog-wireguard-virginia.conf`).
- Сохраняй `vpn-routes-virginia.txt` в корне ветки `main`. LaunchDaemon `com.vpn.update-routes-virginia`
  запускает `update-routes-virginia.py --fast-dns` каждые 10 минут (`StartInterval = 600`), при старте
  и мгновенно при смене сети/пробуждении (`WatchPaths` на `/var/run/resolv.conf`): резолвит A/AAAA критичных
  доменов Google/Antigravity через системный DNS и `1.1.1.1`, хранит rolling-кэш `/32` и `/128` с TTL 7 дней
  (`/etc/wireguard/virginia-dns-cache.json`), синхронизирует базовый список с GitHub раз в 4 часа (или вручную
  через `sudo wg-vpn sync`) и применяет новые маршруты **на горячую** (`wg set` + `route add/delete` на живом
  `utun*`) без `wg-quick down/up` и fail-open окна. Скрипты и plist — в `virginia/macos/`.
  Генератор `virginia/mac-profile.py` подготавливает клиентские профили (`--mode split|full`).
- Телефон владельца подключается отдельным full-tunnel-пиром Virginia (`23.23.214.1`). Адреса пира —
  `10.9.0.3/32` и `fd00:9::3/128`. Приватный профиль и QR-код хранятся локально вне репозитория.
- Split-туннель обслуживает IPv4 и IPv6. Если сервис использует AAAA, проверь, что нужный IPv6-префикс
  входит в AllowedIPs.
- Список включает адрес API Kubernetes-лабы (`34.158.225.103/32`). При смене endpoint сверь allowlist лабы.
  Общие диапазоны Google (`AS15169`) не добавляем, чтобы YouTube/Drive/Поиск не расходовали лимит 100 ГБ AWS — только точечные `/32` и `/128` (для редких сессий `one.google.com`/OAuth временно включается `sudo wg-vpn full`).
