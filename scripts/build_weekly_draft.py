#!/usr/bin/env python3
"""주간 리뷰 초안 생성기 (V17-N5).

data/snapshot.json의 git 이력에서 주 마지막 날과 7일 전 스냅샷을 꺼내 주간 수치표
(점수·구간·가격·주요 지표 변화·판정 전환)를 채운 초안 HTML을 만든다.

- 해설 본문은 사람이 쓴다. 이 스크립트는 수치표와 빈 해설 칸만 만든다.
- 초안은 _drafts/weekly/에 쓴다. 밑줄 폴더는 Jekyll이 서빙하지 않으므로 게시되지 않는다.
- posts/index.html, sitemap.xml, 홈 #todayNote는 건드리지 않는다. 게시는 사람이 검수 후 posts 템플릿으로 옮긴다.
- build_snapshot.py와 snapshot.json은 읽기만 한다.

사용:
    python3 scripts/build_weekly_draft.py                 # 최신 스냅샷 기준
    python3 scripts/build_weekly_draft.py 2026-11-13      # 그 날짜(KST) 마지막 스냅샷 기준
    python3 scripts/build_weekly_draft.py 2026-11-06 2026-11-13 2026-11-20 2026-12-04
"""
import html
import json
import re
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT = "data/snapshot.json"
OUT_DIR = ROOT / "_drafts" / "weekly"
STYLE_SOURCE = ROOT / "posts" / "2026-11-27-weekly-review.html"

# (표시 이름, 스냅샷 섹션, 키, 소수 자릿수, 단위 접미사)
INDICATORS = [
    ("공포탐욕", "api_dashboard_sentiment", "fearGreed", 0, ""),
    ("RSI 일봉", "api_dashboard_technical", "rsiDaily", 1, ""),
    ("RSI 주봉", "api_dashboard_technical", "rsiWeekly", 1, ""),
    ("200일선 대비", "api_dashboard_technical", "ma200DistancePct", 1, "%"),
    ("MVRV Z-Score", "api_dashboard_onchain", "mvrvZScore", 2, ""),
    ("NUPL", "api_dashboard_onchain", "nupl", 2, ""),
    ("실현가격", "api_dashboard_onchain", "realizedPrice", 0, "달러"),
    ("펀딩비(8h)", "api_dashboard_sentiment", "fundingRate", 4, "%", ),
    ("롱숏 비율", "api_dashboard_sentiment", "longShortRatio", 2, ""),
    ("ETF 일간 순유입", "api_dashboard_macro", "btcEtfNetFlow", 1, "M달러"),
    ("ETF 90일 누적", "api_dashboard_etf_flow_history", "total90d", 1, "M달러"),
    ("DXY", "api_dashboard_macro", "dxy", 2, ""),
    ("김치 프리미엄", "api_dashboard_macro", "kimchiPremium", 2, "%"),
]
# 펀딩비는 비율(0.0001)로 저장되므로 %로 바꿔 보여준다
PERCENT_SCALED = {"fundingRate"}


def git(*args):
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True, capture_output=True, text=True).stdout


def snapshot_at(day):
    """그 날짜 23:59 KST 이전 마지막 스냅샷 커밋과 내용. day가 None이면 최신 커밋."""
    before = [] if day is None else [f"--before={day.isoformat()} 23:59:59 +0900"]
    commit = git("log", "-1", *before, "--format=%h|%cI", "--", SNAPSHOT).strip()
    if not commit:
        return None
    sha, committed = commit.split("|")
    data = json.loads(git("show", f"{sha}:{SNAPSHOT}"))["data"]
    return {"sha": sha, "committed": committed, "data": data}


def num(value):
    try:
        return None if value in (None, "", "None") else float(value)
    except (TypeError, ValueError):
        return None


def fmt(value, digits, suffix=""):
    if value is None:
        return "—"
    return f"{value:,.{digits}f}{suffix}"


def signed(value, digits, suffix=""):
    if value is None:
        return "—"
    return f"{'+' if value > 0 else ''}{value:,.{digits}f}{suffix}"


def bands_of(data):
    """구간 경계는 스냅샷 timing-verdict의 bands[].range에서 읽는다(하드코딩하지 않음)."""
    bands = []
    for band in (data.get("api_dashboard_timing_verdict") or {}).get("bands") or []:
        lo, hi = (int(x) for x in band["range"].split("~"))
        bands.append((lo, hi, band.get("labelDisplay") or band["label"]))
    return bands


def label_of(score, bands):
    for lo, hi, name in bands:
        if lo <= score <= hi:
            return name
    return "—"


