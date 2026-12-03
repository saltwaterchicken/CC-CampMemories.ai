#!/usr/bin/env bash
# A stand-in NAS on this Mac: a small Linux machine (Colima) running the server app's Docker container,
# exactly as Container Manager, UGOS or Unraid would. The heavy work stays on the Mac, as on a real NAS.
#
#   scripts/test-nas.sh start <footage folder> [--arm]   start it; Intel by default, like most NAS models
#   scripts/test-nas.sh status                           is it running, and where to look
#   scripts/test-nas.sh logs                             the server's log
#   scripts/test-nas.sh token                            the token the status page asks for
#   scripts/test-nas.sh stop                             stop it (keeps the catalog)
#   scripts/test-nas.sh delete                           remove the Linux machine (keeps the catalog)
#
# The footage folder is mounted read-only twice over (into Linux, and into the container).
# Needs: brew install colima docker docker-compose docker-buildx
set -euo pipefail

PROFILE=sherpa-nas
HERE="$(cd "$(dirname "$0")/.." && pwd)"
DATA="${SHERPA_TEST_DATA:-$HOME/Library/Application Support/CCVideoSherpa/test-nas}"
STATE="$DATA/.footage"
export DOCKER_CONTEXT="colima-$PROFILE"

compose() {
  SHERPA_TEST_FOOTAGE="$(cat "$STATE")" SHERPA_TEST_SHARE="$(basename "$(cat "$STATE")")" SHERPA_TEST_DATA="$DATA" \
  SHERPA_TEST_TZ="$(readlink /etc/localtime | sed 's#.*/zoneinfo/##')" \
    docker compose -f "$HERE/compose.test.yaml" -p sherpa-test "$@"
}

need() { command -v "$1" >/dev/null || { echo "Needs $1: brew install colima docker docker-compose docker-buildx" >&2; exit 1; }; }

case "${1:-status}" in
  start)
    need colima; need docker
    FOOTAGE="$(cd "${2:?usage: test-nas.sh start <footage folder> [--arm]}" && pwd)"
    PLATFORM=linux/amd64
    [ "${3:-}" = "--arm" ] && PLATFORM=linux/arm64
    mkdir -p "$DATA"
    PREV="$(cat "$STATE" 2>/dev/null || true)"
    echo "$FOOTAGE" > "$STATE"
    if colima status -p "$PROFILE" >/dev/null 2>&1 && [ "$PREV" != "$FOOTAGE" ]; then
      echo "Footage folder changed; restarting the Linux machine with the new folder…"
      colima stop -p "$PROFILE"
    fi
    if ! colima status -p "$PROFILE" >/dev/null 2>&1; then
      # vz + Rosetta: Apple's own virtualization; Intel containers run through Rosetta, like a DS420+.
      # Only the footage (read-only) and the data folder are shared with Linux, not the whole home folder.
      colima start -p "$PROFILE" --vm-type vz --vz-rosetta --cpu 2 --memory 4 --disk 20 \
        --mount "$FOOTAGE" --mount "$DATA:w"
    fi
    SHERPA_TEST_PLATFORM="$PLATFORM" compose up -d --build
    echo
    echo "Test NAS is running ($PLATFORM), watching: $FOOTAGE"
    echo "Status page: http://localhost:8750   Token: $(cat "$DATA/token.txt" 2>/dev/null || echo 'run: scripts/test-nas.sh token')"
    ;;
  status)
    if colima status -p "$PROFILE" >/dev/null 2>&1; then
      compose ps
      curl -s localhost:8750/health && echo
      echo "Status page: http://localhost:8750   Footage: $(cat "$STATE" 2>/dev/null)"
    else
      echo "The test NAS isn't running. Start it with: scripts/test-nas.sh start <footage folder>"
    fi
    ;;
  logs) compose logs --tail 100 ;;
  token) cat "$DATA/token.txt" ;;
  stop) compose down || true; colima stop -p "$PROFILE" ;;
  delete) compose down || true; colima delete -f -p "$PROFILE"; echo "Catalog and token kept in: $DATA" ;;
  *) sed -n '2,13p' "$0"; exit 1 ;;
esac
