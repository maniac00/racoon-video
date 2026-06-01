#!/usr/bin/env python3
"""
무인문방구(너구리문방구 1호점) CCTV 이벤트 레코더
PRD v1.1 / Setup Guide v1.4 기준 구현 — Phase 1~3

파이프라인 (카메라 1대당, 8대 병렬):
  [메인스트림] → SegmentBuffer (ffmpeg -c copy 5초 세그먼트 롤링)
  [서브스트림] → MotionDetector (OpenCV 1fps 프레임 차이)
       모션 감지 → EventRecorder (pre 15s + post 30s 세그먼트 concat → .mp4 + .jpg + .json)

보안: RTSP 인증정보는 코드에 두지 않고 .env(CAM_RTSP_USER / CAM_RTSP_PASS)에서 읽음.
"""

import os
import sys
import json
import time
import glob
import shutil
import logging
import subprocess
import threading
from urllib.parse import quote
from datetime import datetime, timezone, timedelta

import cv2

# ─────────────────────────────────────────────────────────────
# 0. RTSP 인증정보 로딩 (.env → 환경변수)  — 코드에 평문 미포함
# ─────────────────────────────────────────────────────────────
def _load_dotenv():
    """python-dotenv 의존성 없이 .env를 환경변수로 로드."""
    here = os.path.dirname(os.path.abspath(__file__))
    for path in (os.path.join(here, ".env"), os.path.expanduser("~/.cctv.env")):
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))

_load_dotenv()

RTSP_USER = os.environ.get("CAM_RTSP_USER", "")
RTSP_PASS = os.environ.get("CAM_RTSP_PASS", "")
RTSP_HOST = os.environ.get("CAM_RTSP_HOST", "121.190.240.120")
RTSP_PORT = os.environ.get("CAM_RTSP_PORT", "80")

if not RTSP_USER or not RTSP_PASS:
    sys.stderr.write(
        "[FATAL] RTSP 인증정보가 없습니다. .env에 CAM_RTSP_USER / CAM_RTSP_PASS를 설정하세요.\n"
        "        예시는 .env.example 참고.\n"
    )
    sys.exit(1)

# 비밀번호에 @ : / 등 특수문자가 있어도 URL이 깨지지 않도록 인코딩 (예: @ → %40)
BASE_URL = (f"rtsp://{quote(RTSP_USER, safe='')}:{quote(RTSP_PASS, safe='')}"
            f"@{RTSP_HOST}:{RTSP_PORT}/rtsp/streaming")

KST = timezone(timedelta(hours=9))

# ─────────────────────────────────────────────────────────────
# 1. 설정 (CFG) — Setup Guide PART 10 / PRD §4.2 기준
# ─────────────────────────────────────────────────────────────
CFG = {
    # 저장 경로: 로컬 테스트는 /tmp/cctv_events, 실전은 /Volumes/camera-events
    "output_dir": "/Volumes/camera-events",
    "fallback_dir": "/tmp/cctv_events",   # NAS 마운트 해제 시 임시 보관 (데이터 유실 방지)
    "buffer_dir": "/tmp/cam_buffer",      # 세그먼트 롤링 버퍼

    # 세그먼트 / pre-post 버퍼 (PRD §4.2)
    "segment_sec": 5,
    "pre_buffer_count": 3,                # 5초 × 3 = 15초 pre-buffer
    "post_seconds": 30,                   # 마지막 모션 후 추가 녹화
    "cooldown_sec": 60,                   # 이벤트 종료 후 최소 간격
    "max_event_sec": 300,                 # 단일 이벤트 최대 길이

    # 모션 감지 (Setup Guide PART 10)
    "detect_fps": 1.0,                    # 감지 샘플링 fps (CPU 과다 시 0.5)
    "motion_threshold": 25,               # absdiff 이진화 임계값
    "min_contour_area": 800,              # 모션으로 인정할 최소 윤곽 면적(px)

    # 감시 스케줄 (PRD §5.3) — 06:00 ~ 다음날 01:00
    "schedule_enabled": True,
    "watch_start_hour": 6,                # 포함
    "watch_end_hour": 1,                  # 다음날 01:00 까지 (start>end → 자정 넘김)

    # 보관 정책 (PRD §6 개인정보 / §7 — 30일 후 자동 삭제)
    "retention_days": 30,
    "retention_check_hours": 6,           # 정리 작업 주기

    # 재연결 백오프 (PRD §5.2)
    "reconnect_backoff": [5, 10, 30, 60],

    "log_file": "/tmp/cctv_recorder.log",
}

