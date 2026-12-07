#!/usr/bin/env bash
# A stand-in NAS on this Mac: a small Linux machine (Colima) running the server app's Docker container,
# exactly as Container Manager, UGOS or Unraid would. The heavy work stays on the Mac, as on a real NAS.
#
#   scripts/test-nas.sh start <footage folder> [--arm] [--read-only]
#                                                        start it; Intel by default, like most NAS models
#   scripts/test-nas.sh status                           is it running, and where to look
#   scripts/test-nas.sh logs                             the server's log
#   scripts/test-nas.sh token                            the token the status page asks for
#   scripts/test-nas.sh stop                             stop it (keeps the catalog)
#   scripts/test-nas.sh delete                           remove the Linux machine (keeps the catalog)
#
# CampMemories.ai writes only inside hidden .cc-index folders in the footage folder. Use a folder of COPIES, not your
# originals. --read-only mounts it read-only twice over (into Linux, and into the container).
# Needs: brew install colima docker docker-compose docker-buildx
set -euo pipefail

PROFILE=campmemories-nas
HERE="$(cd "$(dirname "$0")/.." && pwd)"
DATA="${CAMPMEMORIES_TEST_DATA:-$HOME/Library/Application Support/CampMemories/test-nas}"
STATE="$DATA/.footage"
export DOCKER_CONTEXT="colima-$PROFILE"

compose() {
  local folder; folder="$(cut -d'|' -f1 "$STATE")"
  CAMPMEMORIES_TEST_FOOTAGE="$folder" CAMPMEMORIES_TEST_SHARE="$(basename "$folder")" CAMPMEMORIES_TEST_DATA="$DATA" \
  CAMPMEMORIES_TEST_TZ="$(readlink /etc/localtime | sed 's#.*/zoneinfo/##')" \
    docker compose -f "$HERE/compose.test.yaml" -p campmemories-test "$@"
}

need() { command -v "$1" >/dev/null || { echo "Needs $1: brew install colima docker docker-compose docker-buildx" >&2; exit 1; }; }

case "${1:-status}" in
  start)
    need colima; need docker
    FOOTAGE="$(cd "${2:?usage: test-nas.sh start <footage folder> [--arm] [--read-only]}" && pwd)"
    PLATFORM=linux/amd64; MODE=w; RO=""
    for opt in "${@:3}"; do
      case "$opt" in
        --arm) PLATFORM=linux/arm64 ;;
        --read-only) MODE=ro; RO=":ro" ;;
        *) echo "unknown option $opt" >&2; exit 1 ;;
      esac
    done
    mkdir -p "$DATA"
    PREV="$(cat "$STATE" 2>/dev/null || true)"
    echo "$FOOTAGE|$MODE" > "$STATE"
    if colima status -p "$PROFILE" >/dev/null 2>&1 && [ "$PREV" != "$FOOTAGE|$MODE" ]; then
      echo "Footage folder or mode changed; restarting the Linux machine…"
      colima stop -p "$PROFILE"
    fi
    if ! colima status -p "$PROFILE" >/dev/null 2>&1; then
      # vz + Rosetta: Apple's own virtualization; Intel containers run through Rosetta, like a DS420+.
      # Only the footage and the data folder are shared with Linux, not the whole home folder.
      if [ "$MODE" = w ]; then FMOUNT="$FOOTAGE:w"; else FMOUNT="$FOOTAGE"; fi
      colima start -p "$PROFILE" --vm-type vz --vz-rosetta --cpu 2 --memory 4 --disk 20 \
        --mount "$FMOUNT" --mount "$DATA:w"
    fi
    CAMPMEMORIES_TEST_PLATFORM="$PLATFORM" CAMPMEMORIES_TEST_RO="$RO" compose up -d --build
    echo
    echo "Test NAS is running ($PLATFORM), watching: $FOOTAGE ($([ "$MODE" = w ] && echo 'writes .cc-index folders' || echo read-only))"
    echo "Status page: http://localhost:8750   Token: $(cat "$DATA/token.txt" 2>/dev/null || echo 'run: scripts/test-nas.sh token')"
    ;;
  status)
    if colima status -p "$PROFILE" >/dev/null 2>&1; then
      compose ps
      curl -s localhost:8750/health && echo
      echo "Status page: http://localhost:8750   Footage: $(cut -d'|' -f1 "$STATE" 2>/dev/null)"
    else
      echo "The test NAS isn't running. Start it with: scripts/test-nas.sh start <footage folder>"
    fi
    ;;
  logs) compose logs --tail 100 ;;
  token) cat "$DATA/token.txt" ;;
  stop) compose down || true; colima stop -p "$PROFILE" ;;
  delete) compose down || true; colima delete -f -p "$PROFILE"; echo "Catalog and token kept in: $DATA" ;;
  *) sed -n '2,15p' "$0"; exit 1 ;;
esac
