# 무인문방구 CCTV 이벤트 레코딩 시스템 PRD v1.1

| 항목 | 내용 |
|---|---|
| 버전 | v1.1 |
| 작성일 | 2026-05-23 |
| 상태 | 확정 |

---

## 1. 프로젝트 개요

8대 IP 카메라의 RTSP 스트림을 실시간으로 감시하여, 움직임이 감지된 경우에만 해당 구간의 영상을 자동 저장하는 이벤트 레코딩 시스템을 구축한다.

기존 NVR에 전체 원본이 저장되므로 본 시스템은 전체 녹화를 대체하지 않고 다음 역할을 수행한다.

- 움직임(모션) 자동 감지 — AI 없이 OpenCV 프레임 차이 방식
- 감지 구간 전후 영상을 이벤트 클립(.mp4)으로 자동 저장
- 이벤트 메타데이터(JSON) 및 썸네일(.jpg) 생성
- 향후 확장: AI 분석, Telegram 알림, 웹 대시보드

### 비목표 (초기 버전 제외)

- NVR 녹화본 자동 다운로드
- AI 기반 사람 감지 (Phase 4 이후)
- 얼굴 인식 / 신원 식별
- 24시간 전체 영상 별도 녹화
- 완전 실시간 관제 시스템

---

## 2. 확정된 시스템 환경

### 2.1 하드웨어 구성

| 구성 요소 | 사양 | 역할 | 비고 |
|---|---|---|---|
| 캡처 PC | MacBook Air 2020 Intel i5 / RAM 8GB / SSD 256GB / macOS | RTSP 수신, 모션 감지, 이벤트 조율 | AI 분석 없음 → 충분한 사양 |
| 스토리지 | Synology DS218+ / HDD 4TB × 2 (RAID1) / 유효 4TB | 이벤트 클립·썸네일·JSON 영구 보관, SMB 파일 서버 | 30일 클립 ≈ 240GB 예상 |
| 카메라 | Camplus CCTV × 8대 / RTSP over TCP | 영상 소스 | 공인 IP, 포트 80 |
| VPN | Tailscale Mesh VPN | MacBook ↔ DS218+ 보안 연결 | 포트포워딩 불필요 |

### 2.2 네트워크 구성

```
카메라 8대 → 공유기 → 공인 IP 121.190.240.120:80 (RTSP)
                                ↓
                MacBook Air  (Tailscale 100.x.x.x)
                                ↓  이벤트 클립 저장 (SMB)
                DS218+ NAS   (Tailscale 100.x.x.x)
```

- 맥북과 NAS는 같은 무인문방구 내 설치
- Tailscale VPN으로 외부에서도 관리 가능

### 2.3 확정된 RTSP URL 형식

```
메인스트림: rtsp://[ID]:[PW]@121.190.240.120:80/rtsp/streaming?channel=N&subtype=0
서브스트림: rtsp://[ID]:[PW]@121.190.240.120:80/rtsp/streaming?channel=N&subtype=1
```

ffmpeg `-c copy` 방식으로 접속 및 저장 동작 확인 완료.

---

## 3. 시스템 아키텍처

### 3.1 전체 파이프라인

```
[카메라 RTSP 스트림]
        │  TCP
        ▼
[SegmentBuffer]
  ffmpeg -c copy로 5초 세그먼트 연속 녹화
  최근 3개(15초)만 디스크에 유지 → pre-buffer
        │
        ├──────────────────────────────────────────┐
        ▼                                          ▼
[MotionDetector]                         계속 세그먼트 갱신
  OpenCV 1fps 프레임 차이 분석
  모션 감지 시 콜백 호출
        │ 감지
        ▼
[EventRecorder]
  ① pre-buffer 세그먼트 복사  (감지 전 15초)
  ② ffmpeg 실시간 녹화 시작   (post 구간)
  ③ 모션 종료 후 30초 추가 녹화
  ④ ffmpeg concat → 최종 .mp4 합치기
  ⑤ 썸네일(.jpg) + 메타데이터(.json) 저장
        │
        ▼
[DS218+ NAS]
  /camera-events/YYYY-MM-DD/camXX/
```

카메라 8대는 동일한 파이프라인을 병렬로 실행한다.

### 3.2 컴포넌트 역할