# ─────────────────────────────────────────────────────────────
# 2. 카메라 목록 (Setup Guide PART 8) — Phase 3: 8대 동시 운영
#    채널 1~8 RTSP 연결 확인 완료. 위치 확정 시 name만 수정하면 됨.
# ─────────────────────────────────────────────────────────────
def _cam(idx, name, enabled=True):
    return {
        "id": f"cam{idx:02d}",
        "name": name,
        "channel": idx,
        "rtsp_main": f"{BASE_URL}?channel={idx}&subtype=0",
        "rtsp_sub":  f"{BASE_URL}?channel={idx}&subtype=1",
        "enabled": enabled,
    }

CAMERAS = [
    _cam(1, "1번 카메라(왼쪽 뒤)"),
    _cam(2, "2번 카메라(오른쪽 앞)"),
    _cam(3, "3번 카메라(오른쪽 중간)"),
    _cam(4, "4번 카메라(키오스크)"),
    _cam(5, "5번 카메라(오른쪽 뒤)"),
    _cam(6, "6번 카메라(왼쪽 앞)"),
    _cam(7, "7번 카메라(거리)"),
    _cam(8, "8번 카메라(왼쪽 중간)"),
]

# ─────────────────────────────────────────────────────────────
# 3. 로깅 — Setup Guide PART 7-4 형식: "HH:MM:SS [LEVEL] name: msg"
# ─────────────────────────────────────────────────────────────
def setup_logging():
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%H:%M:%S")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root.addHandler(sh)
    try:
        fh = logging.FileHandler(CFG["log_file"], encoding="utf-8")
        fh.setFormatter(fmt)
        root.addHandler(fh)
    except OSError as e:
        root.warning("로그 파일 열기 실패(%s): 콘솔만 사용", e)

# ─────────────────────────────────────────────────────────────
# 4. 공통 헬퍼
# ─────────────────────────────────────────────────────────────
def within_schedule(now=None):
    """감시 시간대(기본 06:00~다음날 01:00) 내인지."""
    if not CFG["schedule_enabled"]:
        return True
    now = now or datetime.now(KST)
    h = now.hour
    s, e = CFG["watch_start_hour"], CFG["watch_end_hour"]
    if s <= e:
        return s <= h < e
    return h >= s or h < e          # 자정을 넘기는 구간 (06 이상 또는 01 미만)


def seg_start_epoch(path):
    """seg_YYYYmmdd_HHMMSS.mp4 파일명에서 세그먼트 시작 시각(epoch, 로컬)을 파싱."""
    name = os.path.basename(path)
    try:
        stamp = name[len("seg_"):-len(".mp4")]
        return time.mktime(time.strptime(stamp, "%Y%m%d_%H%M%S"))
    except (ValueError, IndexError):
        return None


def storage_ready():
    """NAS(또는 출력 디렉터리) 사용 가능 여부 확인 (PRD 리스크: 마운트 해제)."""
    out = CFG["output_dir"]
    if os.path.isdir(out):
        return out
    log = logging.getLogger("Main")
    log.warning("출력 경로 사용 불가: %s → fallback(%s)로 저장", out, CFG["fallback_dir"])
    os.makedirs(CFG["fallback_dir"], exist_ok=True)
    return CFG["fallback_dir"]


