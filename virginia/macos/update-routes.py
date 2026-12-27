#!/usr/bin/python3 -I
"""Update Virginia split AllowedIPs from GitHub + rolling DNS watchdog with zero-downtime hot-reload."""
import argparse
import concurrent.futures
import configparser
from datetime import datetime
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import time

CONFIG = Path("/etc/wireguard/virginia.conf")
BASE_CACHE = Path("/etc/wireguard/virginia-base-routes.txt")
DNS_CACHE = Path("/etc/wireguard/virginia-dns-cache.json")
RUN_NAME = Path("/var/run/wireguard/virginia.name")
RESOLV_CONF = Path("/var/run/resolv.conf")

URL = "https://raw.githubusercontent.com/jjjopa5/aws-wireguard/main/vpn-routes-virginia.txt"
WG = "/opt/homebrew/bin/wg"
ROUTE = "/sbin/route"
DIG = "/usr/bin/dig"
CURL = "/usr/bin/curl"

DNS_TTL_SECONDS = 7 * 86400          # Keep observed Round-Robin /32 & /128 for 7 days
GITHUB_SYNC_INTERVAL = 4 * 3600      # Periodic GitHub base sync every 4 hours
CACHE_TOUCH_INTERVAL = 3600          # Refresh timestamps on disk at most hourly when unchanged

WATCH_DOMAINS = (
    "accounts.google.com",
    "oauth2.googleapis.com",
    "myaccount.google.com",
    "one.google.com",
    "antigravity.google",
    "cloudcode-pa.googleapis.com",
    "daily-cloudcode-pa.googleapis.com",
    "generativelanguage.googleapis.com",
)

PROTECTED_ENDPOINTS = {"23.23.214.1", "100.25.78.161"}


def log(msg):
    print(f"[{datetime.now().isoformat(timespec='seconds')}] {msg}", flush=True)


def parse_network_list(text):
    networks = []
    seen = set()
    for line in text.splitlines():
        cidr = line.partition("#")[0].strip()
        if not cidr:
            continue
        net = ipaddress.ip_network(cidr, strict=False)
        if not net.prefixlen:
            raise ValueError("default route in split list")
        if net not in seen:
            seen.add(net)
            networks.append(net)
    if not networks:
        raise ValueError("empty route list")
    return networks


def parse_routes(text):
    networks = parse_network_list(text)
    return ", ".join(map(str, networks)), len(networks)


def atomic_write(path, content, mode=0o600):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        tmp.write(content)
        tmp_path = Path(tmp.name)
    os.chmod(tmp_path, mode)
    os.replace(tmp_path, path)


def active_interface():
    if not RUN_NAME.exists():
        return None
    iface = RUN_NAME.read_text().strip()
    if not iface:
        return None
    interfaces = subprocess.check_output([WG, "show", "interfaces"], text=True).split()
    return iface if iface in interfaces else None


def read_config_info(text):
    cfg = configparser.ConfigParser(interpolation=None, strict=True)
    cfg.read_string(text)
    if "Peer" not in cfg:
        raise ValueError("missing [Peer] section in virginia.conf")
    pubkey = cfg["Peer"]["PublicKey"].strip()
    endpoint = cfg["Peer"].get("Endpoint", "").strip()
    ep_host = endpoint.rpartition(":")[0].strip("[]")
    allowed_raw = cfg["Peer"].get("AllowedIPs", "")
    nets = []
    for item in allowed_raw.split(","):
        item = item.strip()
        if item:
            nets.append(ipaddress.ip_network(item, strict=False))
    return pubkey, ep_host, nets


def system_nameservers():
    servers = []
    if RESOLV_CONF.exists():
        for line in RESOLV_CONF.read_text(errors="ignore").splitlines():
            m = re.match(r"^\s*nameserver\s+(\S+)", line)
            if m:
                servers.append(m.group(1))
    # Also include physical Wi-Fi DHCP DNS (even if full-tunnel temporarily overrode resolv.conf).
    pkt = subprocess.run(["/usr/sbin/ipconfig", "getpacket", "en0"], capture_output=True, text=True)
    if pkt.returncode == 0:
        m = re.search(r"domain_name_server\s*\([^)]*\):\s*\{([^}]*)\}", pkt.stdout)
        if m:
            for item in m.group(1).split(","):
                item = item.strip()
                if item:
                    servers.append(item)
    return servers


def dig_query(domain, rtype, server):
    p = subprocess.run(
        [DIG, f"@{server}", "+time=3", "+tries=1", "+short", rtype, domain],
        capture_output=True, text=True,
    )
    ips = []
    for line in p.stdout.splitlines():
        val = line.strip()
        try:
            ips.append(ipaddress.ip_address(val))
        except ValueError:
            pass
    return domain, ips


