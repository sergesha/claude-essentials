#!/bin/bash
# Release delivery uses prebuilt, security-qualified GHCR images. stdout is MCP only.
set -eo pipefail
REPO="sergesha/claude-essentials"
TAG_PREFIX="redis-memory-mcp-v"
REF="${REDIS_MEMORY_MCP_REF:-}"
WORK_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/redis-memory-mcp"
REF_FILE="$WORK_DIR/.installed-ref"
mkdir -p "$WORK_DIR"
log() { echo "🧠 redis-memory-mcp: $*" >&2; }
latest_release() {
  curl -fsSL --connect-timeout 5 --max-time 10 "https://api.github.com/repos/$REPO/releases" 2>/dev/null \
    | grep -m1 "\"tag_name\": *\"$TAG_PREFIX" \
    | sed -E 's/.*"tag_name"[[:space:]]*:[[:space:]]*"([^"]+)".*/\1/'
}
if [ -z "$REF" ]; then
  REF="$(latest_release || true)"
  if [ -z "$REF" ] && [ -f "$REF_FILE" ]; then
    REF="$(cat "$REF_FILE")"
    log "Release lookup failed; reusing installed ref."
  fi
fi
if [[ ! "$REF" =~ ^redis-memory-mcp-v([0-9]+)\.([0-9]+)\.([0-9]+)$ ]]; then
  log "A published redis-memory-mcp-vX.Y.Z release is required. For development use docker-compose.build.yaml explicitly."
  exit 1
fi
CONTAINER_PER_SESSION="${REDIS_MEMORY_MCP_CONTAINER_PER_SESSION:-}"
if [[ -z "$CONTAINER_PER_SESSION" ]]; then
  # Older plugin manifests and manual launchers still send the inverse flag.
  case "${REDIS_MEMORY_MCP_REUSE_PROCESS:-1}" in
    0) CONTAINER_PER_SESSION=1 ;;
    1) CONTAINER_PER_SESSION=0 ;;
    *) log "The legacy REDIS_MEMORY_MCP_REUSE_PROCESS expects 0 or 1. Use REDIS_MEMORY_MCP_CONTAINER_PER_SESSION instead."; exit 1 ;;
  esac
fi
case "$CONTAINER_PER_SESSION" in
  0|1) ;;
  *) log "REDIS_MEMORY_MCP_CONTAINER_PER_SESSION expects 0 or 1."; exit 1 ;;
esac
# Preserve explicit historical pins: those releases predate registry delivery.
if (( 10#${BASH_REMATCH[1]} == 0 && 10#${BASH_REMATCH[2]} < 12 )); then
  if [[ "$CONTAINER_PER_SESSION" != 1 ]]; then
    log "This historical image predates session reuse. Set REDIS_MEMORY_MCP_CONTAINER_PER_SESSION=1 for this pin."
    exit 1
  fi
  log "Legacy $REF uses its original source-build launcher."
  rm -f "$WORK_DIR/.compose-ref"
  legacy="$(mktemp)"
  trap 'rm -f "$legacy"' EXIT
  curl -fsSL --connect-timeout 10 --max-time 60 "https://raw.githubusercontent.com/$REPO/$REF/redis-memory-mcp/start.sh" -o "$legacy"
  REDIS_MEMORY_MCP_REF="$REF" bash "$legacy"
  exit $?
fi
VERSION="${REF#$TAG_PREFIX}"
MODE="${REDIS_MEMORY_MCP_MODE:-dedicated}"
case "$MODE" in dedicated|shared) ;; *) log "Invalid REDIS_MEMORY_MCP_MODE: expected dedicated or shared."; exit 1;; esac
if [ "$MODE" = shared ] && { [ -z "${REDIS_URL:-}" ] || [ -z "${EMBED_URL:-}" ]; }; then
  log "Shared mode requires REDIS_URL and EMBED_URL."
  exit 1