# ─────────────────────────────────────────────────────────────
# 5. SegmentBuffer — ffmpeg -c copy 5초 세그먼트 롤링 녹화
# ─────────────────────────────────────────────────────────────
class SegmentBuffer(threading.Thread):
    def __init__(self, cam, stop_event):
        super().__init__(name=f"SegBuf-{cam['id']}", daemon=True)
        self.cam = cam
        self.stop_event = stop_event
        self.log = logging.getLogger(f"Buf[{cam['id']}]")
        self.dir = os.path.join(CFG["buffer_dir"], cam["id"])
        self.proc = None
        self._hold_since = None          # 이벤트 진행 중이면 이 시각 이후 세그먼트 보존
        self._lock = threading.Lock()
        os.makedirs(self.dir, exist_ok=True)

    def hold(self, since_epoch):
        """이벤트 시작 — since_epoch 이후 세그먼트를 청소 대상에서 제외."""
        with self._lock:
            self._hold_since = since_epoch

    def release(self):
        with self._lock:
            self._hold_since = None

    def list_segments(self):
        segs = sorted(glob.glob(os.path.join(self.dir, "seg_*.mp4")))
        return segs

    def segments_between(self, t0, t1):
        """[t0, t1] 구간을 포함하는 (완료된) 세그먼트 경로 목록."""
        seg_sec = CFG["segment_sec"]
        out = []
        for p in self.list_segments():
            st = seg_start_epoch(p)
            if st is None:
                continue
            if st + seg_sec >= t0 and st <= t1:
                out.append(p)
        return out

    def _ffmpeg_cmd(self):
        pattern = os.path.join(self.dir, "seg_%Y%m%d_%H%M%S.mp4")
        return [
            "ffmpeg", "-nostdin", "-loglevel", "error",
            "-rtsp_transport", "tcp",
            "-i", self.cam["rtsp_main"],
            "-c", "copy",
            "-f", "segment",
            "-segment_time", str(CFG["segment_sec"]),
            "-reset_timestamps", "1",
            "-strftime", "1",
            pattern,
        ]

    def _janitor(self):
        """idle 시 pre_buffer_count+1개만 유지. 이벤트 중이면 hold 시각 이후 보존."""
        with self._lock:
            hold = self._hold_since
        segs = self.list_segments()
        if hold is not None:
            keep_from = hold
            doomed = [p for p in segs if (seg_start_epoch(p) or 0) + CFG["segment_sec"] < keep_from]
        else:
            keep = CFG["pre_buffer_count"] + 1
            doomed = segs[:-keep] if len(segs) > keep else []
        for p in doomed:
            try:
                os.remove(p)
            except OSError:
                pass

    def run(self):
        backoff = CFG["reconnect_backoff"]
        attempt = 0
        while not self.stop_event.is_set():
            self.proc = subprocess.Popen(self._ffmpeg_cmd(),
                                         stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL)
            self.log.info("세그먼트 녹화 시작 (ch%d, -c copy %d초)",
                          self.cam["channel"], CFG["segment_sec"])
            attempt = 0
            # 프로세스 살아있는 동안 1초마다 janitor
            while not self.stop_event.is_set():
                if self.proc.poll() is not None:
                    break
                self._janitor()
                self.stop_event.wait(1.0)
            if self.stop_event.is_set():
                break
            # 비정상 종료 → 백오프 재연결
            wait = backoff[min(attempt, len(backoff) - 1)]
            attempt += 1
            self.log.warning("세그먼트 ffmpeg 종료 — %d초 후 재연결", wait)
            self.stop_event.wait(wait)
        self._terminate()

    def _terminate(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()


# ─────────────────────────────────────────────────────────────
# 6. MotionDetector — OpenCV GaussianBlur + absdiff (서브스트림)
# ─────────────────────────────────────────────────────────────
class MotionDetector(threading.Thread):
    def __init__(self, cam, stop_event, on_motion):
        super().__init__(name=f"Motion-{cam['id']}", daemon=True)
        self.cam = cam
        self.stop_event = stop_event
        self.on_motion = on_motion       # callback(frame_bgr) — 모션 감지 프레임 전달
        self.log = logging.getLogger(f"Motion[{cam['id']}]")
        self.status = "OFFLINE"

    def _open(self, url):
        # OpenCV(FFmpeg 백엔드)에 RTSP over TCP 강제
        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp"
        cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
        return cap if cap.isOpened() else None

    def run(self):
        backoff = CFG["reconnect_backoff"]
        attempt = 0
        use_main = False                 # 서브스트림 실패 시 메인으로 폴백
        while not self.stop_event.is_set():
            url = self.cam["rtsp_main"] if use_main else self.cam["rtsp_sub"]
            self.status = "RECONNECTING"
            cap = self._open(url)
            if cap is None:
                wait = backoff[min(attempt, len(backoff) - 1)]
                attempt += 1
                if not use_main and attempt >= 3:
                    self.log.warning("서브스트림 연결 실패 → 메인스트림으로 폴백")
                    use_main = True
                    attempt = 0
                else:
                    self.log.warning("감지 스트림 연결 실패 — %d초 후 재시도", wait)
                    self.stop_event.wait(wait)
                continue

            self.status = "ONLINE"
            attempt = 0
            self.log.info("감지 스트림 연결 성공%s", " (메인 폴백)" if use_main else "")
            self._detect_loop(cap)
            cap.release()
            if not self.stop_event.is_set():
                self.status = "RECONNECTING"
                self.log.warning("감지 스트림 끊김 — 재연결 시도")

    def _detect_loop(self, cap):
        interval = 1.0 / max(CFG["detect_fps"], 0.1)
        prev = None
        last_proc = 0.0
        while not self.stop_event.is_set():
            # 버퍼 누적 방지: 프레임을 계속 grab해서 최신 상태 유지
            if not cap.grab():
                break
            now = time.time()
            if now - last_proc < interval:
                continue
            last_proc = now
            ok, frame = cap.retrieve()
            if not ok or frame is None:
                break

            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            gray = cv2.GaussianBlur(gray, (21, 21), 0)
            if prev is None:
                prev = gray
                continue

            delta = cv2.absdiff(prev, gray)
            prev = gray
            _, thresh = cv2.threshold(delta, CFG["motion_threshold"], 255, cv2.THRESH_BINARY)
            thresh = cv2.dilate(thresh, None, iterations=2)
            contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            if any(cv2.contourArea(c) >= CFG["min_contour_area"] for c in contours):
                self.on_motion(frame)


# ─────────────────────────────────────────────────────────────
# 7. EventRecorder — pre/post 세그먼트 concat + 썸네일 + JSON
# ─────────────────────────────────────────────────────────────
class EventRecorder:
    def __init__(self, cam, buffer):
        self.cam = cam
        self.buffer = buffer
        self.log = logging.getLogger(f"Rec[{cam['id']}]")

    def finalize(self, start_epoch, last_motion_epoch, thumb_frame, stop_event):
        """이벤트 종료 처리: 세그먼트 모아 concat → .mp4 / .jpg / .json 저장."""
        pre_sec = CFG["pre_buffer_count"] * CFG["segment_sec"]
        t0 = start_epoch - pre_sec
        t1 = last_motion_epoch + CFG["post_seconds"]

        # post 구간 세그먼트가 디스크에 flush될 때까지 대기 (max_event 한도 내)
        deadline = start_epoch + CFG["max_event_sec"]
        while time.time() < min(t1, deadline) + CFG["segment_sec"] + 1:
            if stop_event.is_set():
                break
            stop_event.wait(1.0)

        segs = self.buffer.segments_between(t0, min(t1, deadline))
        if not segs:
            self.log.warning("이벤트 세그먼트 없음 — 저장 생략 (pre-buffer 미생성?)")
            return None

        # 실제 클립은 pre-buffer 세그먼트부터 시작하므로, 메타데이터/파일명을
        # 모션 구간이 아니라 "실제 저장된 파일 구간"에 맞춘다.
        clip_start_epoch = seg_start_epoch(segs[0]) or t0
        clip_start_dt = datetime.fromtimestamp(clip_start_epoch, KST)
        date_str = clip_start_dt.strftime("%Y-%m-%d")
        event_id = f"{self.cam['id']}_{clip_start_dt.strftime('%Y%m%d_%H%M%S')}"

        base = storage_ready()
        out_dir = os.path.join(base, date_str, self.cam["id"])
        os.makedirs(out_dir, exist_ok=True)
        thumb_path = os.path.join(out_dir, f"{event_id}_thumb.jpg")
        json_path = os.path.join(out_dir, f"{event_id}.json")

        # 먼저 임시 파일로 concat → 실제 길이(ffprobe)를 측정한 뒤 파일명/메타데이터 확정
        tmp_path = os.path.join(out_dir, f"{event_id}_motion.tmp.mp4")
        if not self._concat(segs, tmp_path):
            self.log.error("클립 concat 실패 — 저장 중단")
            return None

        duration = self._probe_duration(tmp_path)
        if duration is None:                                  # ffprobe 실패 시 추정값
            duration = max(0.0, min(t1, deadline) - clip_start_epoch)
        clip_end_dt = datetime.fromtimestamp(clip_start_epoch + duration, KST)

        clip_name = f"{event_id}_{clip_end_dt.strftime('%H%M%S')}_motion.mp4"
        video_path = os.path.join(out_dir, clip_name)
        os.replace(tmp_path, video_path)

        # 썸네일: 모션 감지 프레임 우선, 없으면 영상에서 추출
        if thumb_frame is not None:
            cv2.imwrite(thumb_path, thumb_frame)
        else:
            self._extract_thumb(video_path, thumb_path)

        meta = {
            "event_id": event_id,
            "camera_id": self.cam["id"],
            "camera_name": self.cam["name"],
            "event_type": "motion_detected",
            "start_time": clip_start_dt.isoformat(),          # 실제 클립 시작(=pre-buffer 시작)
            "end_time": clip_end_dt.isoformat(),              # 실제 클립 끝
            "duration_sec": round(duration),                 # 실제 파일 길이
            "motion_start_time": datetime.fromtimestamp(start_epoch, KST).isoformat(),
            "pre_buffer_sec": CFG["pre_buffer_count"] * CFG["segment_sec"],
            "video_path": video_path,
            "thumbnail": thumb_path,
        }
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)

        size_mb = os.path.getsize(video_path) / (1024 * 1024)
        self.log.info("✅ 클립 저장: %s (%.1f MB, %.1f초)", clip_name, size_mb, duration)
        return video_path

    def _probe_duration(self, path):
        """ffprobe로 실제 클립 길이(초)를 측정. 실패 시 None."""
        cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration",
               "-of", "default=noprint_wrappers=1:nokey=1", path]
        try:
            out = subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip()
            return float(out)
        except (subprocess.CalledProcessError, ValueError):
            return None

    def _concat(self, segs, out_path):
        list_path = out_path + ".concat.txt"
        with open(list_path, "w", encoding="utf-8") as f:
            for p in segs:
                f.write(f"file '{p}'\n")
        cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y",
               "-f", "concat", "-safe", "0", "-i", list_path,
               "-c", "copy", out_path]
        try:
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            ok = os.path.isfile(out_path) and os.path.getsize(out_path) > 0
        except subprocess.CalledProcessError:
            ok = False
        finally:
            try:
                os.remove(list_path)
            except OSError:
                pass
        return ok

    def _extract_thumb(self, video_path, thumb_path):
        cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y",
               "-i", video_path, "-frames:v", "1", thumb_path]
        try:
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except subprocess.CalledProcessError:
            self.log.warning("썸네일 추출 실패: %s", thumb_path)


