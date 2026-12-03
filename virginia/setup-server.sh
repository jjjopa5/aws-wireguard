#!/usr/bin/env bash
# Run on the target server as root with the client public key, port and profile.
set -euo pipefail
umask 077
peer=${1:?Pass the Mac public key}
port=${2:-51820}
[[ $peer =~ ^[A-Za-z0-9+/]{43}=$ && $port =~ ^[0-9]+$ ]] && ((port >= 1 && port <= 65535)) || exit 2
case ${3:-split} in
    split) v4=10.9.0; v6=fd00:9 ;;
    full)  v4=10.77.0; v6=fd00:77 ;;
    friend-frankfurt) v4=10.78.0; v6=fd00:78 ;;
    *) echo 'Expected split, full or friend-frankfurt' >&2; exit 2 ;;
esac
install -d -m 700 /etc/wireguard
cd /etc/wireguard
if [[ ! -e wg0.conf ]]; then
    outside=$(ip -4 route show default | awk 'NR==1 {print $5}')
    [[ $outside =~ ^[a-zA-Z0-9_.-]+$ ]]
    conf=$(mktemp .wg0.XXXXXXXX)
    trap 'rm -f "$conf"' EXIT
    {
        echo '[Interface]'
        printf 'PrivateKey = '; wg genkey
        echo "Address = ${v4}.1/24, ${v6}::1/64"
        echo "ListenPort = $port"
        for fw in iptables ip6tables; do
            subnet=${v4}.0/24
            [[ $fw == ip6tables ]] && subnet=${v6}::/64
            for action in PostUp PostDown; do
                op=-A
                [[ $action == PostDown ]] && op=-D
                echo "$action = $fw $op FORWARD -i %i -o $outside -j ACCEPT"
                echo "$action = $fw $op FORWARD -i $outside -o %i -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT"
                echo "$action = $fw -t nat $op POSTROUTING -o $outside -s $subnet -j MASQUERADE"
            done
        done
        echo '[Peer]'
        echo "PublicKey = $peer"
        echo "AllowedIPs = ${v4}.2/32, ${v6}::2/128"
    } > "$conf"
    ln "$conf" wg0.conf
fi
systemctl enable --now wg-quick@wg0
wg show wg0 peers | grep -Fxq "$peer" || { echo 'Existing wg0 has a different Mac peer.' >&2; exit 1; }
test "$(wg show wg0 listen-port)" = "$port"
wg show wg0 public-key
