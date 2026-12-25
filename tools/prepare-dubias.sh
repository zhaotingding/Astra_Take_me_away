#!/usr/bin/env bash
# Prepare Dubias dependencies, apply the tracked Codex isolation patch, and stage Node 22+ on macOS/POSIX.
set -euo pipefail

NODE_BIN=""
OFFLINE=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --node)
      NODE_BIN="${2:-}"
      shift 2
      ;;
    --offline)
      OFFLINE=1
      shift
      ;;
    *)
      echo "Usage: $0 [--node /path/to/node] [--offline]" >&2
      exit 2
      ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
TARGET="$ROOT/dubias"

if [[ ! -e "$ROOT/.git" || ! -f "$TARGET/package-lock.json" ]]; then
  echo "Run this script from a checkout of Astra_Take_me_away." >&2
  exit 1
fi

for folder in "$TARGET" "$TARGET/node_modules"; do
  if [[ -L "$folder" ]]; then
    echo "Refusing to replace a linked dependency directory: $folder" >&2
    exit 1
  fi
done

if [[ -z "$NODE_BIN" && -n "${NVM_DIR:-}" && -x "$NVM_DIR/versions/node/v24.11.1/bin/node" ]]; then
  NODE_BIN="$NVM_DIR/versions/node/v24.11.1/bin/node"
fi
if [[ -z "$NODE_BIN" ]]; then
  NODE_BIN="$(command -v node || true)"
fi
if [[ -z "$NODE_BIN" || ! -x "$NODE_BIN" ]]; then
  echo "Pass --node with the path to Node.js 22+ including npm." >&2
  exit 1
fi

NODE_DIR="$(cd "$(dirname "$NODE_BIN")" && pwd)"
MAJOR="$("$NODE_BIN" -p 'parseInt(process.versions.node, 10)')"
if [[ -z "$MAJOR" || "$MAJOR" -lt 22 ]]; then
  echo "Node.js 22+ is required (found v$("$NODE_BIN" -p 'process.versions.node'))." >&2
  exit 1
fi

NPM_CLI=""
for candidate in \
  "$NODE_DIR/../lib/node_modules/npm/bin/npm-cli.js" \
  "$NODE_DIR/node_modules/npm/bin/npm-cli.js"; do
  if [[ -f "$candidate" ]]; then
    NPM_CLI="$candidate"
    break
  fi
done

cd "$ROOT"
NPM_ARGS=(ci --prefix dubias --ignore-scripts --no-audit --no-fund)
if [[ "$OFFLINE" -eq 1 ]]; then
  NPM_ARGS+=(--offline)
fi

if [[ -n "$NPM_CLI" ]]; then
  "$NODE_BIN" "$NPM_CLI" "${NPM_ARGS[@]}"
else
  NPM_BIN="$NODE_DIR/npm"
  if [[ ! -x "$NPM_BIN" ]]; then
    NPM_BIN="$(command -v npm || true)"
  fi
  if [[ -z "$NPM_BIN" ]]; then
    echo "npm was not found alongside $NODE_BIN." >&2
    exit 1
  fi
  PATH="$NODE_DIR:$PATH" "$NPM_BIN" "${NPM_ARGS[@]}"
fi

# A clean npm restore replaces the patched CLI, so apply the tracked patch every time.
git apply --directory=dubias/node_modules/lmfpd dubias/lmfpd-codex.patch

cp -f "$NODE_BIN" "$TARGET/node"
chmod 755 "$TARGET/node"
"$TARGET/node" "$TARGET/node_modules/lmfpd/bin/fpd.js" --no-update-check --help >/dev/null
echo "Dubias is ready. No model requests were sent."
