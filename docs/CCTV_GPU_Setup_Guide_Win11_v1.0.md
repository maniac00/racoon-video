# 무인문방구 CCTV — GPU 서버(YOLO 사람 감지) 설치 가이드

> Phase 4 — GTX 1080Ti / Windows 11 GPU 서버에서 YOLO 사람 감지, 이벤트 큐 처리

| 항목 | 내용 |
|---|---|
| 버전 | v1.0 |
| 작성일 | 2026-06-01 |
| 대상 OS | Windows 11 (x64) |
| GPU | NVIDIA GeForce GTX 1080Ti (11GB, Pascal sm_61) |
| 모델 | YOLO11n (또는 YOLOv8n) — COCO class 0(person) |

---

## 0. 이 서버의 역할 — 파이프라인에서의 위치

기존 시스템(Phase 1~3)은 **MacBook Air**가 모션 이벤트 클립을 만들어 NAS에 저장한다.
Phase 4의 GPU 서버는 그 결과물을 **후처리(post-processing)** 하는 별도 워커다.

```
[MacBook Air] recorder.py
   모션 감지 → 이벤트 클립(.mp4) + 썸네일(.jpg) + 메타데이터(.json)
        │  SMB
        ▼
[DS218+ NAS]  /camera-events/YYYY-MM-DD/camXX/   ← 이벤트 큐
        │  SMB (Tailscale)
        ▼
[GPU PC / Win11] yolo_worker.py
   ① 미처리 이벤트(.json) 폴링
   ② 해당 클립에서 프레임 샘플링 → YOLO 사람 감지
   ③ 결과를 같은 .json에 태깅 (person_detected 등)
   ④ (선택) 사람 없는 이벤트는 별도 표시 → 짧은 보관/삭제
```

### 핵심 설계 원칙

- **느슨한 결합**: Mac과 GPU PC는 코드를 공유하지 않는다. 둘 사이의 계약은 **NAS에 쌓이는 이벤트 JSON 스키마**뿐이다. 따라서 `recorder.py`는 수정하지 않는다.
- **큐 = NAS 폴더**: 별도 메시지 브로커 없이, "아직 `ai_processed`가 없는 JSON"을 처리 대기열로 본다. GPU PC가 꺼져 있어도 이벤트는 NAS에 그대로 쌓이고, 켜지면 밀린 것부터 처리한다.
- **멱등성**: 처리 완료 시 JSON에 `ai_processed: true`를 기록해 재처리를 막는다.

### GPU 서버가 JSON에 추가하는 필드

| 필드 | 예시 | 의미 |
|---|---|---|
| `ai_processed` | `true` | 분석 완료 표시(멱등성) |
| `ai_model` | `"yolo11n"` | 사용 모델 |
| `ai_processed_at` | `"2026-06-01T22:10:33+09:00"` | 분석 시각 |
| `person_detected` | `true` | 사람 감지 여부 |
| `person_count_max` | `2` | 한 프레임 최대 인원 |
| `person_confidence` | `0.91` | 최고 신뢰도 |

---

## 1. 사전 준비 체크리스트

- [ ] Windows 11 (x64), GTX 1080Ti 장착, 전원 안정
- [ ] 인터넷 연결 (드라이버·패키지 다운로드)
- [ ] Tailscale 계정 (Mac/NAS와 **동일 계정** — PRD VPN 망)
- [ ] NAS(DS218+)의 `camera-events` 공유폴더 접근 계정
      → 접속 정보는 저장소의 `secret.md` / `.env` 참조 (이 문서엔 평문 미기재)
- [ ] (권장) Windows 11 **Pro** — 원격 데스크톱 호스트 기능. Home이면 RDP 호스트 불가, Tailscale SSH/VNC로 대체

---

## PART 1. Windows 11 기본 설정 (무인 운영)

무인문방구는 19시간 연속 운영이므로 절전·로그아웃으로 워커가 멈추면 안 된다.

### 1-1. 절전/최대 절전 비활성화 (관리자 PowerShell)

```powershell
# 화면/대기/디스크 절전 끄기 (AC 전원 기준)
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
powercfg /change disk-timeout-ac 0
powercfg /change monitor-timeout-ac 30   # 모니터만 30분 후 off (전력 절약)

# 최대 절전 모드 자체 비활성화
powercfg /hibernate off

# 설정 확인
powercfg /query SCHEME_CURRENT
```

### 1-2. 자동 로그인 (정전 복구 시 워커 자동 실행 위해)

`Win+R` → `netplwiz` → 사용자 선택 → "사용자 이름과 암호를 입력해야…" 체크 해제 → 암호 입력
> 작업 스케줄러를 "로그온 시"로 등록하므로 정전 후 재부팅 → 자동 로그인 → 워커 자동 시작.