# ─────────────────────────────────────────────────────────────
# 8. CameraWorker — 카메라 1대 전체 조율 (8개 병렬 실행)
# ─────────────────────────────────────────────────────────────
class CameraWorker(threading.Thread):
    def __init__(self, cam, stop_event):
        super().__init__(name=f"Worker-{cam['id']}", daemon=True)
        self.cam = cam
        self.stop_event = stop_event
        self.log = logging.getLogger(f"Cam[{cam['id']}]")
        self.buffer = SegmentBuffer(cam, stop_event)
        self.recorder = EventRecorder(cam, self.buffer)
        self.detector = MotionDetector(cam, stop_event, self._on_motion)
        self._lock = threading.Lock()
        self._last_motion = 0.0
        self._motion_frame = None

    def _on_motion(self, frame):
        with self._lock:
            self._last_motion = time.time()
            if self._motion_frame is None:
                self._motion_frame = frame.copy()

    def run(self):
        self.log.info("▶ 시작: %s", self.cam["name"])
        self.buffer.start()
        self.detector.start()

        event_active = False
        event_start = 0.0
        event_thumb = None
        cooldown_until = 0.0

        while not self.stop_event.is_set():
            now = time.time()
            in_schedule = within_schedule()

            with self._lock:
                last_motion = self._last_motion
                frame = self._motion_frame

            if not event_active:
                fresh = (now - last_motion) <= 2.0
                if fresh and in_schedule and now >= cooldown_until:
                    event_active = True
                    event_start = last_motion
                    event_thumb = frame
                    pre_sec = CFG["pre_buffer_count"] * CFG["segment_sec"]
                    self.buffer.hold(event_start - pre_sec)
                    self.log.info("🔴 모션 감지! 이벤트 시작 (pre-buffer %d개 보존)",
                                  CFG["pre_buffer_count"])
            else:
                ended = (now - last_motion) > CFG["post_seconds"]
                too_long = (now - event_start) > CFG["max_event_sec"]
                if ended or too_long:
                    if too_long:
                        self.log.info("⚪ 최대 길이 도달 — 이벤트 종료")
                    else:
                        self.log.info("⚪ 모션 종료 — 클립 저장 중")
                    self.recorder.finalize(event_start, last_motion, event_thumb, self.stop_event)
                    self.buffer.release()
                    with self._lock:
                        self._motion_frame = None
                    event_active = False
                    event_thumb = None
                    cooldown_until = time.time() + CFG["cooldown_sec"]
                    self.log.info("쿨다운 %d초 시작", CFG["cooldown_sec"])

            self.stop_event.wait(0.5)

        self.log.info("■ 종료: %s", self.cam["name"])


