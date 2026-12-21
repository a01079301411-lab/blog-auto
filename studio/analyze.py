"""영상 분석: 원본 정보, 화면 배치(세로/가로 맞춤), 컷 전환, 정지 화면, 흔들림, 얼굴, 소리 크기."""
from __future__ import annotations

import base64
import io
import os
import subprocess
import tempfile

import numpy as np

from shortform import media
from .config import rules
from .model import Crop, Project, Source, Word

SCAN_FPS = 4
SCAN_W = 480


# ------------------------------------------------------------ 원본 정보와 형식

def probe_source(path: str, start: float) -> Source:
    info = media.probe(path)
    w, h = media.display_size(path)
    ch = 0
    for st in info["streams"]:
        if st.get("codec_type") == "audio":
            ch = int(st.get("channels") or 2)
            break
    return Source(path=os.path.abspath(path), start=start, duration=media.video_duration(path),
                  width=w, height=h, fps=media.fps_value(path), channels=ch)


def decide_format(sources: list[Source], wanted: str) -> str:
    if wanted in ("short", "long"):
        return wanted
    total = sum(s.duration for s in sources)
    vertical = sources[0].height > sources[0].width
    if vertical:
        return "short"
    return "short" if total <= rules()["format"]["short_max_seconds"] else "long"


def frame_size(fmt: str) -> tuple[int, int]:
    f = rules()["format"][fmt]
    return f["width"], f["height"]


# ------------------------------------------------------------ 화면 배치

def fill_scale(src: Source, W: int, H: int) -> float:
    """원본이 출력 화면을 빈틈없이 채우는 배율 (방향이 다르면 화면 높이에 맞춰 자른다).
    세로 원본을 가로 롱폼에 넣을 때만 화면 안에 맞춘다 (양옆 여백)."""
    if src.height > src.width and W > H:
        return H / src.height
    return max(W / src.width, H / src.height)


def _clamp_pos(p: float, scaled: float, out: float) -> float:
    if scaled <= out:
        return out / 2
    return min(max(p, out - scaled / 2), scaled / 2)


def base_position(src: Source, W: int, H: int) -> tuple[float, float, float]:
    """(배율, 위치 x, 위치 y): 프리미어 '모션'의 비율·위치와 같은 뜻 (위치는 원본 가운데가 놓이는 출력 좌표)."""
    k = src.base_scale
    sw, sh = src.width * k, src.height * k
    px = W / 2 - (src.base_cx - 0.5) * sw
    py = H / 2 - (src.base_cy - 0.5) * sh
    return k, _clamp_pos(px, sw, W), _clamp_pos(py, sh, H)


def crop_position(src: Source, crop: Crop, W: int, H: int) -> tuple[float, float, float]:
    """크롭(고정 확대) 구간의 (배율, 위치 x, 위치 y). 가장자리에 검은 여백이 생기지 않게 맞춘다."""
    k, px, py = base_position(src, W, H)
    s = crop.scale
    k2 = k * s
    px2 = W / 2 - s * (crop.cx - px)
    py2 = H / 2 - s * (crop.cy - py)
    return k2, _clamp_pos(px2, src.width * k2, W), _clamp_pos(py2, src.height * k2, H)


