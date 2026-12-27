#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
mkdir -p data/logs
python=.venv/bin/python
read -r host port < <("$python" -c 'from app.config import HubSettings; c=HubSettings(); assert c.hub_auth_token and c.webdav_password; print(c.hub_host,c.hub_port)')
running() {
    local pidfile="data/$1.pid"
    [[ -s "$pidfile" ]] && kill -0 "$(cat "$pidfile")" 2>/dev/null && [[ "$(readlink /proc/$(cat "$pidfile")/cwd)" == "$PWD" ]]
}
start_service() {
    local name=$1
    shift
    if running "$name"; then return; fi
    setsid "$python" "$@" </dev/null >>"data/logs/$name.log" 2>&1 &
    echo $! >"data/$name.pid"
}
stop_service() {
    if running "$1"; then
        kill "$(cat "data/$1.pid")"
        for i in {1..50}; do running "$1" || break; sleep 0.1; done
        if running "$1"; then echo "$1 did not stop" >&2; return 1; fi
    fi
    rm -f "data/$1.pid"
}
case "${1:-status}" in
    start)
        start_service api -m uvicorn app.main:app --host "$host" --port "$port" --no-access-log
        start_service dav -m app.webdav_server ;;
    stop) stop_service api; stop_service dav ;;
    restart) "$0" stop; "$0" start ;;
    status) for name in api dav; do if running "$name"; then echo "$name running"; else echo "$name stopped"; fi; done ;;
    *) echo 'Usage: run_hub.sh start|stop|restart|status'; exit 2 ;;
esac