### 1-3. 정전 후 자동 부팅

BIOS/UEFI에서 **"AC Power Recovery / Restore on AC Power Loss" → On(Last State)** 설정.

---

## PART 2. NVIDIA 드라이버 설치 및 GPU 확인

1. [nvidia.com/Download](https://www.nvidia.com/Download/index.aspx) 에서 **GTX 1080Ti / Windows 11 64-bit** Game Ready 또는 Studio 드라이버 설치 후 재부팅.
2. 드라이버 확인 (PowerShell):

```powershell
nvidia-smi
```

```
출력 예시:
+-----------------------------------------------------------------------------+
| NVIDIA-SMI 5xx.xx   Driver Version: 5xx.xx   CUDA Version: 12.x             |
|   0  NVIDIA GeForce GTX 1080 Ti   ...   11264MiB                            |
+-----------------------------------------------------------------------------+
```

> `nvidia-smi`의 "CUDA Version"은 드라이버가 지원하는 최대 버전 표시일 뿐, 별도 CUDA Toolkit 설치는 **필요 없다**. PyTorch 휠에 CUDA 런타임이 포함되어 있다.

---

## PART 3. Python + PyTorch(CUDA) + Ultralytics 설치

### 3-1. Python 설치

[python.org](https://www.python.org/downloads/windows/) 에서 **Python 3.11 (x64)** 설치.
설치 시 **"Add python.exe to PATH"** 체크. (3.10~3.12 권장)

### 3-2. 가상환경 + PyTorch(CUDA) 설치

```powershell
cd %USERPROFILE%
python -m venv yolo_venv
yolo_venv\Scripts\activate

python -m pip install --upgrade pip

# CUDA 빌드 PyTorch (CPU 휠 아님!)  — cu121 권장
pip install torch torchvision --index-url https://download.pytorch.org/whl/cu121

# YOLO
pip install ultralytics
```

### 3-3. GPU 인식 검증 (필수)

```powershell
python -c "import torch; print('cuda:', torch.cuda.is_available()); print(torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'NO GPU')"
```

```
기대 출력:
cuda: True
NVIDIA GeForce GTX 1080 Ti
```

> **`cuda: False`가 나오면** CPU 휠이 설치된 것이다. `pip uninstall torch torchvision` 후 3-2의 `--index-url` 명령으로 재설치.
>
> **1080Ti는 Pascal(sm_61)** 이다. 향후 PyTorch가 Pascal 지원을 중단하면 위 검증에서 경고/실패가 날 수 있다. 그 경우 Pascal을 지원하는 버전으로 고정:
> `pip install "torch==2.3.1" "torchvision==0.18.1" --index-url https://download.pytorch.org/whl/cu121`

### 3-4. YOLO 모델 다운로드 확인

```powershell
yolo predict model=yolo11n.pt source=https://ultralytics.com/images/bus.jpg
```
`runs\detect\predict\` 에 사람 박스가 그려진 결과가 나오면 정상. (최초 1회 모델 자동 다운로드)

---

## PART 4. Tailscale + NAS 네트워크 드라이브 연결

### 4-1. Tailscale 설치 및 로그인

[tailscale.com/download/windows](https://tailscale.com/download/windows) 설치 → **Mac/NAS와 동일 계정**으로 로그인.

```powershell
tailscale status          # DS218Plus, my-macbook-air 가 보이면 OK
tailscale ip              # 이 PC의 100.x 주소
ping 100.102.10.48        # NAS Tailscale IP (secret.md 참조) 응답 확인
```

### 4-2. NAS를 네트워크 드라이브로 연결 (Z:)

비밀번호는 `secret.md`의 NAS 계정 사용. PowerShell에서:

```powershell
# 계정/비번은 secret.md 참조 — 아래는 형식 예시
net use Z: \\100.102.10.48\camera-events /user:nas-admin * /persistent:yes
```
`*` 를 쓰면 비밀번호를 안전하게 대화식으로 입력한다(명령 기록에 평문 미저장).

```powershell
dir Z:\                   # 날짜 폴더가 보이면 마운트 성공
```

> 부팅 시 자동 연결되도록 `/persistent:yes` 사용. 단, Tailscale가 먼저 떠야 하므로 워커 스크립트(PART 5)가 시작 시 `Z:` 접근 가능 여부를 재확인하고 재마운트한다.

---

## PART 5. YOLO 워커 스크립트 (`yolo_worker.py`)

NAS 이벤트 큐를 폴링하며 미처리 이벤트에 사람 감지를 수행한다.
아래 내용을 `%USERPROFILE%\yolo_worker.py` 로 저장.

```python
#!/usr/bin/env python3
"""
무인문방구 CCTV — GPU 사람 감지 워커 (Phase 4)
NAS 이벤트 큐(camera-events)를 폴링 → 미처리 이벤트 클립에 YOLO 사람 감지 → JSON 태깅.
recorder.py(Mac)와는 NAS의 JSON 스키마로만 결합한다.
"""
import os, sys, json, time, logging
from datetime import datetime, timezone, timedelta
import cv2
from ultralytics import YOLO

KST = timezone(timedelta(hours=9))

CFG = {
    "events_root": r"Z:\\",          # NAS 마운트 루트 (PART 4)
    "model": "yolo11n.pt",           # 또는 yolov8n.pt
    "person_class": 0,               # COCO: person
    "conf": 0.4,                     # 신뢰도 임계값
    "sample_fps": 2.0,               # 클립에서 초당 분석 프레임 수
    "poll_sec": 10,                  # 큐 폴링 주기
    "device": 0,                     # GPU 0
    "log_file": os.path.expanduser("~/yolo_worker.log"),
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout),
              logging.FileHandler(CFG["log_file"], encoding="utf-8")],
)
log = logging.getLogger("yolo")