fi
IMAGE="ghcr.io/sergesha/redis-memory-mcp:$VERSION"
export REDIS_MEMORY_MCP_IMAGE="$IMAGE"
export REDIS_MEMORY_EMBEDDINGS_IMAGE="ghcr.io/sergesha/redis-memory-embeddings:$VERSION"
# Resolve the container engine's host rather than the architecture of this shell.
NATIVE_PLATFORM="$(docker version --format '{{.Server.Os}}/{{.Server.Arch}}' 2>/dev/null || true)"
case "$NATIVE_PLATFORM" in
  linux/amd64|linux/arm64) ;;
  *) NATIVE_PLATFORM="$(docker info --format '{{.Host.OS}}/{{.Host.Arch}}' 2>/dev/null || true)" ;;
esac
case "$NATIVE_PLATFORM" in
  linux/amd64|linux/arm64) ;;
  *) log "A Linux AMD64 or ARM64 Docker or Podman host is required."; exit 1 ;;
esac
export DOCKER_DEFAULT_PLATFORM="$NATIVE_PLATFORM"

ensure_native_image() {
  local reference="$1" platform
  platform="$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$reference" 2>/dev/null || true)"
  if [[ "$platform" != "$NATIVE_PLATFORM" ]]; then
    log "Pulling $reference for $NATIVE_PLATFORM..."
    docker pull --platform "$NATIVE_PLATFORM" "$reference" >&2
    platform="$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$reference")"
    if [[ "$platform" != "$NATIVE_PLATFORM" ]]; then
      log "Image $reference has platform $platform; expected $NATIVE_PLATFORM."
      return 1
    fi
  fi
}
# Cached images of the right architecture can be used without a network pull.
ensure_native_image "$IMAGE"
# Keep the release tag visible in Docker while binding the launch to the digest.
IMAGE_DIGEST_REF="$(docker image inspect --format '{{index .RepoDigests 0}}' "$IMAGE")"
if [[ ! "$IMAGE_DIGEST_REF" =~ ^ghcr.io/sergesha/redis-memory-mcp@sha256:[a-f0-9]{64}$ ]]; then
  log "The MCP image has no valid registry digest. Pull the selected release again."
  exit 1
fi
IMAGE="$IMAGE@${IMAGE_DIGEST_REF##*@}"
# --add-host maps host.docker.internal to the host gateway. On Docker Desktop
# (macOS/Windows) it already resolves; on Linux Docker Engine it does not unless
# mapped explicitly, so the server couldn't reach Redis/Gemma on the host there.
# That gateway address only reaches host-published ports, though -- a backend
# bound to 127.0.0.1 (loopback-only, e.g. for host-level isolation) is not
# reachable through it from a different container's network namespace, no
# matter what URL/env points at it. REDIS_MEMORY_MCP_NETWORK sidesteps that:
# when set, this container joins that (pre-existing) network directly instead
# of relying on the host gateway, so it can reach a same-network peer by
# container name/IP even when that peer publishes no host port at all. Unset
# by default -- existing dedicated/shared setups using host.docker.internal
# are unaffected.
NETWORK_ARGS=()
if [ -n "${REDIS_MEMORY_MCP_NETWORK:-}" ]; then
  NETWORK_ARGS=(--network "$REDIS_MEMORY_MCP_NETWORK")
fi

# REDIS_MEMORY_MCP_SOCKET_DIR sidesteps the same host.docker.internal
# limitation for Unix sockets: when set, that host directory (expected to
# contain a Redis Unix socket, and optionally an EMBED_SOCKET file/socket
# proxying the embeddings endpoint -- e.g. via a socat sidecar) is bind-mounted
# into this container at the identical path, and the container joins the
# socket owner's group (--group-add keep-groups) so it can actually open a
# group-gated (mode 770) socket that belongs to a different host user than
# whichever user launched this container. REDIS_URL can then be a unix://
# path under that directory (redis-py's `from_url` supports this natively,
# no server code change needed); EMBED_SOCKET (below) is what lets the
# embeddings HTTP client use the same mechanism, since a bare http:// URL
# has no unix-socket equivalent.
SOCKET_MOUNT_ARGS=()
if [ -n "${REDIS_MEMORY_MCP_SOCKET_DIR:-}" ]; then
  SOCKET_MOUNT_ARGS=(-v "${REDIS_MEMORY_MCP_SOCKET_DIR}:${REDIS_MEMORY_MCP_SOCKET_DIR}" --group-add keep-groups)