def framing_filter(src: Source, k: float, px: float, py: float, W: int, H: int) -> str:
    """같은 배치를 FFmpeg 필터로 (미리보기 영상·AI에게 보여 줄 사진용)."""
    sw = max(2, round(src.width * k / 2) * 2)
    sh = max(2, round(src.height * k / 2) * 2)
    cw, ch = min(W, sw), min(H, sh)
    # 출력 왼쪽 끝(0)이 확대한 원본의 sw/2 - px 지점
    x0 = max(0, min(sw - cw, round(sw / 2 - px))) if sw >= W else 0
    y0 = max(0, min(sh - ch, round(sh / 2 - py))) if sh >= H else 0
    return (f"scale={sw}:{sh}:flags=bicubic,crop={cw}:{ch}:{x0}:{y0},"
            f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black,setsar=1")


# ------------------------------------------------------------ 화면 훑기

def _scan_frames(src: Source, a: float = 0.0, b: float | None = None):
    """a~b초 구간을 초당 SCAN_FPS장으로 읽는다. (시각은 a부터 센다)"""
    dh = max(2, round(src.height * SCAN_W / src.width / 2) * 2)
    seek = ["-ss", f"{a:.3f}"] if a > 0 else []
    span = ["-t", f"{b - a:.3f}"] if b is not None else []
    proc = subprocess.Popen(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", *seek, *span, "-i", src.path,
         "-vf", f"fps={SCAN_FPS},scale={SCAN_W}:{dh}:flags=fast_bilinear", "-an", "-sn",
         "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
        stdout=subprocess.PIPE, creationflags=media.NO_WINDOW)
    size = SCAN_W * dh * 3
    i = 0
    try:
        while True:
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            yield a + i / SCAN_FPS, np.frombuffer(buf, np.uint8).reshape(dh, SCAN_W, 3)
            i += 1
    finally:
        proc.stdout.close()
        proc.wait()


def scan(src: Source) -> dict:
    """컷 전환·움직임·얼굴을 찾는다. 시간은 원본 기준.

    긴 영상은 몇 조각으로 나눠 동시에 읽는다 (30분 1080p60 기준 몇 배 빨라짐)."""
    n = 1
    if src.duration > 120:
        n = max(1, min(6, (os.cpu_count() or 2) // 2, int(src.duration // 60)))
    edges = [round(src.duration * k / n * SCAN_FPS) / SCAN_FPS for k in range(n + 1)]
    if n == 1:
        parts = [_scan_part(src, 0.0, None)]
    else:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=n) as ex:
            parts = list(ex.map(lambda k: _scan_part(src, edges[k], edges[k + 1] if k + 1 < n else None), range(n)))
    times, diffs, corrs, faces = [], [], [], []
    for pt in parts:
        for t, d, c, f in zip(*pt):
            if times and t <= times[-1] + 1e-6:
                continue  # 조각 경계에서 겹친 장면
            times.append(t)
            diffs.append(d)
            corrs.append(c)
            faces.append(f)
    cuts = []
    for i in range(1, len(times)):
        around = diffs[max(1, i - 4):i] + diffs[i + 1:i + 5]
        base = float(np.median(around)) if around else 0.0
        if corrs[i] < 0.6 or (diffs[i] > 28 and diffs[i] > base * 2.2):
            if not cuts or times[i] - cuts[-1] > 0.6:
                cuts.append(times[i] - 0.5 / SCAN_FPS)
    return {"times": times, "diffs": diffs, "faces": faces, "cuts": cuts}


def _scan_part(src: Source, a: float, b: float | None):
    os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")
    import cv2
    from shortform import face

    detector = None
    times, diffs, corrs, faces = [], [], [], []
    prev_g = prev_h = None
    # 조각의 첫 장면도 앞 장면과 비교할 수 있게 한 장 앞에서부터 읽는다
    lead = 1.0 / SCAN_FPS if a > 0 else 0.0
    for i, (t, frame) in enumerate(_scan_frames(src, a - lead, b)):
        g = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (48, 27)).astype(np.float32)
        hsv = cv2.cvtColor(cv2.resize(frame, (64, 36)), cv2.COLOR_BGR2HSV)
        hist = cv2.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256])
        cv2.normalize(hist, hist)
        diffs.append(0.0 if prev_g is None else float(np.abs(g - prev_g).mean()))
        corrs.append(1.0 if prev_h is None else float(cv2.compareHist(prev_h, hist, cv2.HISTCMP_CORREL)))
        prev_g, prev_h = g, hist
        times.append(t)
        fs = []
        if i % 2 == 0:
            try:
                if detector is None:
                    detector = cv2.FaceDetectorYN.create(face.model_path(), "", (frame.shape[1], frame.shape[0]),
                                                         score_threshold=0.6)
                _, found = detector.detect(frame)
                H, W = frame.shape[:2]
                for f in found if found is not None else []:
                    fs.append((float((f[0] + f[2] / 2) / W), float((f[1] + f[3] / 2) / H),
                               float(f[2] / W), float(f[3] / H)))
            except Exception:
                detector = detector or False
        faces.append(fs)
    if lead:  # 비교용으로 읽은 앞 장면은 뺀다
        times, diffs, corrs, faces = times[1:], diffs[1:], corrs[1:], faces[1:]
    return times, diffs, corrs, faces


