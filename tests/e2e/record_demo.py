"""README용 1분 소개 영상 녹화: PC 화면 → 모바일 화면 순서로 핵심 기능을 보여 준다.

실행: npm run build 후  python tests/e2e/record_demo.py  → docs/demo.webm
Supabase 요청은 모두 가짜 데이터로 답한다 (E2E 러너와 같은 방식). 실제 프로젝트가 필요 없다.
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import cv2
import numpy as np
from playwright.sync_api import sync_playwright

import qa_runner_common

PORT = qa_runner_common.free_port()
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
OUT = os.path.join(ROOT, "docs", "demo.webm")
TMP = tempfile.mkdtemp(prefix="demo-rec-")
SHOTS = "--shots" in sys.argv  # 장면별 스크린샷만 남긴다 (선택자 확인용)
NOW = datetime(2026, 10, 23, 1, 30, tzinfo=timezone.utc)  # 한국 시각 10:30
TODAY = "2026-10-23"
WORKER = {"id": 1, "name": "홍길동", "dept": "생산팀", "role": "제조"}
W, H = 1440, 900  # 출력 영상 크기
PC_VIEW = {"width": 1152, "height": 720}  # PC 화면은 이 크기로 띄워 W×H로 키운다 (글자가 읽히게)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def schedule(start_h):
    """NOW 기준 start_h시간 뒤에 공정1이 시작하는 로트의 공정1~5 일정."""
    out, t = {}, NOW + timedelta(hours=start_h)
    for key, dur, gap in [("A", 8, 1), ("B", 9, 2), ("C", 6, 1), ("D", 10, 2), ("E", 4, 0)]:
        out[key] = {"start": iso(t), "end": iso(t + timedelta(hours=dur))}
        t += timedelta(hours=dur + gap)
    return out


BATCHES = [
    {"lotNumber": "LOT-2610-01", "manualZone": "stage4-1", "size": 8000, "schedule": schedule(-27)},
    {"lotNumber": "LOT-2610-02", "manualZone": "stage4-2", "size": 8000, "schedule": schedule(-25)},
    {"lotNumber": "LOT-2610-03", "manualZone": "stage3-1", "size": 7850, "schedule": schedule(-19)},
    {"lotNumber": "LOT-2610-04", "manualZone": "stage3-2", "size": 7850, "schedule": schedule(-15)},
    {"lotNumber": "LOT-2610-05", "manualZone": "stage1-1", "size": 8000, "schedule": schedule(-2)},
    {"lotNumber": "LOT-2610-06", "manualZone": "stage1-2", "size": 8000, "schedule": schedule(-1)},
    {"lotNumber": "LOT-2610-07", "manualZone": "stage1-wait", "size": 8000, "schedule": schedule(7)},
    {"lotNumber": "LOT-2610-08", "manualZone": "stage5-wait", "size": 7850, "schedule": schedule(-36)},
    {"lotNumber": "LOT-2609-21", "manualZone": "semi-storage-pre", "size": 7850, "schedule": {}},
    {"lotNumber": "LOT-2609-22", "manualZone": "semi-storage-post", "size": 8000, "schedule": {},
     "quantities": {"B": 7980, "losses": {"inspection": 12, "packaging": 5}}},
    {"lotNumber": "LOT-2609-18", "manualZone": "inspection", "size": 8000, "schedule": {}},
    {"lotNumber": "LOT-2609-15", "manualZone": "packaging", "size": 8000, "schedule": {}},
    {"lotNumber": "LOT-2609-12", "manualZone": "logistics", "size": 7850, "schedule": {}},
]
for b in BATCHES:
    b["manualMovedAt"] = iso(NOW - timedelta(hours=1))

TODOS = [
    {"id": i, "record_type": "TODO", "target_date": TODAY, "target_time": t, "worker_name": w, "role_key": r,
     "title": title, "lot_id": lot, "process_code": pc, "rule_id": f"R{i}", "task_key": f"k{i}", "generated_at": iso(NOW)}
    for i, (t, w, r, title, lot, pc) in enumerate([
        ("08:30", "홍길동", "p1_a", "공정1 원료 계량 및 투입", "LOT-2610-05", "A"),
        ("09:00", "김철수", "p1_b", "공정1 설비 점검", "LOT-2610-06", "A"),
        ("10:00", "이영희", "p4_a", "공정4 진행 상태 확인", "LOT-2610-01", "D"),
        ("13:00", "홍길동", "p1_a", "공정1 중간 시료 채취", "LOT-2610-05", "A"),
        ("14:00", "박사원", "fd_1", "공정3 완료품 이동 및 수량 확인", "LOT-2610-03", "C"),
        ("16:30", "홍길동", "p2_a", "공정2 용기 소독", "LOT-2610-07", "B"),
        ("17:00", "김철수", "p4_b", "공정4 종료 및 세척", "LOT-2610-02", "D"),
    ], 1)
]
JOBS = [
    {"id": 1, "start_code": "230900", "end_code": "231030", "setting_type": "예시 품목 A", "duration_minutes": 90, "status": "done"},
    {"id": 2, "start_code": "231100", "end_code": "231145", "setting_type": "예시 품목 C", "duration_minutes": 45, "status": "running"},
    {"id": 3, "start_code": "231400", "end_code": "231530", "setting_type": "예시 품목 A", "duration_minutes": 90, "status": "scheduled"},
]
TEMPLATES = [{"id": 1, "name": "예시 품목 A", "duration_minutes": 90, "notify_worker_ids": []},
             {"id": 2, "name": "예시 품목 C", "duration_minutes": 45, "notify_worker_ids": []}]
WORKERS = [{"id": 1, "name": "홍길동"}, {"id": 2, "name": "김철수"}, {"id": 3, "name": "이영희"}, {"id": 4, "name": "박사원"}]


def handle(route):
    req, url = route.request, route.request.url
    if url.startswith(f"http://127.0.0.1:{PORT}/"):
        return route.continue_()
    if req.method != "GET":
        return route.fulfill(status=200, content_type="application/json", body="{}")  # 쓰기는 버린다
    j = lambda data: route.fulfill(status=200, content_type="application/json", body=json.dumps(data, ensure_ascii=False))
    if "todo_schedules" in url:
        return j([] if "HOLIDAY" in url else TODOS)
    if "equipment_templates" in url:
        return j(TEMPLATES)
    if "equipment_jobs" in url:
        return j(JOBS)
    if "/rest/v1/workers" in url:
        return j(WORKERS)
    if "process_managers" in url:
        return j({"p1_a": "홍길동", "p1_b": "김철수", "p4_a": "이영희", "fill": "박사원"})
    if "batches" in url:
        return j({"id": "current_batches", "data": BATCHES})
    return qa_runner_common.fallback(route)


CAPTION_JS = """(t) => {
  let el = document.getElementById('__demo_cap');
  if (!el) {
    el = document.createElement('div'); el.id = '__demo_cap';
    el.style.cssText = 'position:fixed;left:50%;bottom:BOTTOMpx;transform:translateX(-50%);z-index:2147483647;'
      + 'background:rgba(15,23,42,.88);color:#fff;font:600 SIZEpx/1.35 "Malgun Gothic",sans-serif;padding:12px 22px;'
      + 'border-radius:12px;box-shadow:0 6px 24px rgba(0,0,0,.3);pointer-events:none;width:max-content;max-width:88vw;text-align:center;transition:opacity .25s';
  }
  // 열린 <dialog>는 최상위 층에 그려지므로 자막을 그 안에 넣어야 보인다
  (Array.from(document.querySelectorAll('dialog[open]')).pop() || document.body).appendChild(el);
  el.textContent = t; el.style.opacity = t ? 1 : 0;
}"""


class Shot:
    def __init__(self, page, prefix, size, bottom):
        self.page, self.prefix, self.n = page, prefix, 0
        self.js = CAPTION_JS.replace("SIZE", str(size)).replace("BOTTOM", str(bottom))

    def cap(self, text):
        self.page.evaluate(self.js, text)

    def hold(self, ms):
        if SHOTS:
            self.n += 1
            self.page.screenshot(path=os.path.join(TMP, f"{self.prefix}{self.n:02d}.png"))
            ms = 300
        self.page.wait_for_timeout(ms)


def open_ctx(browser, name, **kw):
    ctx = browser.new_context(timezone_id="Asia/Seoul", locale="ko-KR",
                              record_video_dir=None if SHOTS else os.path.join(TMP, name),
                              record_video_size=kw.get("viewport"), **kw)
    page = ctx.new_page()
    page.clock.install(time=iso(NOW))
    page.route("**/*", handle)
    qa_runner_common.block_realtime(page)
    page.add_init_script(qa_runner_common.login_js(WORKER)
                         + f"localStorage.setItem('APP_BATCH_RECORDS', {json.dumps(json.dumps(BATCHES, ensure_ascii=False))});")
    return ctx, page


def pc_scenes(browser):
    ctx, p = open_ctx(browser, "pc", viewport=PC_VIEW)
    p.goto(f"http://127.0.0.1:{PORT}/index.html?qa=true", wait_until="networkidle")
    s = Shot(p, "pc", 22, 28)
    s.cap("공정실 평면도 위에 배치 위치와 진행률을 실시간 표시"); s.hold(6000)
    s.cap("상단 요약: 진행 중 · 곧 종료 · 대기 · 보관 · 내 할 일"); s.hold(3500)
    p.click("#lot-search-input"); p.keyboard.type("2610-03", delay=120)
    s.cap("로트 번호로 바로 찾기"); s.hold(2500)
    p.fill("#lot-search-input", "")
    p.evaluate("() => window.openBatchScheduleModal('LOT-2610-05')"); p.wait_for_timeout(600)
    s.cap("배치 편집: 시작 시각·소요시간만 넣으면 뒤 공정 일정이 자동 계산"); s.hold(6000)
    p.keyboard.press("Escape"); p.wait_for_timeout(400)
    p.click("#btn-daily-todo"); p.wait_for_timeout(700)
    s.cap("배치 일정에서 작업자별 오늘 할 일을 자동 생성"); s.hold(5500)
    p.keyboard.press("Escape"); p.wait_for_timeout(400)
    p.click("#tab-timeline"); p.wait_for_timeout(600)
    s.cap("배치 스케줄: 로트별 공정1~5 일정을 시간 막대로 한눈에"); s.hold(5000)
    s.cap(""); p.wait_for_timeout(300)
    ctx.close()


def mobile_scenes(browser):
    ctx, p = open_ctx(browser, "mobile", viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                      user_agent="Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36")
    p.goto(f"http://127.0.0.1:{PORT}/index.html?qa=true#m=batch", wait_until="networkidle")
    s = Shot(p, "m", 15, 84)
    s.cap("모바일: 공정별 진행 중 · 대기 배치"); s.hold(5000)
    p.locator("#m-app [data-lot]").first.click(); p.wait_for_timeout(600)
    s.cap("배치 상세: 공정 타임라인"); s.hold(3000)
    p.get_by_role("button", name="수정").first.click(); p.wait_for_timeout(600)
    s.cap("현장에서 바로 배치 정보 수정"); s.hold(4000)
    p.get_by_role("button", name="닫기").first.click(); p.wait_for_timeout(400)
    p.evaluate("window.MobileApp.setRoute('todo', null)"); p.wait_for_timeout(600)
    s.cap("내 할 일 확인 · 웹 푸시 알림"); s.hold(4500)
    p.evaluate("window.MobileApp.setRoute('equipment', null)"); p.wait_for_timeout(600)
    s.cap("설비 예약 현황"); s.hold(4000)
    ctx.close()


def frames(webm):
    cap = cv2.VideoCapture(webm)
    while True:
        ok, f = cap.read()
        if not ok:
            return
        yield f


def compose(fps=25):
    pc = glob.glob(os.path.join(TMP, "pc", "*.webm"))[0]
    mob = glob.glob(os.path.join(TMP, "mobile", "*.webm"))[0]
    # Playwright에 딸린 ffmpeg는 JPEG 묶음 파일 → VP8(webm)만 된다. 그래서 프레임을 JPEG로 이어 붙여 넘긴다
    mjpeg = os.path.join(TMP, "frames.mjpeg")
    f_out = open(mjpeg, "wb")
    out = type("J", (), {"write": lambda _, f: f_out.write(cv2.imencode(".jpg", f, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes())})()
    skip = int(fps * 1.0)  # 첫 화면 로딩(빈 화면) 구간을 자른다
    for i, f in enumerate(frames(pc)):
        if i >= skip:
            out.write(cv2.resize(f, (W, H)))
    bg = np.full((H, W, 3), (42, 23, 15), np.uint8)  # 짙은 남색 (BGR)
    for i, f in enumerate(frames(mob)):
        if i < skip:
            continue
        mh = H - 40
        mw = int(f.shape[1] * mh / f.shape[0])
        canvas = bg.copy()
        x, y = (W - mw) // 2, 20
        canvas[y:y + mh, x:x + mw] = cv2.resize(f, (mw, mh), interpolation=cv2.INTER_AREA)
        out.write(canvas)
    f_out.close()
    ff = glob.glob(os.path.join(os.environ.get("LOCALAPPDATA", ""), "ms-playwright", "ffmpeg-*", "ffmpeg*"))
    assert ff, "Playwright ffmpeg 없음: python -m playwright install ffmpeg"
    subprocess.run([ff[-1], "-hide_banner", "-loglevel", "error", "-y", "-f", "image2pipe", "-c:v", "mjpeg",
                    "-framerate", str(fps), "-i", mjpeg, "-c:v", "vp8", "-b:v", "1800k", "-crf", "10",
                    "-qmin", "4", "-qmax", "40", "-deadline", "good", "-cpu-used", "1", "-auto-alt-ref", "1",
                    "-lag-in-frames", "16", "-g", "250", "-an", OUT], check=True)


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), type("Q", (SimpleHTTPRequestHandler,), {
        "__init__": lambda self, *a, **k: SimpleHTTPRequestHandler.__init__(self, *a, directory=qa_runner_common.SITE_ROOT, **k),
        "log_message": lambda *a: None}))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        pc_scenes(browser)
        mobile_scenes(browser)
        browser.close()
    srv.shutdown()
    if SHOTS:
        print("screenshots:", TMP)
        return
    compose()
    n = cv2.VideoCapture(OUT).get(cv2.CAP_PROP_FRAME_COUNT)
    print(f"{OUT}: {n / 25:.1f}s, {os.path.getsize(OUT) / 1e6:.1f}MB")
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