| 컴포넌트 | 기술 | 역할 |
|---|---|---|
| SegmentBuffer | ffmpeg -c copy + Python subprocess | 5초 세그먼트 롤링 녹화, pre-buffer 유지 |
| MotionDetector | OpenCV GaussianBlur + absdiff | 1fps 프레임 차이 분석, 모션 감지/종료 판단 |
| EventRecorder | ffmpeg concat + Python subprocess | 이벤트 클립 조립, 파일명·JSON 생성 |
| CameraWorker | Python threading | 카메라 1대 전체 조율, 8개 인스턴스 병렬 실행 |

---

## 4. 구현 방식 결정사항

### 4.1 모션 감지 방식 — Phase 1~2

**결정: AI(YOLO) 없이 OpenCV 프레임 차이 방식 사용**

| 항목 | OpenCV 프레임 차이 (Phase 1~2) | YOLO AI 감지 (Phase 4+) |
|---|---|---|
| 감지 대상 | 모든 움직임 | 사람 특정 |
| CPU 부하 | 매우 낮음 (~5%) | 높음 (GPU 필수) |
| 실행 환경 | MacBook Air 가능 | GTX 1080Ti PC 필요 |
| 오탐 가능성 | 그림자·빛 변화 | 낮음 |

### 4.2 pre-buffer 설정값

| 설정 | 값 | 설명 |
|---|---|---|
| segment_sec | 5초 | 세그먼트 단위 |
| pre_buffer_count | 3개 | 유지 세그먼트 수 → 15초 pre-buffer |
| post_seconds | 30초 | 마지막 모션 후 추가 녹화 |
| cooldown_sec | 60초 | 이벤트 종료 후 최소 간격 |
| max_event_sec | 300초 | 단일 이벤트 최대 길이 |

### 4.3 저장 경로 구조

```
/Volumes/camera-events/              ← NAS SMB 마운트
  2026-05-23/
    cam01/
      cam01_20260523_101510_101550_motion.mp4   ← 이벤트 클립
      cam01_20260523_101510_thumb.jpg            ← 썸네일
      cam01_20260523_101510.json                 ← 메타데이터
```

### 4.4 이벤트 메타데이터 JSON

```json
{
  "event_id": "cam01_20260523_101510",
  "camera_id": "cam01",
  "camera_name": "1번 카메라(계산대)",
  "event_type": "motion_detected",
  "start_time": "2026-05-23T10:15:10+09:00",
  "end_time": "2026-05-23T10:15:50+09:00",
  "duration_sec": 40,
  "motion_start_time": "2026-05-23T10:15:25+09:00",
  "pre_buffer_sec": 15,
  "video_path": "/Volumes/camera-events/2026-05-23/cam01/cam01_20260523_101510_101550_motion.mp4",
  "thumbnail": "/Volumes/camera-events/2026-05-23/cam01/cam01_20260523_101510_thumb.jpg"
}
```

> **필드 정의 (구현 반영):**
> - `start_time` / `end_time` / `duration_sec` 는 **실제 저장된 클립 파일 구간**(pre-buffer 포함)을 가리킨다. `duration_sec`·파일명 끝시각은 ffprobe 실측값 기준.
> - `motion_start_time` 은 모션이 처음 감지된 시각이며, `start_time`보다 `pre_buffer_sec`(기본 15초)만큼 뒤다.
> - `event_id` 는 클립 시작 시각 기준(`{camera_id}_{YYYYMMDD}_{HHMMSS}`)으로, 썸네일·JSON 파일명 접두사로도 쓰인다.

---

## 5. 기능 요구사항

### 5.1 카메라 설정

- 카메라 ID, 이름, RTSP URL(메인/서브), 채널 번호, 활성 여부를 `recorder.py` 상단 `CAMERAS` 리스트로 관리
- 메인스트림(subtype=0): 이벤트 클립 저장용 고화질
- 서브스트림(subtype=1): 모션 감지용 저화질, 없으면 메인으로 자동 폴백

### 5.2 RTSP 스트림 수신

- 8대 카메라 동시 연결 (카메라별 독립 쓰레드)
- RTSP over TCP
- 스트림 끊김 → 자동 재연결 (지수 백오프: 5 → 10 → 30 → 60초)
- 카메라 상태: ONLINE / RECONNECTING / OFFLINE

### 5.3 감시 스케줄

- 매일 06:00 ~ 다음날 01:00 (총 19시간)
- `CFG` 설정으로 변경 가능
- 감시 시간 외 녹화·감지 중단 (Phase 2에서 구현)

### 5.4 모션 감지

- OpenCV GaussianBlur + absdiff + 윤곽선 면적으로 판단
- 기본 1fps 샘플링 — CPU 부하 최소화
- `motion_threshold`, `min_contour_area`로 민감도 조정 가능
- 모션 종료 판단: 마지막 감지 후 `post_seconds` 동안 추가 감지 없음