def dominant_face_x(scan_data: dict) -> float:
    xs = [max(fs, key=lambda f: f[2] * f[3])[0] for fs in scan_data["faces"] if fs]
    return float(np.median(xs)) if xs else 0.5


def static_spans(scan_data: dict, offset: float, min_len: float) -> list[tuple[float, float]]:
    """화면이 거의 안 바뀌는 구간 (같은 화면이 오래 이어짐)."""
    out, s = [], None
    t_list, d = scan_data["times"], scan_data["diffs"]
    for t, v in zip(t_list, d):
        still = v < 2.2
        if still and s is None:
            s = t
        elif not still and s is not None:
            if t - s >= min_len:
                out.append((s + offset, t + offset))
            s = None
    if s is not None and t_list and t_list[-1] - s >= min_len:
        out.append((s + offset, t_list[-1] + offset))
    return out


def shakiness(scan_data: dict, offset: float, a: float, b: float) -> float:
    vals = [v for t, v in zip(scan_data["times"], scan_data["diffs"]) if a <= t + offset <= b]
    return float(np.median(vals)) if vals else 0.0


def faces_near(scan_data: dict, offset: float, t: float) -> list[tuple[float, float, float, float]]:
    best, bd = [], 9e9
    for tt, fs in zip(scan_data["times"], scan_data["faces"]):
        if fs and abs(tt + offset - t) < bd:
            best, bd = fs, abs(tt + offset - t)
    return best if bd < 1.0 else []


# ------------------------------------------------------------ 소리

def audio_mono(path: str, sr: int = 16000) -> np.ndarray:
    try:
        out = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", path, "-vn",
                              "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
                             capture_output=True, creationflags=media.NO_WINDOW).stdout
    except OSError:
        return np.zeros(0, np.float32)
    return np.frombuffer(out, np.float32)


def word_loudness(words: list[Word], audio: np.ndarray, offset: float, sr: int = 16000) -> None:
    for w in words:
        a = int(max(0.0, w.start - offset) * sr)
        b = int(max(0.0, w.end - offset) * sr)
        seg = audio[a:max(b, a + 1)]
        rms = float(np.sqrt(np.mean(seg ** 2))) if len(seg) else 0.0
        w.db = round(20 * np.log10(max(rms, 1e-6)), 1)


def silences(audio: np.ndarray, offset: float, min_len: float, sr: int = 16000,
             floor_db: float = -40.0) -> list[tuple[float, float]]:
    if not len(audio):
        return []
    hop = sr // 20
    n = len(audio) // hop
    frames = audio[:n * hop].reshape(n, hop)
    db = 20 * np.log10(np.maximum(np.sqrt((frames ** 2).mean(axis=1)), 1e-6))
    quiet = db < floor_db
    out, s = [], None
    for i, q in enumerate(quiet):
        if q and s is None:
            s = i
        elif not q and s is not None:
            if (i - s) * hop / sr >= min_len:
                out.append((s * hop / sr + offset, i * hop / sr + offset))
            s = None
    if s is not None and (n - s) * hop / sr >= min_len:
        out.append((s * hop / sr + offset, n * hop / sr + offset))
    return out


# ------------------------------------------------------------ AI에게 보여 줄 장면 사진

def frame_jpeg(project: Project, t: float, width: int = 360) -> str | None:
    """타임라인 t초의 화면을 출력 배치 그대로 찍은 JPEG(base64)."""
    i, src = project.source_at(t)
    W, H = project.width, project.height
    k, px, py = base_position(src, W, H)
    vf = framing_filter(src, k, px, py, W, H) + f",scale={width}:-2"
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "f.jpg")
        try:
            media.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                       "-ss", f"{max(0.0, t - src.start):.3f}", "-i", src.path,
                       "-frames:v", "1", "-vf", vf, "-q:v", "5", out])
            with open(out, "rb") as f:
                data = f.read()
        except (RuntimeError, OSError):
            return None
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(data)).convert("RGB")
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=70)
        data = buf.getvalue()
    except Exception:
        pass
    return base64.b64encode(data).decode()