fi

# Defaults are applied HERE, by export, so the run below can pass every
# variable by NAME. That is not a style choice: with ACLs (0.8.0) REDIS_URL
# carries the namespace password, and `-e NAME=value` writes that value into
# this process's argv. /proc/<pid>/cmdline is world-readable on a stock Linux
# host, so every other local user -- and anything that prints a process tree,
# `systemctl status` and `ps` included -- reads the password in clear text.
# `-e NAME` makes docker/podman copy the value out of this process's
# environment instead, and /proc/<pid>/environ is 0400, owner only.
# Behaviour is identical: an exported-but-empty variable is still passed as an
# empty string (verified against podman), which is what the old explicit
# `-e "EMBED_SOCKET="` did.
export REDIS_URL="${REDIS_URL:-redis://host.docker.internal:6379/0}"
export EMBED_URL="${EMBED_URL:-http://host.docker.internal:8082}"
export EMBED_SOCKET="${EMBED_SOCKET:-}"
export INDEX_NAME="${INDEX_NAME:-idx:memories}"
export NAMESPACE="${NAMESPACE:-}"
export CHUNK_MAX_TOKENS="${CHUNK_MAX_TOKENS:-256}"
export EMBED_DIMENSION="${EMBED_DIMENSION:-256}"

CONTAINER_ARGS=(
  --platform "$NATIVE_PLATFORM"
  --add-host=host.docker.internal:host-gateway
  "${NETWORK_ARGS[@]}"
  "${SOCKET_MOUNT_ARGS[@]}"
)

SESSION_ENV=(
  -e REDIS_URL
  -e EMBED_URL
  -e EMBED_SOCKET
  -e INDEX_NAME
  -e NAMESPACE
  -e CHUNK_MAX_TOKENS
  -e EMBED_DIMENSION
)

broker_key() {
  local key_file="$WORK_DIR/.broker-key" candidate key
  if [[ ! -e "$key_file" ]]; then
    candidate="$(mktemp "$WORK_DIR/.broker-key.XXXXXX")" || return 1
    if ! od -An -N32 -tx1 /dev/urandom | tr -d '[:space:]' > "$candidate"; then
      rm -f "$candidate"
      return 1
    fi
    if ! ln "$candidate" "$key_file" 2>/dev/null && [[ ! -f "$key_file" ]]; then
      rm -f "$candidate"
      return 1
    fi
    rm -f "$candidate"
  fi
  if [[ -L "$key_file" || ! -O "$key_file" ]]; then
    return 1
  fi
  local mode
  mode="$(stat -c %a "$key_file" 2>/dev/null || stat -f %Lp "$key_file")" || return 1
  [[ "$mode" == 600 ]] || return 1
  key="$(cat "$key_file")" || return 1
  [[ "$key" =~ ^[0-9a-f]{64}$ ]] || return 1

  printf '%s\n' "$key"
}

digest_fields() {
  if command -v sha256sum >/dev/null 2>&1; then
    printf '%s\0' "$@" | sha256sum | cut -d' ' -f1
  else
    printf '%s\0' "$@" | shasum -a 256 | cut -d' ' -f1
  fi
}

reserve_broker() {
  local state actual_image actual_profile running deadline
  deadline=$((SECONDS + 15))
  while (( SECONDS < deadline )); do
    if state="$(docker container inspect --format '{{.Id}} {{.Config.Image}} {{index .Config.Labels "io.github.sergesha.redis-memory-stdio-profile"}} {{.State.Running}}' "$broker" 2>/dev/null)"; then
      read -r container actual_image actual_profile running <<< "$state"
      if [[ ! "$container" =~ ^[0-9a-f]{64}$ ||
        ( "$actual_image" != "$IMAGE" && "$actual_image" != "$IMAGE_DIGEST_REF" ) ||
        "$actual_profile" != "$profile" ]]; then
        log "The broker slot is occupied by a different image, network, mount or launcher identity. Close its sessions and allow it to exit, or set REDIS_MEMORY_MCP_CONTAINER_PER_SESSION=1."
        return 1
      fi
      if [[ "$running" == true ]] && docker exec "$container" python -m stdio_broker ready >/dev/null 2>&1; then
        return 0
      fi
    elif docker run --rm -d --init --name "$broker" --label "$label=$profile" \
      "${CONTAINER_ARGS[@]}" "$IMAGE" python -m stdio_broker serve >&2; then
      continue
    fi
    sleep 0.2
  done
  log "The Redis Memory broker did not become ready."
  return 1
}