# ─────────────────────────────────────────────────────────────
# 8b. RetentionJanitor — 보관기간(30일) 초과 이벤트 자동 삭제
#     PRD §6 개인정보(영상 보관기간 제한) / §7 저장용량 관리
# ─────────────────────────────────────────────────────────────
class RetentionJanitor(threading.Thread):
    def __init__(self, stop_event):
        super().__init__(name="Retention", daemon=True)
        self.stop_event = stop_event
        self.log = logging.getLogger("Retention")

    def _sweep(self):
        days = CFG["retention_days"]
        if not days or days <= 0:
            return
        base = storage_ready()
        cutoff = (datetime.now(KST) - timedelta(days=days)).date()
        removed = 0
        for entry in sorted(glob.glob(os.path.join(base, "*"))):
            if not os.path.isdir(entry):
                continue
            name = os.path.basename(entry)
            try:
                folder_date = datetime.strptime(name, "%Y-%m-%d").date()
            except ValueError:
                continue                       # YYYY-MM-DD 형식이 아닌 폴더는 건너뜀
            if folder_date < cutoff:
                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
                self.log.info("보관기간(%d일) 초과 삭제: %s", days, name)
        if removed:
            self.log.info("정리 완료 — %d개 날짜 폴더 삭제", removed)

    def run(self):
        self.log.info("보관 정리 시작 (%d일 보관, %d시간 주기)",
                      CFG["retention_days"], CFG["retention_check_hours"])
        while not self.stop_event.is_set():
            try:
                self._sweep()
            except OSError as e:
                self.log.warning("정리 중 오류: %s", e)
            self.stop_event.wait(CFG["retention_check_hours"] * 3600)


