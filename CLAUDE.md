# Работа с aws-wireguard

Эти инструкции относятся ко всему репозиторию. Перед работой прочитай AGENTS.md и CLAUDE.md.
При изменении договорённостей, устройства туннеля или отложенных задач обновляй оба файла в одной правке.
Проверка синхронности из корня — `diff -u AGENTS.md CLAUDE.md`.

## Окружение

- Рабочий EU-туннель находится в аккаунте `347288885877`, профиль `k8s-lab-admin`, регион `eu-central-1`.
  Перед операциями с AWS сверь ID через `aws sts get-caller-identity --profile k8s-lab-admin --query Account`.
- Франкфурт обслуживается из `infra/` с ключом S3 state `wireguard/terraform.tfstate`.
  Virginia — из `virginia/`, регион `us-east-1`, зона `us-east-1a`, ключ `wireguard/us-east-1/terraform.tfstate`.
  Оба backend находятся в S3 во Франкфурте. Общие ресурсные файлы подключены ссылками.
  Изменения в них проверяй отдельным планом для каждого региона.
  Нужен Terraform >= 1.11. На Mac проверку проходил `~/bin/terraform` версии 1.15.9.
- Terraform управляет AWS-ресурсами, пакетами и форвардингом при создании EC2. Ключи и конфигурация пиров
  находятся в `/etc/wireguard`. При замене машины восстанови каталог и проверь второй SSH-ключ,
  добавленный вручную в `authorized_keys`. Подробности — в README.md. Конфиги с ключами храни вне Git.

## Маршруты и клиенты

- Основной split-профиль Mac — `/etc/wireguard/virginia.conf`, endpoint `23.23.214.1:51820`,
  адреса `10.9.0.2/32` и `fd00:9::2/128`. Автостарт — `com.wireguard.virginia`.
- Full-профиль Mac на **том же** основном сервере Virginia (`23.23.214.1:51820`) —
  `/etc/wireguard/virginia-full.conf`, отдельный пир `10.9.0.4/32` и `fd00:9::4/128` (`DNS = 1.1.1.1`).
  Сохраняет единый исходящий IPv4 `23.23.214.1` (в том числе для allowlist `k8s-lab`).
- Резервный сервер Virginia — `virginia/full.tf` в том же US state, endpoint `100.25.78.161:51820`,
  профиль `/etc/wireguard/va-full.conf`, внутренние сети `10.77.0.0/24` и `fd00:77::/64`.
- Единый переключатель на Mac — `/usr/local/bin/wg-vpn <status|split|full|reserve|eu|down|sync>`
  (исходник `virginia/macos/wg-vpn`, работает из zsh и bash, не затрагивает корпоративный OpenVPN).
  Автостарт принадлежит основному `split`. Лог `/var/log/wireguard-virginia.log` ротируется через
  `/etc/newsyslog.d/wireguard-virginia.conf` (исходник `virginia/macos/newsyslog-wireguard-virginia.conf`).
- Сохраняй `vpn-routes-virginia.txt` в корне ветки `main`. В 12:00 и 23:00 LaunchDaemon
  `com.vpn.update-routes-virginia` читает raw-файл и обновляет системный AllowedIPs.
  До публикации списка применяется установленная копия. Скрипты и plist — в `virginia/macos/`.
  Генератор `virginia/mac-profile.py` подготавливает клиентские профили (`--mode split|full`).
- Франкфурт (`63.188.144.22`) остаётся запасным и обслуживает активных друзей; на Mac сохранён
  только `/etc/wireguard/wg0.conf` для быстрого переключения через `sudo wg-vpn eu`.
  Старые автозапуски Франкфурта (`com.wireguard.wg0`, `com.vpn.update-routes`, `~/update-vpn-routes.sh`)
  и профиль PayPal удалены. `vpn-routes.txt` в корне `main` сохранён для совместимости.
- Телефон владельца подключается отдельным full-tunnel-пиром Virginia. Адреса пира —
  `10.9.0.3/32` и `fd00:9::3/128`. Приватный профиль и QR-код хранятся локально вне репозитория.
- Split-туннель обслуживает IPv4 и IPv6. Если сервис использует AAAA, проверь, что нужный IPv6-префикс
  входит в AllowedIPs. Для выхода из `fd00:8::/64` в заметке Claude описан MASQUERADE на `ens5`
  в PostUp/PostDown. При восстановлении сверь внешний интерфейс с таблицей маршрутизации сервера.
- Список включает адрес API Kubernetes-лабы. По заметке от 02.11.2026 её firewall разрешал
  вход с публичного IPv4 VPN. При смене endpoint сверь allowlist лабы. Общие диапазоны Google
  договорились не добавлять.

## На будущее

- Ориентир — конец января 2027: вернуться к переносу европейского туннеля в другой AWS-аккаунт.
  Цель — сохранить настройки клиентов. Тогда проверить передачу Elastic IP в том же регионе,
  восстановление WireGuard и порядок отката. Подготовка и запуск миграции отложены.
