#!/usr/bin/env bash
# Shows a finished task board on http://localhost:5080, on a Mac with the virtual machine of tools/setup_vm.sh.
# The application runs in the virtual machine, so nothing has to be installed on the Mac.
#
#   show_app.sh <folder with the code, or submission.tar.gz>      Ctrl+C stops it and removes its database
set -euo pipefail
PROFILE=skill-bench PORT=5080

[ $# = 1 ] && [ -e "$1" ] || { echo "Usage: $0 <folder with the code, or submission.tar.gz>"; exit 1; }
if nc -z localhost $PORT 2>/dev/null; then echo "Port $PORT is in use. Stop the other application first."; exit 1; fi

config=$(mktemp)
colima ssh-config -p $PROFILE > "$config" 2>/dev/null || { echo "Start the virtual machine first: colima start $PROFILE --activate=false"; exit 1; }
vm() { ssh -F "$config" -o ControlPath=none -o ControlMaster=no "$@"; }
HOST=colima-$PROFILE
if vm $HOST "pgrep -f '[b]ench (run|evaluate)' >/dev/null"; then echo "A benchmark is running there. Wait until it is done."; exit 1; fi

stop() {
  trap - EXIT INT TERM
  echo; echo "Stopping"
  vm $HOST 'sudo bash -s' <<'S' || true
pkill -f "^dotnet run --project src/TaskBoard.AppHost" || true
sleep 4
pkill -f /root/show/app || true
docker ps -aq | grep -vxFf /root/show/containers | xargs -r docker rm -f >/dev/null
docker volume ls -q | grep -vxFf /root/show/volumes | xargs -r docker volume rm >/dev/null
rm -rf /root/show
S
  rm -f "$config"
}

echo "Copying the code"
vm $HOST 'sudo bash -c "rm -rf /root/show; mkdir -p /root/show/app; echo - > /root/show/containers; echo - > /root/show/volumes; docker ps -aq >> /root/show/containers; docker volume ls -q >> /root/show/volumes"'
trap stop EXIT
trap 'exit 0' INT TERM
if [ -d "$1" ]; then
  COPYFILE_DISABLE=1 tar cz --exclude bin --exclude obj --exclude node_modules --exclude .DS_Store -C "$1" . | vm $HOST 'sudo tar xz -C /root/show/app'
else
  vm $HOST 'sudo tar xz -C /root/show/app --strip-components=1' < "$1"
fi

echo "Building and starting. This takes about a minute."
vm -L "$PORT:localhost:$PORT" $HOST 'sudo -i bash -c "cd /root/show/app && export ASPNETCORE_ENVIRONMENT=Development DOTNET_ENVIRONMENT=Development ASPIRE_ALLOW_UNSECURED_TRANSPORT=true ASPNETCORE_URLS=http://localhost:18888 ASPIRE_DASHBOARD_OTLP_ENDPOINT_URL=http://localhost:18889 && dotnet run --project src/TaskBoard.AppHost"' > "${config}.log" 2>&1 &
app=$!
until curl -fs -o /dev/null -m 3 "http://localhost:$PORT"; do
  kill -0 $app 2>/dev/null || { echo "It stopped by itself:"; tail -20 "${config}.log"; exit 1; }
  sleep 2
done
echo
echo "Open http://localhost:$PORT and sign in with a user from TASK.md, section \"Seed data\"."
echo "Ctrl+C stops it."
wait $app
