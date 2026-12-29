#!/usr/bin/env bash
# Turns an empty Ubuntu 24.04 virtual machine with Docker into a machine for the benchmarks. Run it as root.
# It can run again at any time. Create the machine with Colima like this, so that it cannot see the files of the computer:
#
#   colima start skill-bench --cpus 4 --memory 16 --disk 30 --root-disk 30 --mount none \
#     --activate=false --ssh-config=false --port-forwarder none --template=false --dns 1.1.1.1 --dns 8.8.8.8
#
# It needs public name servers, because the script closes the way to the one of the local network.
set -euo pipefail

NODE=22.24.0 DOTNET=10.0.116 UV=0.11.32 PYTHON=3.13 CLAUDE=2.1.358 PLAYWRIGHT=1.63.0 SEMGREP=1.190.0 LIZARD=1.26.2
export DEBIAN_FRONTEND=noninteractive

say() { echo "== $*"; }
[ "$(id -u)" = 0 ] || { echo "Run this as root"; exit 1; }
case "$(uname -m)" in aarch64) arch=arm64 ;; x86_64) arch=x64 ;; *) echo "Unknown processor"; exit 1 ;; esac

# The tested agents work without supervision. They need the internet, but nothing on this computer or its network.
say "Close the way to the local network"
cat > /usr/local/sbin/bench-firewall <<'F'
#!/usr/bin/env bash
set -e
iptables -S BENCH-LAN >/dev/null 2>&1 && exit  # closed already
out=$(ip route show default | awk '{print $5; exit}')
iptables -N BENCH-LAN
iptables -A BENCH-LAN -m conntrack --ctstate RELATED,ESTABLISHED -j RETURN
iptables -A BENCH-LAN -p udp --dport 67 -j RETURN
for net in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16; do iptables -A BENCH-LAN -d "$net" -j REJECT; done
for chain in OUTPUT DOCKER-USER; do iptables -I "$chain" 1 -o "$out" -j BENCH-LAN; done
F
chmod +x /usr/local/sbin/bench-firewall
cat > /etc/systemd/system/bench-firewall.service <<'F'
[Unit]
Description=Keep the benchmarks away from the local network
After=docker.service network-online.target
Wants=network-online.target
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/bench-firewall
[Install]
WantedBy=multi-user.target
F
systemctl daemon-reload
systemctl enable -q bench-firewall
systemctl restart bench-firewall

say "System packages"
apt-get update -qq
apt-get install -y -qq git curl ca-certificates jq ripgrep unzip xz-utils build-essential libicu74 python3-venv postgresql-client file procps >/dev/null

if [ "$(node --version 2>/dev/null)" != "v$NODE" ]; then
  say "Node.js $NODE"
  curl -fsSL "https://nodejs.org/dist/v$NODE/node-v$NODE-linux-$arch.tar.xz" | tar xJ -C /usr/local --strip-components=1 --exclude='*.md' --exclude=LICENSE
fi

if ! dotnet --list-sdks 2>/dev/null | grep -q "^$DOTNET "; then
  say ".NET SDK $DOTNET"
  curl -fsSL https://dot.net/v1/dotnet-install.sh -o /tmp/dotnet-install.sh
  bash /tmp/dotnet-install.sh --version "$DOTNET" --install-dir /usr/lib/dotnet >/dev/null
  ln -sf /usr/lib/dotnet/dotnet /usr/local/bin/dotnet
  ln -sf /usr/lib/dotnet/dnx /usr/local/bin/dnx  # Aspire gets its own tools with it
fi

say "Claude Code $CLAUDE, Playwright $PLAYWRIGHT and package managers"
npm install -g --silent --no-fund --no-audit "@anthropic-ai/claude-code@$CLAUDE" "playwright@$PLAYWRIGHT" typescript pnpm yarn
cat > /etc/profile.d/bench.sh <<'F'
export NODE_PATH=/usr/local/lib/node_modules
export DOTNET_ROOT=/usr/lib/dotnet
export DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1
export DISABLE_AUTOUPDATER=1
export PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers
export PATH="$HOME/.local/bin:$PATH"
F
. /etc/profile.d/bench.sh
playwright install --with-deps chromium >/dev/null
ln -sfn "$(find /opt/pw-browsers -type f -name chrome | head -1)" /opt/pw-browsers/chromium

say "uv $UV, Semgrep $SEMGREP and Lizard $LIZARD"
if [ "$(uv --version 2>/dev/null | cut -d' ' -f2)" != "$UV" ]; then
  curl -fsSL "https://astral.sh/uv/$UV/install.sh" | env UV_INSTALL_DIR=/usr/local/bin INSTALLER_NO_MODIFY_PATH=1 sh >/dev/null 2>&1
fi
uv python install -q "$PYTHON"
uv tool install -q "semgrep==$SEMGREP"
uv tool install -q "lizard==$LIZARD"

say "Versions"
node --version; dotnet --version; claude --version; playwright --version; uv --version; semgrep --version; lizard --version; docker version --format 'Docker {{.Server.Version}}'