acquire_backend_lease() {
  local lease_dir reply
  lease_dir="$(mktemp -d "$WORK_DIR/.backend-lease.XXXXXX")"
  mkfifo "$lease_dir/granted"
  # fd 3 holds the client's stdin open. The private FIFO carries only the
  # grant; this works on Bash 3.2 and needs no host flock/Python dependency.
  exec 3> >(docker exec -i "$container" python -m stdio_broker backend-lease > "$lease_dir/granted")
  IFS= read -r reply < "$lease_dir/granted" || reply=""
  rm -f "$lease_dir/granted"
  rmdir "$lease_dir"
  if [[ "$reply" != locked ]]; then
    log "The Redis Memory broker did not grant the dedicated backend lease."
    return 1
  fi
}

ensure_dedicated_redis() {
  local redis_id state deadline redis_image
  redis_id="$("${compose[@]}" ps --all --quiet redis)"
  if [[ -n "$redis_id" ]]; then
    if [[ ! "$redis_id" =~ ^[a-f0-9]{12,64}$ ]]; then
      log "Expected one existing Redis container for this Compose project."
      return 1
    fi
    state="$(docker container inspect --format '{{.State.Running}}' "$redis_id")"
    case "$state" in
      false) docker start "$redis_id" >&2 ;;
      true) ;;
      *) log "Could not determine whether the existing Redis container is running."; return 1 ;;
    esac
    # Starting the existing container retains its image, command and mounts.
    deadline=$((SECONDS + 180))
    while (( SECONDS < deadline )); do
      state="$(docker container inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$redis_id")"
      case "$state" in
        healthy|running) return 0 ;;
        starting|restarting) sleep 1 ;;
        *) break ;;
      esac
    done
    log "The existing Redis container is not ready. Inspect it before restarting the launcher."
    return 1
  fi

  # With no surviving container, neither a release cache nor a local override
  # establishes what Redis version last owned a data directory.
  if [[ -e "$WORK_DIR/.compose-ref" || -e "$WORK_DIR/docker-compose.local.yaml" ]]; then
    log "No Redis container found for this installation. Restore or provision its Redis backend explicitly before starting MCP."
    return 1
  fi
  # Bind sources belong to the container engine, which may be on another host.
  # Check the directory as it will actually be mounted by the Redis service.
  if ! docker run --rm --network none --read-only --entrypoint python \
      --mount "type=bind,source=$WORK_DIR,target=/deployment,readonly" "$IMAGE" -c '
from pathlib import Path

directory = Path("/deployment/redis_data")
if directory.is_symlink() or (directory.exists() and
        (not directory.is_dir() or next(directory.iterdir(), None) is not None)):
    raise SystemExit(1)
' >&2; then
    log "Cannot verify an empty Redis data directory. Restore or provision its Redis backend explicitly before starting MCP."
    return 1
  fi

  redis_image="$("${compose[@]}" config --images redis)"
  ensure_native_image "$redis_image"
  "${compose[@]}" up -d --no-deps --no-recreate --no-build --pull missing --wait --wait-timeout 180 redis >&2
}