def sys_getaddrinfo(domain):
    ips = []
    try:
        for res in socket.getaddrinfo(domain, 443, type=socket.SOCK_STREAM):
            addr = res[4][0].split("%", 1)[0]
            try:
                ips.append(ipaddress.ip_address(addr))
            except ValueError:
                pass
    except OSError:
        pass
    return domain, ips


def resolve_watch_domains(protected_ips):
    """Resolve A + AAAA for WATCH_DOMAINS via system resolver, resolv.conf nameservers, and 1.1.1.1."""
    for attempt in range(2):
        dns_servers = list(dict.fromkeys(system_nameservers() + ["1.1.1.1"]))
        discovered = {}
        futures = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
            for dom in WATCH_DOMAINS:
                futures.append(pool.submit(sys_getaddrinfo, dom))
                for srv in dns_servers:
                    futures.append(pool.submit(dig_query, dom, "A", srv))
                    futures.append(pool.submit(dig_query, dom, "AAAA", srv))
            for fut in concurrent.futures.as_completed(futures):
                dom, ips = fut.result()
                for ip in ips:
                    # Reject captive-portal private/link-local/loopback IPs and VPN server endpoints.
                    if not ip.is_global or str(ip) in protected_ips:
                        continue
                    prefix = 32 if ip.version == 4 else 128
                    cidr = f"{ip}/{prefix}"
                    discovered[cidr] = dom
        if discovered or attempt == 1:
            return discovered
        time.sleep(1.5)
    return {}


def fetch_github_routes():
    fetched = subprocess.check_output([
        CURL, "--proto", "=https", "--fail", "--silent", "--show-error",
        "--retry", "2", "--retry-delay", "2",
        "--max-time", "25", "--max-filesize", "262144", URL,
    ], text=True)
    nets = parse_network_list(fetched)
    atomic_write(BASE_CACHE, fetched, mode=0o600)
    return nets


def load_base_networks(fast_dns, fallback_nets):
    need_github = not fast_dns
    if fast_dns:
        if not BASE_CACHE.exists():
            need_github = True
        else:
            age = time.time() - BASE_CACHE.stat().st_mtime
            if age >= GITHUB_SYNC_INTERVAL:
                need_github = True

    if need_github:
        try:
            return fetch_github_routes(), True
        except Exception as exc:
            if not fast_dns:
                raise
            # In --fast-dns (e.g. wake from sleep before WAN settles), fall back to local base cache.
            if BASE_CACHE.exists():
                return parse_network_list(BASE_CACHE.read_text()), False
            log(f"GitHub sync skipped during fast-dns ({exc}); using current config baseline")
            return list(fallback_nets), False

    return parse_network_list(BASE_CACHE.read_text()), False


def load_dns_cache(now, protected_ips):
    if not DNS_CACHE.exists():
        return 0, {}, False
    try:
        raw = json.loads(DNS_CACHE.read_text())
        updated_at = float(raw.get("updated_at", 0))
        entries = raw.get("entries", {})
    except Exception:
        return 0, {}, True

    cleaned = {}
    pruned = False
    for cidr, meta in entries.items():
        try:
            net = ipaddress.ip_network(cidr, strict=False)
            last_seen = float(meta.get("last_seen", 0))
        except Exception:
            pruned = True
            continue
        if net.prefixlen not in (32, 128) or not net.network_address.is_global:
            pruned = True
            continue
        if str(net.network_address) in protected_ips or (now - last_seen) > DNS_TTL_SECONDS:
            pruned = True
            continue
        cleaned[str(net)] = {"last_seen": last_seen, "domain": str(meta.get("domain", ""))}
    return updated_at, cleaned, pruned


def save_dns_cache(now, entries):
    payload = json.dumps({"updated_at": now, "entries": dict(sorted(entries.items()))}, indent=2) + "\n"
    atomic_write(DNS_CACHE, payload, mode=0o600)


def merge_networks(base_networks, cache_entries):
    desired = list(base_networks)
    seen = set(desired)
    base_v4 = [n for n in base_networks if n.version == 4]
    base_v6 = [n for n in base_networks if n.version == 6]

    for cidr in sorted(cache_entries):
        net = ipaddress.ip_network(cidr, strict=False)
        if net in seen:
            continue
        pool = base_v4 if net.version == 4 else base_v6
        if any(net.subnet_of(b) for b in pool):
            continue
        seen.add(net)
        desired.append(net)
    return desired


