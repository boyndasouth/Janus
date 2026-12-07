#!/usr/bin/env bash
# Install (or remove) the hourly idle-reclaim keepalive timer on the VM. Idempotent.
#   sudo bash scripts/vm_install_keepalive.sh            # install or update
#   sudo bash scripts/vm_install_keepalive.sh --remove   # undo everything it installed
# See docs/DEPLOY.md, "Idle reclaim protection".
set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }
here="$(cd "$(dirname "$0")" && pwd)"
bin=/usr/local/bin/janus-keepalive-load
unit=janus-keepalive-load
etc=/etc/systemd/system

if [[ "${1:-}" == "--remove" ]]; then
  systemctl disable --now "$unit.timer" 2>/dev/null || true
  systemctl stop "$unit.service" 2>/dev/null || true
  rm -f "$etc/$unit.timer" "$etc/$unit.service" "$bin"
  systemctl daemon-reload
  echo "removed $unit (timer, service and $bin)"
  exit 0
fi
[[ $# -eq 0 ]] || { echo "usage: $0 [--remove]" >&2; exit 2; }

install -m 0755 "$here/vm_keepalive_load.sh" "$bin"

cat > "$etc/$unit.service" <<'CONF'
[Unit]
Description=Janus keepalive CPU burst (idle-reclaim protection)

[Service]
Type=oneshot
ExecStart=/usr/local/bin/janus-keepalive-load
Nice=19
CPUSchedulingPolicy=idle
IOSchedulingClass=idle
CPUWeight=1
TimeoutStartSec=1000
MemoryMax=64M
TasksMax=16
DynamicUser=yes
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateNetwork=yes
CONF

cat > "$etc/$unit.timer" <<'CONF'
[Unit]
Description=Run the Janus keepalive CPU burst every hour

[Timer]
OnCalendar=hourly
AccuracySec=1min
Persistent=false

[Install]
WantedBy=timers.target
CONF

systemd-analyze verify "$etc/$unit.service" "$etc/$unit.timer"
systemctl daemon-reload
systemctl enable --now "$unit.timer"
echo "installed $unit; next runs:"
systemctl list-timers "$unit.timer" --no-pager