if [[ "$CONTAINER_PER_SESSION" == 0 ]]; then
  if [[ "$(docker image inspect --format '{{index .Config.Labels "io.github.sergesha.redis-memory-stdio-broker"}}' "$IMAGE")" != 2 ]]; then
    log "The selected image predates session-aware reuse. Select a current release or set REDIS_MEMORY_MCP_CONTAINER_PER_SESSION=1."
    exit 1
  fi
  if ! key="$(broker_key)"; then
    log "Could not read or create the private installation key."
    exit 1
  fi
  # The effective engine already owns the container name registry. Context
  # aliases for the same daemon must resolve the same installation slot.
  slot="$(digest_fields redis-memory-slot-v2 "$(id -u)" "$key")"
  broker="redis-memory-mcp-stdio-v2-$slot"
  label="io.github.sergesha.redis-memory-stdio-profile"
  profile="$(digest_fields "$slot" "$IMAGE_DIGEST_REF" "$NATIVE_PLATFORM" "$(id -G)" \
    "${REDIS_MEMORY_MCP_NETWORK:-}" "${REDIS_MEMORY_MCP_SOCKET_DIR:-}")"
  unset key
  # Docker arbitrates concurrent claims. Check the winning profile before a
  # dedicated launcher can reconfigure Redis or the embeddings backend.
  reserve_broker
  if [[ "$MODE" == dedicated ]]; then acquire_backend_lease; fi
fi

COMPOSE_FILE="$WORK_DIR/docker-compose.yaml"
if [ "$MODE" = dedicated ]; then
  # Legacy launchers never provide this variable. In this launcher it is used
  # to render the recipe, and applied to Redis only for a fresh installation.
  export REDIS_MEMORY_MCP_BOOTSTRAP_REDIS_IMAGE=redis:8-alpine
  INSTALLED_REF="$(cat "$WORK_DIR/.compose-ref" 2>/dev/null || true)"
  if [ "$INSTALLED_REF" != "$REF" ] || [ ! -f "$COMPOSE_FILE" ]; then
    temporary="$(mktemp "$WORK_DIR/compose.XXXXXX")"
    trap 'rm -f "$temporary"' EXIT
    curl -fsSL --connect-timeout 10 --max-time 60 "https://raw.githubusercontent.com/$REPO/$REF/redis-memory-mcp/docker-compose.yaml" -o "$temporary"
    mv "$temporary" "$COMPOSE_FILE"
    trap - EXIT
  fi
  compose=(docker compose -f "$COMPOSE_FILE")
  if [ -f "$WORK_DIR/docker-compose.local.yaml" ]; then
    compose+=(-f "$WORK_DIR/docker-compose.local.yaml")
  fi
  # Keep the qualified embeddings image and the host platform when a cached
  # Compose file predates native selection. Preserve the existing storage mounts.
  release_file="$WORK_DIR/docker-compose.release.yaml"
  temporary="$(mktemp "$WORK_DIR/release.XXXXXX")"
  trap 'rm -f "$temporary"' EXIT
  # Expand the platform and release in each Compose process. Concurrent
  # launchers can share this file without substituting each other's settings.
  cat > "$temporary" <<'YAML'
services:
  redis:
    platform: ${DOCKER_DEFAULT_PLATFORM:?Expected the container engine platform}
  embeddings:
    image: ${REDIS_MEMORY_EMBEDDINGS_IMAGE:?Expected the release image}
    platform: ${DOCKER_DEFAULT_PLATFORM:?Expected the container engine platform}
YAML
  mv "$temporary" "$release_file"
  trap - EXIT
  compose+=(-f "$release_file")
  ensure_dedicated_redis
  embeddings_image="$("${compose[@]}" config --images embeddings)"
  ensure_native_image "$embeddings_image"
  "${compose[@]}" up -d --no-deps --no-build --pull missing --wait --wait-timeout 180 embeddings >&2
else
  log "Shared mode: using the existing backend."
fi
# Dedicated configuration is refreshed independently of shared bridge activation.
printf '%s\n' "$REF" > "$REF_FILE"
if [ "$MODE" = dedicated ]; then printf '%s\n' "$REF" > "$WORK_DIR/.compose-ref"; fi
log "Ready ($REF)."

if [[ "$CONTAINER_PER_SESSION" == 1 ]]; then
  exec docker run --rm -i "${CONTAINER_ARGS[@]}" "${SESSION_ENV[@]}" "$IMAGE"
fi
# Release the lease before handing over stdin. Never replay a client stream.
if [[ "$MODE" == dedicated ]]; then exec 3>&-; fi
exec docker exec -i "${SESSION_ENV[@]}" "$container" python -m stdio_broker attach