### 5.5 이벤트 클립 저장

- 감지 전 15초(pre) + 감지 후 최소 30초(post)
- `ffmpeg -c copy` — 재인코딩 없음, CPU 최소
- 이벤트 지속 시 클립 연장, 최대 300초
- 종료 후 `ffmpeg concat`으로 단일 .mp4 합치기
- 이벤트 종료 후 cooldown 60초 — 중복 이벤트 억제

### 5.6 메타데이터 저장

- 모션 감지 시점 프레임 → 썸네일(.jpg) 저장
- 이벤트 정보 JSON 파일 생성

---

## 6. 비기능 요구사항

| 항목 | 요구사항 | 현재 환경 대응 |
|---|---|---|
| 성능 | 8채널 동시 1fps 감지 | MacBook Air Intel → CPU ~35% (충분) |
| 저장공간 | 30일 이벤트 보관 | DS218+ RAID1 4TB → 예상 사용 240GB/월 |
| 안정성 | RTSP 끊김 자동 복구, 19시간 연속 운영 | 지수 백오프 재연결, 데몬 자동 재시작 |
| 보안 | RTSP 인증 정보 코드 미포함, VPN 내부망 통신 | `.env` 또는 상수 분리, Tailscale VPN |
| 개인정보 | 영상 보관 기간 제한, 얼굴 인식 제외 | 30일 자동 삭제 예정, Phase 1~2 제외 |

---

## 7. 저장 용량 예측

| 항목 | 값 | 비고 |
|---|---|---|
| NAS 유효 용량 | 4 TB | HDD 4TB × 2, RAID1 |
| 클립 1개 용량 | 약 5~15 MB | 서브스트림 40초 기준 |
| 일일 이벤트 (가정) | 100회/카메라 × 8대 = 800회 | 무인문방구 영업 환경 |
| 일일 저장량 | 약 8 GB/일 | 800회 × 10MB 평균 |
| 30일 보관 | 약 240 GB | 4TB의 6% — 여유 충분 |

---

## 8. 구현 Phase

| Phase | 목표 | 성공 기준 | 실행 환경 |
|---|---|---|---|
| **Phase 1** (현재) | RTSP 1대 연결, 모션 감지, 썸네일 저장 | 1대 카메라에서 모션 시 클립·썸네일 생성 확인 | MacBook Air + DS218+ |
| Phase 2 | pre/post 버퍼, 이벤트 클립 저장, JSON 메타데이터 | 감지 전 15초 + 후 30초 클립 정상 저장 | MacBook Air + DS218+ |
| Phase 3 | 8대 동시 운영, 감시 스케줄, 자동 재연결 | 8대 카메라 06:00~01:00 안정적 감시 | MacBook Air + DS218+ |
| Phase 4 | YOLO AI 감지(사람 특정), GPU 서버 분리 | GPU PC에서 YOLOv8n 사람 감지, 이벤트 큐 처리 | GTX 1080Ti PC 추가 |
| Phase 5 | Telegram 알림, 웹 대시보드, 이벤트 조회 | 감지 시 알림 전송, 이벤트 목록 검색·재생 | 관리 PC 또는 DS218+ |

---

## 9. 주요 리스크

| 리스크 | 영향 | 대응 방안 |
|---|---|---|
| RTSP 스트림 끊김 | 이벤트 영상 누락 | 지수 백오프 자동 재연결, 상태 로그 기록 |
| 모션 오탐 (그림자·빛 변화) | 불필요한 클립 과다 저장 | `motion_threshold`, `min_contour_area` 조정 |
| MacBook 발열 | 19시간 연속 쓰로틀링 | 환기 확보, 외부 쿨링 패드 사용 |
| NAS 마운트 해제 | 저장 불가 | 저장 전 마운트 확인 로직, 경고 로그 출력 |
| subtype=1 미지원 | 서브스트림 접속 불가 | 메인스트림으로 자동 폴백 처리 |

---

## 10. 기술 스택

```
OS:           macOS (MacBook Air 2020 Intel)
Language:     Python 3.x
Video:        ffmpeg (-c copy, concat)
Detection:    OpenCV (absdiff, GaussianBlur)
AI (Phase 4): YOLOv8n / YOLO11n  ← GPU PC에서
Storage:      Synology DS218+ (SMB)
VPN:          Tailscale Mesh VPN
DB:           JSON 파일 (초기) → SQLite (Phase 3+)
Notification: Telegram Bot (Phase 5)
```
