# 무인문방구 CCTV 이벤트 레코더 설치 가이드

> MacBook Air 2020 (Intel) + Synology DS218+ + Tailscale VPN

| 항목 | 내용 |
|---|---|
| 버전 | v1.4 |
| 작성일 | 2026-05-25 |
| 대상 OS | macOS (Intel) |

---

## 사전 준비 체크리스트

- [ ] MacBook Air 2020 (Intel i5 / RAM 8GB / macOS)
- [ ] DS218+ HDD 4TB × 2 설치, DSM 초기 설정 완료
- [ ] 카메라 8대 설치, NVR 정상 동작 확인
- [x] RTSP 테스트 완료 — ffmpeg channel=1 접속·저장 확인
- [x] 공인 IP 121.190.240.120:80 RTSP 접근 가능
- [ ] Tailscale 계정 생성 (tailscale.com)
- [ ] 맥북 전원 설정 — 잠자기 비활성화 (PART 4 참고)
- [ ] 원격 접속 설정 — SSH + 화면 공유 (PART 5 참고)

---

## PART 1. Synology DS218+ 설정

### 1-1. 스토리지 풀 및 볼륨 생성

DSM 로그인 → Storage Manager → Storage Pool → 만들기

| 설정 항목 | 권장값 | 이유 |
|---|---|---|
| RAID 유형 | SHR 또는 RAID 1 | 디스크 1개 고장 시 데이터 보호 |
| 파일시스템 | Btrfs | 스냅샷·데이터 체크섬 지원 |
| 유효 용량 | 약 4 TB | 4TB × 2 RAID1 기준 |

### 1-2. 공유 폴더 생성

**① DSM → 제어판 → 공유 폴더 → 만들기**
```
폴더 이름: camera-events
볼륨 위치: 위에서 만든 볼륨 선택
```

**② DSM → 제어판 → 파일 서비스 → SMB → 활성화**
```
SMB 서비스 켜기 체크
최소 SMB 버전: SMB2 이상 (보안)
```

**③ 공유 폴더 권한 설정**
```
공유 폴더 → camera-events → 편집 → 권한
맥북 접속 계정에 읽기/쓰기 권한 부여
```

### 1-3. DS218+에 Tailscale 설치

**① 패키지 센터 → Tailscale 검색 설치**

패키지 센터에 없으면 Community 소스 추가:
```
패키지 센터 → 설정 → 패키지 소스 → 추가
URL: https://packages.synocommunity.com/
```

**② Tailscale 실행 및 로그인**
```
DSM → Tailscale 패키지 실행
인증 URL 클릭 → tailscale.com 계정으로 로그인
DS218+에 Tailscale IP (100.x.x.x) 할당 확인
```

> DSM → Tailscale → 상태에서 "Connected" 및 IP 확인

---

## PART 2. 맥북에어 — Tailscale 설정

**① Tailscale 설치**
```bash
# 방법 A: 앱 다운로드
open https://tailscale.com/download

# 방법 B: Homebrew
brew install tailscale
```

**② DS218+와 같은 계정으로 로그인**
```
메뉴바 Tailscale 아이콘 → Sign In
```

**③ 두 장치 연결 확인**
```bash
tailscale status

# 출력 예시
# 100.100.1.10  my-macbook-air  ...
# 100.100.1.20  DS218Plus       ...
```

**④ NAS ping 확인**
```bash
ping 100.100.1.20   # DS218+ Tailscale IP
# 응답이 오면 VPN 연결 성공
```

---

## PART 3. 맥북에서 NAS 마운트

### Finder로 마운트 (권장)

```
Finder → 이동 → 서버에 연결 (Cmd+K)
smb://100.100.1.20/camera-events   ← DS218+ Tailscale IP
```

DS218+ 계정 입력 후 연결 → `/Volumes/camera-events`에 마운트됨

### 터미널로 마운트 (자동화용)

```bash
mkdir -p /Volumes/camera-events
mount_smbfs //계정명:비밀번호@100.100.1.20/camera-events /Volumes/camera-events
```

### 마운트 확인

```bash
df -h | grep camera-events
ls /Volumes/camera-events/
```

> **주의**: 맥북 재부팅 시 마운트가 해제됩니다. 자동 마운트는 PART 7 참고.

---

## PART 4. 맥북에어 — 전원 설정 (필수)

기본 설정으로는 일정 시간 후 잠자기 모드로 진입해 ffmpeg이 중단됩니다. 무인문방구는 19시간 연속 운영이 필요하므로 반드시 설정하세요.