def find_pending(root):
    """ai_processed가 없는 이벤트 JSON 경로들을 오래된 순으로 반환."""
    pending = []
    for dirpath, _, files in os.walk(root):
        for fn in files:
            if fn.endswith(".json"):
                p = os.path.join(dirpath, fn)
                try:
                    with open(p, encoding="utf-8") as f:
                        meta = json.load(f)
                except (OSError, json.JSONDecodeError):
                    continue
                if not meta.get("ai_processed"):
                    pending.append((p, meta))
    pending.sort(key=lambda x: x[0])
    return pending


def detect_person(model, clip_path):
    """클립을 sample_fps로 샘플링하며 사람 감지. (감지여부, 최대인원, 최고신뢰도)."""
    cap = cv2.VideoCapture(clip_path)
    if not cap.isOpened():
        return None
    src_fps = cap.get(cv2.CAP_PROP_FPS) or 15.0
    step = max(1, int(round(src_fps / CFG["sample_fps"])))
    idx, found, max_cnt, best = 0, False, 0, 0.0
    while True:
        ok = cap.grab()
        if not ok:
            break
        if idx % step == 0:
            ok, frame = cap.retrieve()
            if ok and frame is not None:
                r = model.predict(frame, classes=[CFG["person_class"]],
                                  conf=CFG["conf"], device=CFG["device"], verbose=False)[0]
                n = len(r.boxes)
                if n > 0:
                    found = True
                    max_cnt = max(max_cnt, n)
                    best = max(best, float(r.boxes.conf.max()))
        idx += 1
    cap.release()
    return found, max_cnt, best


def process(model, json_path, meta):
    clip = os.path.join(os.path.dirname(json_path), os.path.basename(meta.get("video_path", "")))
    if not os.path.isfile(clip):
        log.warning("클립 없음: %s", clip)
        meta.update(ai_processed=True, ai_error="clip_missing")
    else:
        res = detect_person(model, clip)
        if res is None:
            log.warning("클립 열기 실패: %s", clip)
            return
        found, cnt, conf = res
        meta.update(
            ai_processed=True, ai_model=CFG["model"].replace(".pt", ""),
            ai_processed_at=datetime.now(KST).isoformat(),
            person_detected=found, person_count_max=cnt,
            person_confidence=round(conf, 3),
        )
        log.info("%s → %s", meta.get("event_id"),
                 f"사람 {cnt}명(conf {conf:.2f})" if found else "사람 없음")
    tmp = json_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    os.replace(tmp, json_path)


def main():
    log.info("YOLO 워커 시작 — 모델 %s", CFG["model"])
    model = YOLO(CFG["model"])
    while True:
        try:
            if not os.path.isdir(CFG["events_root"]):
                log.warning("NAS 루트 접근 불가: %s — 대기", CFG["events_root"])
            else:
                pending = find_pending(CFG["events_root"])
                if pending:
                    log.info("대기 이벤트 %d건", len(pending))
                for jp, meta in pending:
                    process(model, jp, meta)
        except Exception as e:                       # noqa: 워커는 죽지 않고 계속
            log.exception("처리 오류: %s", e)
        time.sleep(CFG["poll_sec"])


if __name__ == "__main__":
    main()
