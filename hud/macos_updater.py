"""Transactional macOS .app bundle replacement from a verified .dmg archive.

Stages and validates the incoming bundle before asking the active HUD to quit,
and restores the previous .app bundle automatically if the final swap fails.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile

from macos_platform import app_data_root


def current_app_bundle(executable: Path | None = None) -> Path | None:
    exe = (executable or Path(sys.executable)).resolve()
    for parent in exe.parents:
        if parent.suffix.lower() == '.app':
            return parent
    return None


UPDATE_SCRIPT = r'''#!/usr/bin/env bash
set -euo pipefail

DMG="$1"
TARGET_APP="$2"
OWNER_PID="$3"
DATA_ROOT="$4"

PARENT_DIR="$(dirname "$TARGET_APP")"
if [[ ! -d "$TARGET_APP" || ! -w "$PARENT_DIR" ]]; then
  exit 11
fi

MNT="$(mktemp -d "${TMPDIR:-/tmp}/astra-dmg.XXXXXX")"
STAGE="${TARGET_APP}.staging.$$"
BACKUP="${TARGET_APP}.backup.$$"
HANDED_OFF=0

detach_dmg() {
  hdiutil detach "$MNT" -quiet >/dev/null 2>&1 || hdiutil detach "$MNT" -force -quiet >/dev/null 2>&1 || true
  rmdir "$MNT" >/dev/null 2>&1 || true
}

cleanup() {
  if [[ "$HANDED_OFF" -eq 0 ]]; then
    rm -rf "$STAGE" >/dev/null 2>&1 || true
  fi
  detach_dmg
}
trap cleanup EXIT

# 1. Mount DMG read-only and stage the new .app BEFORE stopping the running HUD.
hdiutil attach "$DMG" -nobrowse -readonly -mountpoint "$MNT" -quiet
SRC_APP="$(find "$MNT" -maxdepth 1 -name '*.app' -type d | head -n 1)"
if [[ -z "$SRC_APP" || ! -x "$SRC_APP/Contents/MacOS/AstraHUD" ]]; then
  exit 12
fi

rm -rf "$STAGE"
ditto "$SRC_APP" "$STAGE"
detach_dmg
xattr -dr com.apple.quarantine "$STAGE" >/dev/null 2>&1 || true
if [[ ! -x "$STAGE/Contents/MacOS/AstraHUD" ]]; then
  exit 13
fi

owner_alive() {
  kill -0 "$OWNER_PID" >/dev/null 2>&1 || return 1
  local st
  st="$(/bin/ps -p "$OWNER_PID" -o state= 2>/dev/null | tr -d '[:space:]')" || return 1
  [[ -n "$st" && "${st:0:1}" != "Z" ]]
}

# 2. Staging succeeded. Hand off $STAGE to detached swap subshell and ask active HUD to shut down.
HANDED_OFF=1
(
  trap '' HUP
  "$TARGET_APP/Contents/MacOS/AstraHUD" --shutdown >/dev/null 2>&1 || kill -TERM "$OWNER_PID" >/dev/null 2>&1 || true
  for _ in $(seq 1 120); do
    if ! owner_alive; then
      break
    fi
    sleep 0.1
  done
  if owner_alive; then
    rm -rf "$STAGE" >/dev/null 2>&1 || true
    exit 14
  fi

  rm -rf "$BACKUP"
  if ! mv "$TARGET_APP" "$BACKUP"; then
    rm -rf "$STAGE" >/dev/null 2>&1 || true
    open -n "$TARGET_APP" >/dev/null 2>&1 || nohup "$TARGET_APP/Contents/MacOS/AstraHUD" >/dev/null 2>&1 &
    exit 15
  fi
  if ! mv "$STAGE" "$TARGET_APP"; then
    mv "$BACKUP" "$TARGET_APP" >/dev/null 2>&1 || true
    open -n "$TARGET_APP" >/dev/null 2>&1 || nohup "$TARGET_APP/Contents/MacOS/AstraHUD" >/dev/null 2>&1 &
    exit 16
  fi
  rm -rf "$BACKUP" >/dev/null 2>&1 || true
  mkdir -p "$DATA_ROOT"
  printf '[General]\nPendingProbe=update\n' > "${DATA_ROOT}/install-state.ini.tmp.$$"
  mv "${DATA_ROOT}/install-state.ini.tmp.$$" "${DATA_ROOT}/install-state.ini"
  REAL_HOME="$(eval echo "~$(id -un)")"
  if [[ "${HOME:-}" == "$REAL_HOME" ]] && open -n "$TARGET_APP" >/dev/null 2>&1; then
    true
  else
    nohup "$TARGET_APP/Contents/MacOS/AstraHUD" >/dev/null 2>&1 &
  fi
) >/dev/null 2>&1 &

# Hold only while the old HUD process is still exiting so monitor_install sees a live installer.
for _ in $(seq 1 140); do
  if ! owner_alive; then
    break
  fi
  sleep 0.1
done
'''


def launch_macos_update(dmg_path: Path, *, bundle: Path | None = None) -> subprocess.Popen:
    target = bundle or current_app_bundle()
    if target is None or not target.is_dir():
        raise OSError('当前非 macOS .app 安装版，无法执行原位替换更新')
    if not os.access(target.parent, os.W_OK):
        raise PermissionError('应用所在目录无写入权限')
    root = app_data_root()
    updates_dir = root / 'updates'
    updates_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=updates_dir,
                                     prefix='apply-update-', suffix='.sh', delete=False) as handle:
        handle.write(UPDATE_SCRIPT)
        script_path = Path(handle.name)
    os.chmod(script_path, 0o700)
    return subprocess.Popen(
        ['/bin/bash', str(script_path), str(dmg_path), str(target), str(os.getpid()), str(root)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