### 4-1. 터미널에서 설정 (권장)

```bash
# 전원 연결 시 잠자기 완전 비활성화
sudo pmset -c sleep 0          # 컴퓨터 잠자기: 끄기
sudo pmset -c disksleep 0      # 디스크 잠자기: 끄기
sudo pmset -c displaysleep 30  # 화면은 30분 후 꺼짐 (전력 절약)

# 정전 후 자동 전원 켜기
sudo pmset -a autorestart 1

# 설정 확인
pmset -g
```

### 4-2. 시스템 설정 GUI에서 확인

```
시스템 설정 → 배터리 → 전원 어댑터
  → 컴퓨터 잠자기: 끄기 (Never)
  → 하드 디스크를 가능한 한 빨리 재우기: 끄기
  → 네트워크 접근 시 깨우기: 켜기
```

### 4-3. 추가 주의사항

| 항목 | 내용 |
|---|---|
| 전원 어댑터 | 항상 연결 — 배터리로만 쓰면 macOS가 강제 절전 개입 |
| 뚜껑 | 열어둘 것 — 뚜껑 닫으면 외부 모니터 없이는 잠자기 진입 |
| 자동 로그인 | 시스템 설정 → 사용자 및 그룹 → 자동 로그인 활성화 (정전 복구 시 필요) |

> **자동 로그인 설정 이유**: 정전 후 맥북이 재부팅될 때 로그인 없이 바로 launchd가 recorder.py를 실행할 수 있도록 하기 위함.

---

## PART 5. 집에서 원격 접속 설정

Tailscale이 설치되어 있으면 별도 포트포워딩 없이 집에서 바로 접속할 수 있습니다.

### 5-1. SSH — 터미널 원격 제어

**① 맥북에서 SSH 서버 활성화**

```
시스템 설정 → 일반 → 공유 → 원격 로그인 → 켜기
```

**② 집에서 접속**

```bash
ssh 본인계정@100.100.1.10   # 맥북 Tailscale IP
```

**③ 자주 쓰는 원격 명령어**

```bash
# 레코더 로그 실시간 확인
tail -f /tmp/cctv_recorder.log

# 레코더 프로세스 확인
pgrep -fl recorder.py

# 오늘 저장된 클립 목록
ls -lh /Volumes/camera-events/$(date +%Y-%m-%d)/

# 레코더 재시작
launchctl stop com.cctv.recorder && launchctl start com.cctv.recorder

# CPU·메모리 현황
top -l 1 | head -20
```

### 5-1-1. SSH 접속 안 될 때 (Connection refused)

`ssh: connect to host ... port 22: Connection refused` 에러가 나면 아래 순서로 확인합니다.

**원인 1 (가장 흔함): 원격 로그인이 꺼져 있음**

문방구 맥북에서 직접:
```
시스템 설정 → 일반 → 공유 → 원격 로그인 → 켜기
```

켜지면 화면에 `ssh 계정@IP` 형식으로 접속 주소가 표시됩니다.

**원인 2: SSH 서버가 실제로 뜨지 않음**

맥북 로컬 터미널에서 확인:
```bash
# sshd 프로세스 확인
sudo launchctl list | grep ssh
# com.openssh.sshd 가 나와야 정상

# 포트 22 리스닝 확인
sudo lsof -i :22
# sshd  LISTEN 상태면 정상
```

**원인 3: Tailscale IP가 바뀜**

Tailscale IP는 재연결 시 바뀌지 않지만, 혹시 모르니 확인:
```bash
# 문방구 맥북에서
tailscale ip

# 집에서 Tailscale 앱 → 장치 목록에서도 확인
```

---

### 5-2. 화면 공유 — macOS GUI 원격 제어

**① 맥북에서 화면 공유 활성화**

```
시스템 설정 → 일반 → 공유 → 화면 공유 → 켜기
```

**② 집에서 접속 (방법 A — Finder)**

```
Finder → 이동 → 서버에 연결 (Cmd+K)
vnc://100.100.1.10   ← 맥북 Tailscale IP 입력
```

**③ 집에서 접속 (방법 B — 터미널)**

```bash
open vnc://100.100.1.10
```

### 5-3. HDMI 더미 플러그 (필수 액세서리)

맥북 뚜껑을 닫아두면 화면 공유 접속 시 **검은 화면이나 비정상 해상도**로 보일 수 있습니다.

