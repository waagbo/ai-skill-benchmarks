#!/usr/bin/env bash
# Starts a finished task board and opens it in the browser. Needs the .NET 10 SDK and Docker.
#
#   show_app.sh <folder with the code>      Ctrl+C stops it
#
# When it stops, it removes the database that it started. The applications share the port, and some share the name of
# their volume with another password, so each one needs a new database.
set -euo pipefail
URL=http://localhost:5080 LABEL=com.microsoft.developer.usvc-dev.creatorProcessId

folder=${1:-}
[ -d "$folder/src/TaskBoard.AppHost" ] || { echo "Usage: $0 <folder with the code>"; exit 1; }
brew_sdk=/opt/homebrew/opt/dotnet@10/libexec
if ! dotnet --list-sdks 2>/dev/null | grep -q '^10\.'; then
  [ -x $brew_sdk/dotnet ] || { echo "The .NET 10 SDK is missing: brew install dotnet@10"; exit 1; }
  export DOTNET_ROOT=$brew_sdk PATH="$brew_sdk:$PATH"
fi
docker info >/dev/null 2>&1 || { echo "Docker is not running"; exit 1; }
if curl -s -o /dev/null -m 2 $URL; then echo "Something else answers on $URL. Stop it first."; exit 1; fi

tmp=$(mktemp -d)
docker volume ls -q | sort > "$tmp/volumes"
docker ps -aq --no-trunc | sort > "$tmp/containers"
touch "$tmp/used"
# Only what Aspire started after this script did. Everything else on this computer stays as it is.
new_containers() { docker ps -aq --no-trunc --filter label=$LABEL | sort | comm -13 "$tmp/containers" -; }
remember_volumes() {
  for c in $(new_containers); do
    docker inspect "$c" --format '{{range .Mounts}}{{if eq .Type "volume"}}{{.Name}}{{println}}{{end}}{{end}}' 2>/dev/null | grep . >> "$tmp/used" || true
  done
}
stop() {
  trap '' INT TERM; trap - EXIT
  echo; echo "Stopping"
  remember_volumes
  kill -TERM -- "-$app" 2>/dev/null || true
  for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 -- "-$app" 2>/dev/null || break; sleep 1; done
  kill -KILL -- "-$app" 2>/dev/null || true
  for c in $(new_containers); do docker rm -f "$c" >/dev/null 2>&1 || true; done
  for v in $(sort -u "$tmp/used" | comm -13 "$tmp/volumes" -); do docker volume rm "$v" >/dev/null 2>&1 && echo "Removed the database $v"; done
  rm -rf "$tmp"
}

# The two ASPIRE settings at the end keep Aspire from asking macOS to trust a certificate. The application uses http.
echo "Building and starting $folder. This takes about a minute."
set -m
(cd "$folder" && exec env ASPNETCORE_ENVIRONMENT=Development DOTNET_ENVIRONMENT=Development ASPIRE_ALLOW_UNSECURED_TRANSPORT=true \
  ASPNETCORE_URLS=http://localhost:18888 ASPIRE_DASHBOARD_OTLP_ENDPOINT_URL=http://localhost:18889 \
  ASPIRE_SUPPRESS_CLI_RUN_HOOK=true ASPIRE_DEVELOPER_CERTIFICATE_DEFAULT_TRUST=false \
  dotnet run --project src/TaskBoard.AppHost) > "$tmp/log" 2>&1 < /dev/null &
app=$!
set +m
trap stop EXIT
trap 'exit 0' INT TERM
until curl -fs -o /dev/null -m 3 $URL; do
  kill -0 $app 2>/dev/null || { echo "It stopped by itself:"; tail -20 "$tmp/log"; exit 1; }
  sleep 1
done
remember_volumes
echo "Ready: $URL"
echo "Sign in as alice@example.test, bob@example.test or carol@example.test with the password Passw0rd!"
echo "Ctrl+C stops it."
[ -t 1 ] && command -v open >/dev/null && open $URL
while kill -0 $app 2>/dev/null; do sleep 1; done
