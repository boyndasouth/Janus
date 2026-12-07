#!/usr/bin/env bash
# One-time (and idempotent) setup of the Oracle A1 Ubuntu 24.04 VM for Janus.
#   sudo DUCKDNS_DOMAIN=janus-yourname bash /opt/janus/scripts/vm_bootstrap.sh
# Reads the DuckDNS token from stdin (not echoed) the first time and keeps it in
# /root/duckdns.token (mode 600). See docs/DEPLOY.md §2.
set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }
: "${DUCKDNS_DOMAIN:?set DUCKDNS_DOMAIN (the subdomain without .duckdns.org)}"
export DEBIAN_FRONTEND=noninteractive

echo "== OS updates"
apt-get update -q
apt-get -y -q full-upgrade
apt-get -y -q install ca-certificates curl gnupg unattended-upgrades fail2ban \
  iptables-persistent netfilter-persistent
timedatectl set-timezone UTC

echo "== automatic security updates (reboot at 04:00 UTC when needed)"
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'CONF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
CONF
cat > /etc/apt/apt.conf.d/52janus-unattended <<'CONF'
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "04:00";
CONF

echo "== SSH: keys only"
if sshd -T 2>/dev/null | grep -qi '^passwordauthentication yes'; then
  echo "PasswordAuthentication no" > /etc/ssh/sshd_config.d/60-janus.conf
  systemctl reload ssh
fi
sshd -T | grep -i '^passwordauthentication'
systemctl enable --now fail2ban

echo "== firewall: allow 80/443 before OCI's default REJECT"
for port in 80 443; do
  iptables -C INPUT -p tcp -m state --state NEW --dport "$port" -j ACCEPT 2>/dev/null \
    || iptables -I INPUT 5 -p tcp -m state --state NEW --dport "$port" -j ACCEPT
done
iptables -C INPUT -p udp --dport 443 -j ACCEPT 2>/dev/null \
  || iptables -I INPUT 5 -p udp --dport 443 -j ACCEPT
netfilter-persistent save

echo "== Docker Engine + compose plugin (Docker's apt repository)"
if ! command -v docker >/dev/null; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  . /etc/os-release
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] \
https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" > /etc/apt/sources.list.d/docker.list
  apt-get update -q
  apt-get -y -q install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
cat > /etc/docker/daemon.json <<'CONF'
{ "log-driver": "json-file", "log-opts": { "max-size": "10m", "max-file": "3" } }
CONF
systemctl enable docker
systemctl restart docker
usermod -aG docker ubuntu

echo "== 2 GB swap"
if ! swapon --show | grep -q /swapfile; then
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

echo "== DuckDNS IP update every 5 minutes"
if [[ ! -s /root/duckdns.token ]]; then
  read -rsp "DuckDNS token: " token; echo
  umask 077; printf '%s' "$token" > /root/duckdns.token
fi
cat > /usr/local/bin/duckdns-update <<CONF
#!/bin/sh
curl -fsS --max-time 20 "https://www.duckdns.org/update?domains=${DUCKDNS_DOMAIN}&token=\$(cat /root/duckdns.token)&ip=" -o /dev/null
CONF
chmod 700 /usr/local/bin/duckdns-update
echo "*/5 * * * * root /usr/local/bin/duckdns-update" > /etc/cron.d/duckdns
/usr/local/bin/duckdns-update && echo "DuckDNS updated"

echo "== idle-reclaim protection (hourly low-priority CPU burst; docs/DEPLOY.md)"
bash "$(dirname "$0")/vm_install_keepalive.sh"

echo "== done. Log out and back in (docker group), then: cd /opt/janus && bash scripts/deploy.sh"