**HDMI 더미 플러그(Dummy Plug)** 를 꽂아두면 맥북이 외부 모니터가 연결된 것으로 인식해 정상 해상도로 화면 공유가 됩니다.

| 항목 | 내용 |
|---|---|
| 제품명 | HDMI Dummy Plug / 헤드리스 고스트 어댑터 |
| 가격 | 3,000~5,000원 (쿠팡, 알리익스프레스) |
| 연결 위치 | 맥북 USB-C → HDMI 어댑터 → 더미 플러그 |
| 효과 | 뚜껑 닫힌 상태에서도 정상 해상도 화면 공유 |

> 맥북에어는 USB-C 포트만 있으므로 **USB-C to HDMI 어댑터**가 별도로 필요합니다.

---

## PART 6. 맥북에어 — Python 환경 설치

**① Homebrew 설치 (없는 경우)**
```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```

**② ffmpeg 설치**
```bash
brew install ffmpeg
ffmpeg -version   # 설치 확인
```

**③ Python 가상환경 및 라이브러리**
```bash
python3 -m venv ~/cctv_venv
source ~/cctv_venv/bin/activate

pip install opencv-python-headless

# 확인
python3 -c "import cv2; print(cv2.__version__)"
```

**④ recorder.py 배치**
```bash
cp recorder.py ~/recorder.py
```

---

## PART 7. 레코더 실행 및 동작 확인

### 7-1. 서브스트림 접속 확인

메인스트림은 이미 확인됨. 서브스트림(감지용) 먼저 확인:

```bash
ffmpeg -rtsp_transport tcp \
  -i "rtsp://[ID]:[PW]@121.190.240.120:80/rtsp/streaming?channel=1&subtype=1" \
  -t 5 -c copy /tmp/test_sub.mp4
```

> 서브스트림이 없으면 `recorder.py`의 `rtsp_sub`를 `rtsp_main`과 동일하게 설정. 코드가 자동 처리함.

### 7-2. 로컬 테스트 (NAS 없이 먼저)

**① `recorder.py` 상단 `CFG`에서 임시 변경**
```python
"output_dir": "/tmp/cctv_events",
```

**② 실행**
```bash
source ~/cctv_venv/bin/activate
python3 ~/recorder.py
```

**③ 동작 확인 (다른 터미널)**
```bash
# 실시간 로그
tail -f /tmp/cctv_recorder.log

# 저장된 파일 확인
ls -lh /tmp/cctv_events/
```

### 7-3. NAS 저장 실전 실행

로컬 테스트 성공 후 `output_dir`을 NAS 경로로 변경:

```python
"output_dir": "/Volumes/camera-events",
```

```bash
ls /Volumes/camera-events/   # 마운트 먼저 확인
python3 ~/recorder.py
```

### 7-4. 정상 동작 시 예상 로그

```
10:15:00 [INFO] Main: 무인문방구 CCTV 이벤트 레코더 v0.1
10:15:00 [INFO] Cam[cam01]: ▶ 시작: 1번 카메라
10:15:00 [INFO] Buf[cam01]: 세그먼트 녹화 시작: seg_000000.mp4
10:15:15 [INFO] Motion[cam01]: 감지 스트림 연결 성공
10:20:33 [INFO] Motion[cam01]: 🔴 모션 감지!
10:20:33 [INFO] Rec[cam01]: pre-buffer 3개 복사
10:21:15 [INFO] Motion[cam01]: ⚪ 모션 종료
10:21:45 [INFO] Rec[cam01]: ✅ 클립 저장: cam01_20260523_102033_102145_motion.mp4 (8.3 MB)
10:21:45 [INFO] Rec[cam01]: 쿨다운 60초 시작
```

---

## PART 8. 8대 카메라로 확장

`recorder.py` 상단 `CAMERAS` 리스트에 cam02~cam08 추가:

```python
BASE_URL = "rtsp://[ID]:[PW]@121.190.240.120:80/rtsp/streaming"

CAMERAS = [
    {"id": "cam01", "name": "1번 카메라(계산대)", "channel": 1,
     "rtsp_main": f"{BASE_URL}?channel=1&subtype=0",
     "rtsp_sub":  f"{BASE_URL}?channel=1&subtype=1", "enabled": True},

    {"id": "cam02", "name": "2번 카메라(입구)", "channel": 2,
     "rtsp_main": f"{BASE_URL}?channel=2&subtype=0",
     "rtsp_sub":  f"{BASE_URL}?channel=2&subtype=1", "enabled": True},

    # cam03 ~ cam08 동일하게 추가
]
```