def read_live_peer_networks(iface, peer_pubkey):
    out = subprocess.check_output([WG, "show", iface, "allowed-ips"], text=True)
    nets = []
    for line in out.splitlines():
        parts = line.split()
        if not parts or parts[0] != peer_pubkey:
            continue
        for token in parts[1:]:
            if token == "(none)":
                continue
            nets.append(ipaddress.ip_network(token, strict=False))
    return nets


def hot_apply_routes(iface, peer_pubkey, live_networks, desired_networks):
    """Apply AllowedIPs and kernel routes in-place with zero tunnel restart and zero fail-open window."""
    live_set = set(live_networks)
    desired_set = set(desired_networks)
    to_add = [n for n in desired_networks if n not in live_set]
    to_remove = [n for n in live_networks if n not in desired_set]

    # 1. Update WireGuard peer cryptokey routing atomically first (no packet drop, handshake preserved).
    wg_arg = ",".join(map(str, desired_networks))
    subprocess.run([WG, "set", iface, "peer", peer_pubkey, "allowed-ips", wg_arg], check=True)

    # 2. Add new kernel routes to utun interface immediately.
    for net in to_add:
        fam = "-inet6" if net.version == 6 else "-inet"
        res = subprocess.run([ROUTE, "-q", "-n", "add", fam, str(net), "-interface", iface],
                             capture_output=True)
        if res.returncode != 0:
            subprocess.run([ROUTE, "-q", "-n", "change", fam, str(net), "-interface", iface],
                           check=False, capture_output=True)

    # 3. Remove expired/deleted routes afterwards.
    desired_v4 = [n for n in desired_networks if n.version == 4]
    desired_v6 = [n for n in desired_networks if n.version == 6]
    for net in to_remove:
        pool = desired_v4 if net.version == 4 else desired_v6
        if any(net.subnet_of(b) for b in pool):
            continue
        fam = "-inet6" if net.version == 6 else "-inet"
        subprocess.run([ROUTE, "-q", "-n", "delete", fam, str(net)],
                       check=False, capture_output=True)

    return to_add, to_remove


def update(fast_dns=False):
    now = time.time()
    old_text = CONFIG.read_text()
    peer_pubkey, ep_host, config_networks = read_config_info(old_text)
    protected_ips = set(PROTECTED_ENDPOINTS)
    if ep_host:
        protected_ips.add(ep_host)

    base_networks, synced_github = load_base_networks(fast_dns, config_networks)
    cache_updated_at, cache_entries, cache_dirty = load_dns_cache(now, protected_ips)

    fresh_dns = resolve_watch_domains(protected_ips)
    for cidr, dom in fresh_dns.items():
        if cidr not in cache_entries:
            cache_dirty = True
        cache_entries[cidr] = {"last_seen": now, "domain": dom}

    desired_networks = merge_networks(base_networks, cache_entries)
    iface = active_interface()
    live_networks = read_live_peer_networks(iface, peer_pubkey) if iface else []

    config_same = (set(desired_networks) == set(config_networks))
    live_same = (not iface) or (set(desired_networks) == set(live_networks))

    if config_same and live_same:
        if cache_dirty or (now - cache_updated_at) >= CACHE_TOUCH_INTERVAL:
            save_dns_cache(now, cache_entries)
        return

    routes_line = ", ".join(map(str, desired_networks))
    new_text, count = re.subn(r"(?m)^AllowedIPs[ \t]*=[^\n]*$", "AllowedIPs = " + routes_line, old_text)
    if count != 1:
        raise ValueError("expected exactly one AllowedIPs line in virginia.conf")

    to_add, to_remove = [], []
    if iface and not live_same:
        to_add, to_remove = hot_apply_routes(iface, peer_pubkey, live_networks, desired_networks)

    if new_text != old_text:
        atomic_write(CONFIG, new_text, mode=0o600)
    save_dns_cache(now, cache_entries)

    mode_tag = "github+dns" if synced_github else "fast-dns"
    if iface:
        sample = ", ".join(map(str, to_add[:6]))
        extra = f" [{sample}{'...' if len(to_add) > 6 else ''}]" if to_add else ""
        log(f"Hot-updated Virginia ({mode_tag}, iface={iface}): +{len(to_add)}/-{len(to_remove)}, total={len(desired_networks)}{extra}")
    else:
        log(f"Updated Virginia config on disk ({mode_tag}, inactive): total={len(desired_networks)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fast-dns", action="store_true",
                        help="fast DNS watchdog mode (periodic GitHub sync every 4h, hot-add new DNS IPs)")
    args = parser.parse_args()

    os.umask(0o077)
    os.environ["PATH"] = "/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    with (CONFIG.parent / ".virginia-routes.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        update(fast_dns=args.fast_dns)