def daily_rows(end_data, start_day, end_day):
    """주간(시작일 다음 날 ~ 끝 날) 일별 점수·종가. 스냅샷의 180일 점수 이력에서 뽑는다."""
    hist = end_data.get("api_analysis_score_history") or {}
    labels = hist.get("scoreHistoryLabels") or []
    scores = hist.get("scoreHistoryScores") or []
    prices = hist.get("scoreHistoryBtcPrices") or []
    if isinstance(labels, str):
        labels, scores, prices = json.loads(labels), json.loads(scores), json.loads(prices)
    rows = {}
    for i, d in enumerate(labels):
        day = date.fromisoformat(d)
        if start_day < day <= end_day:
            rows[day] = (scores[i], prices[i] if i < len(prices) else None)
    return rows


def transitions(rows, bands):
    changes, prev = [], None
    for day in sorted(rows):
        name = label_of(rows[day][0], bands)
        if prev is not None and name != prev:
            changes.append(f"{day.isoformat()} {prev} → {name} (점수 {rows[day][0]})")
        prev = name
    return changes


def stuck_closes(rows):
    """같은 종가가 3일 이상 이어진 구간 — 가격 수집 지연(carry-forward) 의심 표기용."""
    runs, run = [], []
    for day in sorted(rows):
        price = rows[day][1]
        if run and price is not None and price == rows[run[-1]][1]:
            run.append(day)
            continue
        if len(run) >= 3:
            runs.append(run)
        run = [day] if price is not None else []
    if len(run) >= 3:
        runs.append(run)
    return [f"{r[0].isoformat()}~{r[-1].isoformat()} {fmt(num(rows[r[0]][1]), 0)}달러" for r in runs]


def indicator_rows(start_data, end_data):
    out = []
    for name, section, key, digits, suffix in INDICATORS:
        a = num((start_data.get(section) or {}).get(key))
        b = num((end_data.get(section) or {}).get(key))
        if key in PERCENT_SCALED:
            a = a * 100 if a is not None else None
            b = b * 100 if b is not None else None
        delta = b - a if a is not None and b is not None else None
        out.append((name, fmt(a, digits, suffix), fmt(b, digits, suffix), signed(delta, digits, suffix)))
    return out


def post_style():
    """기존 주간 리뷰의 <style>을 그대로 가져와 초안도 같은 표 모양으로 보이게 한다."""
    try:
        return "\n".join(re.findall(r"<style>.*?</style>", STYLE_SOURCE.read_text(encoding="utf-8"), re.S))
    except OSError:
        return ""


