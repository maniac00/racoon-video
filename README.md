# racoon-video

너구리문방구 1호점 비디오 모니터링 — 무인문방구 CCTV 이벤트 레코딩 시스템

8대 IP 카메라 RTSP 스트림을 실시간 감시하여, **움직임이 감지된 구간만** 이벤트 클립(.mp4)
+ 썸네일(.jpg) + 메타데이터(.json)로 NAS에 자동 저장한다. (전체 녹화는 기존 NVR이 담당)

## 문서

- [docs/CCTV_PRD_v1.1.md](docs/CCTV_PRD_v1.1.md) — 제품 요구사항
- [docs/CCTV_Setup_Guide_v1.4.md](docs/CCTV_Setup_Guide_v1.4.md) — 설치 가이드 (NAS / Tailscale / 맥북 전원·원격접속)
- [docs/CCTV_GPU_Setup_Guide_Win11_v1.0.md](docs/CCTV_GPU_Setup_Guide_Win11_v1.0.md) — Phase 4 GPU 서버(GTX 1080Ti / Win11) YOLO 사람 감지 설치 가이드
- [docs/장기점_카메라_위치.md](docs/장기점_카메라_위치.md) — 장기점 카메라 8대 설치 위치

## 구성

| 파일 | 역할 |
|---|---|
| `recorder.py` | 메인 레코더 — SegmentBuffer / MotionDetector / EventRecorder / CameraWorker |
| `.env.example` | RTSP·NAS 접속정보 템플릿 (`.env`로 복사해 사용, `.env`는 git 제외) |
| `deploy/run_recorder.sh` | 부팅 실행 래퍼 — NAS 자동 마운트 후 recorder.py 실행 |
| `deploy/com.cctv.recorder.plist` | launchd 자동 시작 정의 (KeepAlive) |

> 접속 비밀번호가 담긴 `secret.md`, RTSP 인증정보 `.env`는 `.gitignore`로 커밋에서 제외된다.

## 빠른 시작 (문방구 MacBook Air)

```bash
# 1) 의존성 (Setup Guide PART 6)
brew install ffmpeg
python3 -m venv ~/cctv_venv && source ~/cctv_venv/bin/activate
pip install opencv-python-headless

# 2) RTSP 인증정보 설정 (코드에 비밀번호를 넣지 않음 — PRD §6 보안)
cp .env.example .env        # CAM_RTSP_USER / CAM_RTSP_PASS 채우기

# 3) 로컬 테스트: recorder.py의 CFG["output_dir"]를 "/tmp/cctv_events"로 바꾼 뒤 실행
python3 recorder.py

# 4) NAS 마운트 후 실전: output_dir를 "/Volumes/camera-events"로 (기본값)
tail -f /tmp/cctv_recorder.log
```

## 무인 운영 배포 (Phase 3 — 8대 / launchd 자동 시작)

카메라 8대(`CAMERAS`)는 모두 활성 상태이며 채널 1~8 RTSP 연결을 확인했다.
무인 19시간 운영은 부팅 자동 시작 + NAS 자동 마운트가 필요하다.

```bash
# 저장소를 문방구 맥북 계정 홈에 배치 (plist 기본 경로: /Users/jeonhagyu/racoon-video)
# .env 에 NAS_PASS 까지 채운 뒤:

cp deploy/com.cctv.recorder.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.cctv.recorder.plist   # 자동 시작 등록
launchctl list | grep cctv                                      # 등록 확인
tail -f /tmp/cctv_recorder.log                                  # 동작 로그
```

`run_recorder.sh` 가 Tailscale로 NAS 연결을 기다린 뒤 SMB를 마운트하고 레코더를 실행한다.
NAS 마운트 실패 시에도 `recorder.py` 가 fallback 경로(`/tmp/cctv_events`)에 저장해 영상은 유실되지 않는다.

> 저장소를 다른 경로에 두면 `deploy/com.cctv.recorder.plist` 의 스크립트 경로만 수정.
> 모션 민감도 조정·원격 접속은 Setup Guide PART 10~11 참고.
