#!/bin/bash
# Expo mode: keeps the Mac awake, starts the backend (no auto-reload) and a public HTTPS tunnel
# for the Alexa skill, then prints the endpoint URL to paste into the Alexa console.
# Ctrl+C stops everything.
set -u
cd "$(dirname "$0")"

PORT=8000
LOG_DIR=logs
SERVER_LOG="$LOG_DIR/expo_server.log"
TUNNEL_LOG="$LOG_DIR/expo_tunnel.log"
SERVER_PID=""
TUNNEL_PID=""
CAFFEINATE_PID=""

fail() { echo; echo "ERROR: $*"; exit 1; }

cleanup() {
  echo
  echo "Stopping expo services..."
  for pid in $TUNNEL_PID $SERVER_PID $CAFFEINATE_PID; do kill "$pid" 2>/dev/null; done
  wait 2>/dev/null
}
trap cleanup EXIT
trap 'exit 130' INT TERM

echo "Pre-flight checks..."
[ -f .env ] || fail ".env is missing."
[ -x .venv/bin/uvicorn ] || fail "Virtualenv not set up. Run ./start.sh once first."
command -v cloudflared >/dev/null || fail "cloudflared is not installed. Run: brew install cloudflared"
grep -q '^AUTH_MODE=dev' .env && fail "AUTH_MODE=dev accepts fake logins. Set AUTH_MODE=firebase before opening a public tunnel."
grep -q '^ALEXA_SKILL_ID=amzn1\.ask\.skill\.' .env || fail "ALEXA_SKILL_ID is not set in .env."
if lsof -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  fail "Port $PORT is already in use. Stop the other server (Ctrl+C in its terminal) and rerun."
fi
NEO4J_HOSTPORT=$(grep -E '^NEO4J_URI=' .env | tr -d '\r"' | sed -E 's#^[^=]+=[^:]+://([^/]+).*#\1#')
NEO4J_HOST=${NEO4J_HOSTPORT%%:*}
NEO4J_PORT=${NEO4J_HOSTPORT##*:}
nc -z -G 3 "$NEO4J_HOST" "$NEO4J_PORT" >/dev/null 2>&1 || fail "Neo4j is not reachable at $NEO4J_HOST:$NEO4J_PORT. Start Neo4j first."
echo "  ok"

mkdir -p "$LOG_DIR"
caffeinate -dims &
CAFFEINATE_PID=$!
echo "Keeping the Mac awake while expo mode runs (keep it plugged in)."

start_backend() {
  .venv/bin/uvicorn app:app --host 127.0.0.1 --port "$PORT" >>"$SERVER_LOG" 2>&1 &
  SERVER_PID=$!
  for _ in $(seq 1 120); do
    curl -sf "http://127.0.0.1:$PORT/health" >/dev/null && return 0
    kill -0 "$SERVER_PID" 2>/dev/null || return 1
    sleep 1
  done
  return 1
}

echo "Starting backend (log: $SERVER_LOG)..."
: >"$SERVER_LOG"
start_backend || fail "Backend did not start. See $SERVER_LOG"
echo "  backend is up"

echo "Starting public tunnel (log: $TUNNEL_LOG)..."
# HTTP/2 over TCP holds up far better than the default QUIC/UDP on hotspot and venue networks.
cloudflared tunnel --protocol http2 --url "http://127.0.0.1:$PORT" >"$TUNNEL_LOG" 2>&1 &
TUNNEL_PID=$!
URL=""
for _ in $(seq 1 45); do
  URL=$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$TUNNEL_LOG" | grep -v '://api\.' | head -1)
  [ -n "$URL" ] && break
  kill -0 "$TUNNEL_PID" 2>/dev/null || fail "Tunnel exited. See $TUNNEL_LOG"
  sleep 1
done
[ -n "$URL" ] || fail "Tunnel did not report a URL. See $TUNNEL_LOG"

echo "Waiting for the public URL to come online..."
# Resolve via 1.1.1.1 and pin it: probing a brand-new hostname too early makes macOS cache a
# negative DNS answer, which would keep local checks failing after the tunnel is actually live.
HOST=${URL#https://}
public_ok() {
  local ip
  ip=$(dig +short +time=3 +tries=1 @1.1.1.1 "$HOST" 2>/dev/null | grep -E '^[0-9.]+$' | head -1)
  [ -n "$ip" ] && curl -sf --max-time 10 --resolve "$HOST:443:$ip" "$URL/health" >/dev/null
}
ONLINE=""
for _ in $(seq 1 45); do
  if public_ok; then
    ONLINE=1
    break
  fi
  kill -0 "$TUNNEL_PID" 2>/dev/null || fail "Tunnel exited. See $TUNNEL_LOG"
  sleep 2
done
if [ -z "$ONLINE" ]; then
  echo "WARNING: could not confirm the public URL from this Mac yet. It usually comes online within"
  echo "a minute; test from the Alexa console Test tab, and rerun this script if Alexa can't reach it."
fi

ENDPOINT="$URL/alexa"
printf '%s' "$ENDPOINT" | pbcopy

cat <<EOF

=====================================================================
 EXPO MODE IS LIVE

 Alexa endpoint (already copied to your clipboard):

   $ENDPOINT

 Alexa console -> Build -> Endpoint:
   1. Select HTTPS, paste it into "Default Region"
   2. SSL: "...sub-domain of a domain that has a wildcard certificate..."
   3. Save Endpoints

 Then on the Echo Show: "Alexa, open department assistant"
 Press Ctrl+C here to stop everything.
=====================================================================

EOF

# A crashed (or deliberately killed, to load new code) backend is restarted behind the same
# tunnel, so the Alexa endpoint URL stays valid. Only a dead tunnel needs a full rerun.
# cloudflared stays running while disconnected, so the public URL itself is probed every ~30s.
TICK=0
PUBLIC_FAILS=0
while kill -0 "$TUNNEL_PID" 2>/dev/null; do
  if ! kill -0 "$SERVER_PID" 2>/dev/null; then
    echo "$(date +%H:%M:%S) Backend stopped; restarting it (Alexa URL stays the same)..."
    if start_backend; then
      echo "  backend is back up"
    else
      echo "  restart failed, retrying shortly. See $SERVER_LOG"
    fi
  fi
  TICK=$((TICK + 1))
  if [ $((TICK % 6)) -eq 0 ]; then
    if public_ok; then
      [ "$PUBLIC_FAILS" -ge 2 ] && echo "$(date +%H:%M:%S) Public URL is reachable again."
      PUBLIC_FAILS=0
    else
      PUBLIC_FAILS=$((PUBLIC_FAILS + 1))
      if [ "$PUBLIC_FAILS" -eq 2 ]; then
        echo "$(date +%H:%M:%S) WARNING: Alexa can't reach the public URL (internet/tunnel problem)."
        echo "  Check the laptop's internet. If it doesn't recover in a minute or two, press Ctrl+C,"
        echo "  rerun ./start_expo.sh, and paste the new URL into the Alexa console."
      fi
    fi
  fi
  sleep 5
done
echo "Tunnel stopped unexpectedly. See $TUNNEL_LOG"
echo "Rerun ./start_expo.sh (the tunnel URL will change; paste the new one into the console)."
exit 1