def build(end_snap, start_snap, requested_end):
    end, start = end_snap["data"], start_snap["data"]
    end_db, start_db = end.get("api_dashboard") or {}, start.get("api_dashboard") or {}
    end_day = date.fromisoformat(end_db["dataDate"])
    start_day = date.fromisoformat(start_db["dataDate"])
    bands = bands_of(end)
    rows = daily_rows(end, start_day, end_day)
    expected = [start_day + timedelta(days=i) for i in range(1, (end_day - start_day).days + 1)]
    missing = [d.isoformat() for d in expected if d not in rows]
    changes = transitions({start_day: (start_db["score"], None), **rows}, bands)

    s0, s1 = start_db.get("score"), end_db.get("score")
    p0, p1 = num(start_db.get("btcClose")), num(end_db.get("btcClose"))
    week_scores = [v[0] for v in rows.values()]
    price_change = (p1 / p0 - 1) * 100 if p0 and p1 else None
    e = html.escape

    daily_html = "".join(
        f"<tr><td>{d.isoformat()}</td><td class=\"num\">{rows[d][0]}</td><td>{e(label_of(rows[d][0], bands))}</td>"
        f"<td class=\"num\">{fmt(num(rows[d][1]), 0)}</td></tr>"
        for d in sorted(rows))
    ind_html = "".join(
        f"<tr><td>{e(n)}</td><td class=\"num\">{a}</td><td class=\"num\">{b}</td><td class=\"num\">{dlt}</td></tr>"
        for n, a, b, dlt in indicator_rows(start, end))
    change_html = "".join(f"<li>{e(c)}</li>" for c in changes) or "<li>이번 주 구간 전환 없음</li>"
    stuck = stuck_closes(rows)
    notes = []
    if missing:
        notes.append(f"점수 기록이 없는 날 {len(missing)}일 — {', '.join(missing)}")
    if stuck:
        notes.append(f"같은 종가가 3일 이상 이어진 구간 — {'; '.join(stuck)} (가격 수집 지연 의심, 그 날 점수도 지연 가격으로 계산됐을 수 있음)")
    gap_html = (f"<p class=\"note\">데이터 주의: {'. '.join(notes)}. 수치는 기록 그대로 옮겼습니다.</p>") if notes else ""
    date_note = "" if requested_end is None or requested_end == end_day else (
        f"<p class=\"note\">요청한 주 마지막 날은 {requested_end.isoformat()}이지만 그날 스냅샷의 수집 기준일은 "
        f"{end_day.isoformat()}입니다(해당일 수집 누락).</p>")

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<meta name="robots" content="noindex, nofollow">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>[초안] 주간 지표 리뷰 ({end_day.isoformat()}) — 게시 전 검수용</title>
<meta name="author" content="BTC 타이밍 레이더 운영자">
<link rel="stylesheet" href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/static/pretendard.css">
{post_style()}
</head>
<body>
<div class="content" style="max-width:860px;margin:0 auto;padding:24px 16px">
  <p class="note" style="border:1px dashed var(--amber,#f0a020);padding:10px 12px">
    <b>초안 — 게시하지 않은 파일입니다.</b> 수치표는 scripts/build_weekly_draft.py가 스냅샷
    {e(end_snap['sha'])}({e(end_snap['committed'])})와 {e(start_snap['sha'])}({e(start_snap['committed'])})에서 자동으로 채웠습니다.
    해설은 운영자가 직접 써야 하며, 게시할 때는 posts/ 템플릿(byline·JSON-LD·투자 유의·이전 글 링크)으로 옮기고
    posts/index.html·sitemap.xml·홈 #todayNote를 함께 갱신합니다.
  </p>

  <div class="post-hero">
    <span class="cat-pill">주간 지표 리뷰</span>
    <h1><!-- 제목: 운영자 작성 --> 주간 지표 리뷰 ({end_day.isoformat()})</h1>
    <p class="lead"><!-- 리드: 운영자 작성 --></p>
  </div>
  <div class="byline"><span class="au">운영자<small>백엔드 개발자 · BTC 타이밍 레이더 1인 운영</small></span><span>발행 <span class="dt">(게시일)</span></span><span class="tag">주간 지표 리뷰</span></div>

  <section class="sec">
    <h2><span class="ix">1</span>이번 주 수치표 ({start_day.isoformat()} → {end_day.isoformat()})</h2>
    {date_note}
    <table class="data-table">
      <thead><tr><th>항목</th><th>지난주</th><th>이번 주</th><th>변화</th></tr></thead>
      <tbody>
        <tr><td>종합 점수</td><td class="num">{s0}</td><td class="num">{s1}</td><td class="num">{signed(s1 - s0 if s0 is not None and s1 is not None else None, 0)}</td></tr>
        <tr><td>구간</td><td>{e(start_db.get('signalDisplay') or '—')}</td><td>{e(end_db.get('signalDisplay') or '—')}</td><td></td></tr>
        <tr><td>주간 점수 범위</td><td></td><td class="num">{(str(min(week_scores)) + '~' + str(max(week_scores))) if week_scores else '—'}</td><td></td></tr>
        <tr><td>주간 평균 / 월간 평균</td><td></td><td class="num">{end_db.get('weeklyAverageScore', '—')} / {end_db.get('monthlyAverageScore', '—')}</td><td></td></tr>
        <tr><td>BTC 일봉 종가</td><td class="num">{fmt(p0, 0, '달러')}</td><td class="num">{fmt(p1, 0, '달러')}</td><td class="num">{signed(price_change, 1, '%')}</td></tr>
      </tbody>
    </table>
    {gap_html}
  </section>

  <section class="sec">
    <h2><span class="ix">2</span>판정 전환</h2>
    <ul>{change_html}</ul>
    <table class="data-table">
      <thead><tr><th>날짜</th><th>점수</th><th>구간</th><th>BTC 종가</th></tr></thead>
      <tbody>{daily_html}</tbody>
    </table>
  </section>

  <section class="sec">
    <h2><span class="ix">3</span>주요 지표 변화</h2>
    <table class="data-table">
      <thead><tr><th>지표</th><th>{start_day.isoformat()}</th><th>{end_day.isoformat()}</th><th>변화</th></tr></thead>
      <tbody>{ind_html}</tbody>
    </table>
  </section>

  <section class="sec">
    <h2><span class="ix">4</span>해설</h2>
    <!-- 운영자 작성: 지난주에 지켜보자고 한 조건의 결과, 점수가 움직인 이유, 다음 주에 볼 것 -->
    <p class="note">(작성 전)</p>
  </section>
</div>
</body>
</html>
"""


def main(argv):
    targets = [date.fromisoformat(a) for a in argv] or [None]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for target in targets:
        end_snap = snapshot_at(target)
        if end_snap is None:
            print(f"[skip] no snapshot on or before {target}")
            continue
        end_day = date.fromisoformat(end_snap["data"]["api_dashboard"]["dataDate"])
        start_snap = snapshot_at((target or end_day) - timedelta(days=7))
        if start_snap is None:
            print(f"[skip] no snapshot 7 days before {target or end_day}")
            continue
        label = (target or end_day).isoformat()
        out = OUT_DIR / f"{label}-weekly-review-draft.html"
        out.write_text(build(end_snap, start_snap, target), encoding="utf-8")
        print(f"[ok] {out.relative_to(ROOT)} (end {end_snap['sha']}, start {start_snap['sha']})")


if __name__ == "__main__":
    main(sys.argv[1:])