```

### 의존 라이브러리

```powershell
yolo_venv\Scripts\activate
pip install opencv-python    # ultralytics가 대부분 끌어오지만 명시 설치 권장
```

---

## PART 6. 실행 및 동작 확인

```powershell
%USERPROFILE%\yolo_venv\Scripts\activate
python %USERPROFILE%\yolo_worker.py
```

```
기대 로그:
22:10:01 [INFO] YOLO 워커 시작 — 모델 yolo11n.pt
22:10:12 [INFO] 대기 이벤트 3건
22:10:14 [INFO] cam04_20260601_221000 → 사람 1명(conf 0.91)
22:10:15 [INFO] cam07_20260601_220930 → 사람 없음
```

확인:
- `Z:\YYYY-MM-DD\camXX\*.json` 을 열어 `person_detected`, `ai_processed` 필드가 추가됐는지
- `nvidia-smi` 로 python 프로세스가 GPU를 점유하는지 (GPU-Util > 0)

---

## PART 7. 자동 시작 (작업 스케줄러)

`run_yolo.bat` 작성 (`%USERPROFILE%\run_yolo.bat`):

```bat
@echo off
call "%USERPROFILE%\yolo_venv\Scripts\activate.bat"
python "%USERPROFILE%\yolo_worker.py"
```

작업 스케줄러 등록 (관리자 PowerShell):

```powershell
$action  = New-ScheduledTaskAction -Execute "$env:USERPROFILE\run_yolo.bat"
$trigger = New-ScheduledTaskTrigger -AtLogOn
$set     = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable
Register-ScheduledTask -TaskName "CCTV-YOLO-Worker" -Action $action -Trigger $trigger -Settings $set -RunLevel Highest
```

- `-AtLogOn` + 자동 로그인(PART 1-2) → 정전 복구 시 자동 실행
- `-RestartCount/Interval` → 크래시 시 자동 재시작 (Mac launchd의 KeepAlive에 해당)
- 상태 확인: `Get-ScheduledTask -TaskName CCTV-YOLO-Worker`

---

## PART 8. 원격 접속 (집에서 관리)

Tailscale 설치만 되어 있으면 포트포워딩 없이 접속 가능.

| 방식 | 조건 | 접속 |
|---|---|---|
| 원격 데스크톱(RDP) | Win11 **Pro** | 설정 → 시스템 → 원격 데스크톱 켜기 → 집에서 `mstsc` → `100.x(GPU PC IP)` |
| Tailscale SSH | 모든 에디션 | `tailscale up --ssh` 후 `ssh user@100.x` |

```powershell
# 자주 쓰는 원격 명령
Get-Content $env:USERPROFILE\yolo_worker.log -Tail 30 -Wait   # 실시간 로그
nvidia-smi                                                    # GPU 현황
Get-ScheduledTask CCTV-YOLO-Worker | Get-ScheduledTaskInfo    # 워커 상태
```

---

## PART 9. 성능 튜닝

| 증상 | 조정 |
|---|---|
| 처리가 밀림(대기 이벤트 누적) | `sample_fps` 낮추기(2.0 → 1.0), `yolo11n`→그대로 유지(가장 빠름) |
| 사람 미탐(놓침) | `conf` 낮추기(0.4 → 0.25), `sample_fps` 높이기 |
| 오탐(사람 아닌 것) | `conf` 높이기(0.4 → 0.6) |
| 더 높은 정확도 필요 | 모델 업그레이드 `yolo11n`→`yolo11s`/`yolo11m` (1080Ti 11GB로 충분) |
| GPU 미사용(CPU로 도는 듯) | PART 3-3 재검증, `device=0` 확인 |

> 1080Ti는 yolo11n 기준 프레임당 수 ms 수준이라, 무인문방구 이벤트량(일 800회 × 클립당 수십 프레임)은 단일 GPU로 충분히 실시간 처리된다.

---

## PART 10. 문제 해결

| 증상 | 확인 | 해결 |
|---|---|---|
| `torch.cuda.is_available()` False | CPU 휠 설치됨 | PART 3-2 `--index-url cu121` 재설치 |
| `Z:` 접근 불가 | `tailscale status`, `ping NAS` | Tailscale 재로그인, `net use` 재연결 |
| 워커가 같은 이벤트 반복 처리 | JSON에 `ai_processed` 미기록 | NAS 쓰기 권한 확인(계정 R/W) |
| 부팅 후 워커 안 뜸 | 자동 로그인 / 스케줄러 | PART 1-2, PART 7 재확인 |
| GPU 온도/쓰로틀링 | `nvidia-smi -l 2` | 케이스 환기, 팬 커브 조정 |

---

## (향후) Phase 5 연계

`person_detected: true` 이벤트만 골라:
- **Telegram 알림** 전송 (사람 감지 시에만 → 오탐 알림 최소화)
- **웹 대시보드** 필터링 (사람 이벤트 우선 노출)
- 사람 없는 이벤트는 보관기간 단축(예: 7일) → NAS 용량 추가 절감

이때도 결합점은 **NAS의 JSON 스키마**다. 본 GPU 워커가 채운 필드를 Phase 5 구성요소가 읽기만 하면 된다.