# ─────────────────────────────────────────────────────────────
# 9. main
# ─────────────────────────────────────────────────────────────
def main():
    setup_logging()
    log = logging.getLogger("Main")
    log.info("무인문방구 CCTV 이벤트 레코더 v0.1")

    os.makedirs(CFG["buffer_dir"], exist_ok=True)
    base = storage_ready()
    log.info("저장 경로: %s", base)
    log.info("감시 스케줄: %s",
             "비활성(24시간)" if not CFG["schedule_enabled"]
             else f'{CFG["watch_start_hour"]:02d}:00 ~ 다음날 {CFG["watch_end_hour"]:02d}:00')

    enabled = [c for c in CAMERAS if c["enabled"]]
    if not enabled:
        log.error("활성화된 카메라가 없습니다. CAMERAS의 enabled를 확인하세요.")
        return
    log.info("활성 카메라 %d대: %s", len(enabled), ", ".join(c["id"] for c in enabled))

    log.info("보관 정책: %d일 후 자동 삭제", CFG["retention_days"])

    stop_event = threading.Event()
    workers = [CameraWorker(c, stop_event) for c in enabled]
    for w in workers:
        w.start()

    retention = RetentionJanitor(stop_event)
    retention.start()

    try:
        while not stop_event.is_set():
            time.sleep(1)
    except KeyboardInterrupt:
        log.info("종료 신호 수신 — 정리 중...")
        stop_event.set()

    for w in workers:
        w.join(timeout=10)
    retention.join(timeout=5)
    log.info("모든 워커 종료 완료")


if __name__ == "__main__":
    main()
