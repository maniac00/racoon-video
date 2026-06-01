#!/bin/bash
# 무인문방구 CCTV 레코더 부팅 실행 래퍼 (launchd가 호출)
#   ① .env 로드  ② Tailscale/NAS 준비 대기  ③ NAS SMB 마운트  ④ recorder.py 실행
# NAS가 마운트되지 않으면 recorder.py가 fallback 경로로 저장하므로 영상은 유실되지 않음.

set -u

# 스크립트/앱 디렉터리 (deploy/ 의 부모 = 저장소 루트)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
VENV_PY="$HOME/cctv_venv/bin/python3"
LOG="/tmp/cctv_recorder.log"

log() { echo "$(date '+%H:%M:%S') [deploy] $*" | tee -a "$LOG"; }

# ── .env 로드 ────────────────────────────────────────────────
if [ -f "$APP_DIR/.env" ]; then
  set -a; . "$APP_DIR/.env"; set +a
fi

NAS_HOST="${NAS_HOST:-100.102.10.48}"
NAS_SHARE="${NAS_SHARE:-camera-events}"
NAS_USER="${NAS_USER:-nas-admin}"
NAS_PASS="${NAS_PASS:-}"
NAS_MOUNT="${NAS_MOUNT:-/Volumes/camera-events}"

urlenc() { python3 -c "import urllib.parse,sys; print(urllib.parse.quote(sys.argv[1], safe=''))" "$1"; }

# ── Tailscale 로 NAS 도달될 때까지 대기 (최대 60초) ──────────
log "Tailscale/NAS($NAS_HOST) 연결 대기..."
for i in $(seq 1 12); do
  if ping -c1 -t2 "$NAS_HOST" >/dev/null 2>&1; then log "NAS 도달 OK"; break; fi
  sleep 5
done

# ── NAS SMB 마운트 (이미 마운트돼 있으면 건너뜀) ────────────
if mount | grep -q " on $NAS_MOUNT "; then
  log "NAS 이미 마운트됨: $NAS_MOUNT"
else
  mkdir -p "$NAS_MOUNT"
  U=$(urlenc "$NAS_USER"); P=$(urlenc "$NAS_PASS")
  if mount_smbfs "//${U}:${P}@${NAS_HOST}/${NAS_SHARE}" "$NAS_MOUNT" 2>>"$LOG"; then
    log "NAS 마운트 성공: $NAS_MOUNT"
  else
    log "⚠ NAS 마운트 실패 — fallback 경로로 저장됨 (recorder.py)"
  fi
fi

# ── 레코더 실행 ──────────────────────────────────────────────
if [ ! -x "$VENV_PY" ]; then
  log "✖ venv 파이썬 없음: $VENV_PY  (가이드 PART 6으로 venv 생성 필요)"; exit 1
fi
log "recorder.py 시작 (APP_DIR=$APP_DIR)"
cd "$APP_DIR"
exec "$VENV_PY" "$APP_DIR/recorder.py"