### 8대 동시 실행 시 예상 부하

| 항목 | 1대 | 8대 |
|---|---|---|
| ffmpeg 프로세스 | 1개 | 8개 |
| OpenCV 쓰레드 | 1개 | 8개 |
| 예상 CPU | ~5% | ~35% |
| 예상 RAM | ~300 MB | ~1.5 GB |
| 임시 버퍼 디스크 | ~15 MB | ~120 MB |

---

## PART 9. 맥북 부팅 시 자동 시작

### 9-1. launchd plist 생성

```bash
nano ~/Library/LaunchAgents/com.cctv.recorder.plist
```

아래 내용 붙여넣기 (`본인계정`을 실제 macOS 계정명으로 변경):

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.cctv.recorder</string>
    <key>ProgramArguments</key>
    <array>
        <string>/Users/본인계정/cctv_venv/bin/python3</string>
        <string>/Users/본인계정/recorder.py</string>
    </array>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>StandardOutPath</key>
    <string>/tmp/cctv_stdout.log</string>
    <key>StandardErrorPath</key>
    <string>/tmp/cctv_stderr.log</string>
</dict>
</plist>
```

### 9-2. 등록 및 관리

```bash
# 등록 (자동 시작 활성화)
launchctl load ~/Library/LaunchAgents/com.cctv.recorder.plist

# 상태 확인
launchctl list | grep cctv

# 중지
launchctl unload ~/Library/LaunchAgents/com.cctv.recorder.plist

# 재시작
launchctl stop com.cctv.recorder && launchctl start com.cctv.recorder
```

> **주의**: 자동 시작 전에 NAS 자동 마운트도 함께 설정해야 합니다.  
> Tailscale이 먼저 연결된 후 마운트가 되도록 `StartInterval`을 30초 정도 주는 것도 방법입니다.

---

## PART 10. 모션 감지 민감도 조정

`recorder.py`의 `CFG` 값으로 조정:

| 증상 | 원인 | 조정 |
|---|---|---|
| 클립이 너무 많이 저장됨 (오탐) | 빛 변화·그림자 감지 | `motion_threshold`: 25 → 35, `min_contour_area`: 800 → 1500 |
| 클립이 거의 안 저장됨 (미탐) | 임계값 너무 높음 | `motion_threshold`: 25 → 15, `min_contour_area`: 800 → 400 |
| 이벤트가 너무 짧음 | post_seconds 부족 | `post_seconds`: 30 → 60 |
| 같은 사람인데 이벤트 분리됨 | cooldown 부족 | `cooldown_sec`: 60 → 120 |

---

## PART 11. 문제 해결

| 증상 | 확인 사항 | 해결 방법 |
|---|---|---|
| `Connection refused` (SSH) | 원격 로그인 활성화 여부 | 시스템 설정 → 공유 → 원격 로그인 켜기 |
| SSH 포트 22 안 열림 | `sudo lsof -i :22` 확인 | sshd 미실행 시 원격 로그인 재토글 |
| Tailscale IP로 ping 안 됨 | `tailscale status` 확인 | Tailscale 재연결, `tailscale ip`로 IP 재확인 |
| RTSP 연결 안 됨 | ffmpeg 테스트 명령 실행 | `-rtsp_transport tcp` 옵션 사용, NVR 포트포워딩 확인 |
| NAS 저장 안 됨 | `/Volumes/camera-events` 존재 확인 | NAS 마운트 재시도, SMB 서비스 확인 |
| 모션이 전혀 안 잡힘 | OpenCV 스트림 연결 로그 확인 | `rtsp_sub`를 `rtsp_main`으로 변경, `min_contour_area` 낮추기 |
| CPU 사용률 과다 | 8채널 동시, OpenCV 디코딩 부하 | `detect_fps`를 0.5로 낮추기, 서브스트림 사용 확인 |
| 클립 파일이 비어있음 | ffmpeg concat 실패, 세그먼트 손상 | 로그 확인, `/tmp/cam_buffer` 초기화 |

### 유용한 명령어

```bash
# 실시간 로그
tail -f /tmp/cctv_recorder.log

# 오늘 저장된 클립 목록
ls -lh /Volumes/camera-events/$(date +%Y-%m-%d)/

# CPU·메모리 확인
top -pid $(pgrep -f recorder.py)

# NAS 마운트 상태
df -h | grep camera-events

# 임시 버퍼 정리 (문제 발생 시)
rm -rf /tmp/cam_buffer/*
```
