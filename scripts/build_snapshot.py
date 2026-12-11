#!/usr/bin/env python3
"""invest-view 대시보드 API 전체를 수집해 data/snapshot.json을 생성한다."""
import json, os, sys, urllib.request
from datetime import datetime, timezone

BASE = "http://localhost:8080"
OUT  = sys.argv[1] if len(sys.argv) > 1 else "data/snapshot.json"

ENDPOINTS = [
    "/api/dashboard",
    "/api/dashboard/technical",
    "/api/dashboard/onchain",
    "/api/dashboard/macro",
    "/api/dashboard/sentiment",
    "/api/dashboard/cycle",
    "/api/dashboard/etf-flow-history",  # 미국 현물 ETF 순유입 90일 (바 차트)
    "/api/dashboard/hash-ribbon",       # 해시리본 (채굴자 매집 신호)
    "/api/dashboard/nvt-signal",        # NVT 시그널 (사용량 대비 밸류에이션)
    "/api/dashboard/signal-distance",   # 다음 신호 구간까지 거리 (hero 라인)
    "/api/dashboard/timing-verdict",    # 현재 구간의 과거 30/90/180일 적중률·백분위 (hero 근거 라인 + 신호 검증 표)
    "/api/dashboard/spot-perp-ratio",   # 현물/선물 거래 비율
    "/api/analysis/iv-hv-spread",       # 옵션 IV−실현 HV 스프레드
    "/api/analysis/master-score",       # 마스터 스코어 (복합 판단 요약)
    "/api/bitcoin/mempool",             # 멤풀 혼잡도
    "/api/bitcoin/mining-pools",        # 채굴 풀 점유율·집중도
    "/api/bitcoin/lightning",           # 라이트닝 네트워크 용량
    "/api/dashboard/buy-timing",
    "/api/dashboard/checklist",
    "/api/dashboard/performance",
    "/api/dashboard/forecast",
    "/api/dashboard/expert-opinion",
    "/api/dashboard/whale-activity",
    "/api/dashboard/market-structure",
    "/api/dashboard/accumulation-score",
    "/api/dashboard/alt-season",
    "/api/dashboard/stablecoin-supply",
    "/api/dashboard/net-liquidity",
    "/api/dashboard/altcoin",
    "/api/dashboard/illiquid-supply",
    "/api/dashboard/liquidation-heatmap",
    "/api/dashboard/rolling-correlation",
    "/api/dashboard/options-regime",
    "/api/dashboard/system",
    "/api/prism/indices",
    "/api/ai/digest",
    "/api/ai/digest?lang=en",
    "/api/ai/news-sentiment",
    "/api/analysis/score-history",   # 종합점수·BTC 180일 시계열 (대형 오버레이 차트용)
    "/api/report/signal-accuracy",   # 매수 신호 사후 적중률·base rate·lift (신호 검증 패널용)
    "/api/report/shadow-threshold",  # 그림자 임계값(70) vs 실전(65) lift 비교 (관찰 전용 패널용)
    "/api/analysis/scores",          # 복합 분석 점수 38종 (한글/영문 표시명 포함 — 전문가 분석 패널용)
    "/api/expert/rainbow-chart",     # 레인보우 차트 존 (로그회귀 적정가 대비 괴리)
    "/api/analysis/mayer-multiple",  # Mayer Multiple 현재값 + 90일 시계열
    "/api/expert/sth-cost-basis",    # 단기 보유자(STH) 원가선 프리미엄
    "/api/analysis/season-scores",   # BTC/알트/대형알트 시즌 점수 + 전략
    "/api/expert/dry-powder",        # 스테이블 대기 자금 게이지
    "/api/expert/crowd-extreme",     # 군중 극단(역발상) 지수
    "/api/analysis/exchange-flow",   # 거래소 순유입/유출 90일 (온체인 자금 흐름 바 차트용)
]

# 쿼리스트링이 붙어 자동 키 생성이 불가한 엔드포인트는 명시적으로 키를 지정한다.
KEY_OVERRIDES = {
    "/api/ai/digest?lang=en": "api_ai_digest_en",  # AI 다이제스트 영어판
}

def get(path):
    try:
        with urllib.request.urlopen(BASE + path, timeout=30) as r:
            return json.loads(r.read())
    except Exception as e:
        print(f"  [WARN] {path}: {e}")
        return {"hasData": False, "errorMessage": str(e)}

# 응답 성공 여부 — 대부분 hasData를 쓰지만 /api/expert/* 일부(rainbow-chart, sth-cost-basis)는 isAvailable을 쓴다.
# hasData만 보면 이 둘이 매번 NG로 찍히고 앱 다운 가드의 NG 수에도 섞였다.
def has_data(v):
    return bool(v.get("hasData") or v.get("isAvailable"))

print("[build_snapshot] Fetching all endpoints...")
data = {}
for ep in ENDPOINTS:
    key = KEY_OVERRIDES.get(ep) or ep.lstrip("/").replace("/", "_").replace("-", "_").replace("?days=90","")
    data[key] = get(ep)
    print(f"  {'OK' if has_data(data[key]) else 'NG'}  {ep}")

# 앱 다운 가드: NG가 절반을 넘으면(정상 상태는 2/48) 빈 스냅샷으로 사이트를 덮지 않는다.
# 2026-09-16 사고 — 앱이 꺼진 4시간 동안 48/48 NG 스냅샷이 그대로 푸시돼 공개 사이트가 빈 화면.
ng_count = sum(1 for v in data.values() if not has_data(v))
if ng_count > len(data) // 2:
    print(f"\n[build_snapshot] ABORT: {ng_count}/{len(data)} endpoints NG — app looks down, keeping last snapshot")
    sys.exit(2)

# ── 잠정 점수일 표기 (V17-05) ──────────────────────────────────────────
# 부분 수집일(일부 지표만 수집돼 점수가 높게 계산된 날)은 차트에서 고점처럼 보이므로 점마다 provisional 플래그를 붙인다.
# 출처는 timing-verdict 응답의 provisionalDates(V17-02 ProvisionalScoreDays). 저장 점수·라벨은 바꾸지 않는다.
def mark_provisional_points(data):
    dates = set((data.get("api_dashboard_timing_verdict") or {}).get("provisionalDates") or [])
    sh = data.get("api_analysis_score_history") or {}
    labels = sh.get("scoreHistoryLabels")
    labels = json.loads(labels) if isinstance(labels, str) else (labels or [])
    sh["scoreHistoryProvisional"] = [lab in dates for lab in labels]
    for point in (data.get("api_dashboard_cycle") or {}).get("score90History") or []:
        point["provisional"] = str(point.get("date", ""))[:10] in dates
    return len(dates)

provisional_count = mark_provisional_points(data)
print(f"  provisional score days marked: {provisional_count}")

snapshot = {"hasData": True, "updatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "data": data}
with open(OUT, "w", encoding="utf-8") as f:
    json.dump(snapshot, f, ensure_ascii=False, indent=2)

m = data.get("api_dashboard", {})
print(f"\n[build_snapshot] → {OUT}")
print(f"  date={m.get('dataDate')}  score={m.get('score')}  signal={m.get('signalDisplay')}")


# ── 정적 히어로 값 주입 ───────────────────────────────────────────────
# JS 미실행 크롤러·심사자에게도 홈 첫 화면이 빈 "--"가 아니도록, 마지막 수집값을
# index.html 히어로(점수·라벨·헤드라인·전일 대비·BTC 가격·날짜)에 정적으로 써 넣는다.
# 브라우저에서는 인라인 JS가 같은 요소를 다시 채우므로 표시 결과는 동일하다.
def inject_static_hero(snapshot, index_path):
    import re as _re, html as _html
    m = (snapshot.get("data") or {}).get("api_dashboard") or {}
    if not m.get("hasData"):
        return False
    try:
        with open(index_path, encoding="utf-8") as f:
            s = f.read()
    except FileNotFoundError:
        return False
    score = m.get("score"); delta = m.get("scoreDelta") or 0
    try:
        price = f"BTC ${float(m.get('btcClose')):,.0f} · 일봉 종가"
    except (TypeError, ValueError):
        price = "--"
    # 백엔드 scoreDelta는 어제 행이 없으면 0 — 이력에서 직전 수집일을 찾아 그날 대비로 표기 (JS prevCollectedDay와 동일)
    delta_ref = "어제 대비"
    try:
        import json as _json, datetime as _dt
        sh = (snapshot.get("data") or {}).get("api_analysis_score_history") or {}
        lab = sh.get("scoreHistoryLabels"); sco = sh.get("scoreHistoryScores")
        lab = _json.loads(lab) if isinstance(lab, str) else (lab or [])
        sco = _json.loads(sco) if isinstance(sco, str) else (sco or [])
        dd = m.get("dataDate")
        prev = next(((l, v) for l, v in reversed(list(zip(lab, sco))) if dd and l < dd and v is not None), None)
        if prev and score is not None:
            gap = (_dt.date.fromisoformat(dd) - _dt.date.fromisoformat(prev[0])).days
            if gap != 1:
                delta = int(score) - int(prev[1])
                delta_ref = f"{prev[0][5:]} 대비 · 전일 데이터 없음"
    except (ValueError, TypeError) as e:
        print(f"  [WARN] static hero: delta fallback failed: {e}")
    delta_txt = ("▲ +" if delta > 0 else "▼ " if delta < 0 else "= ") + f"{delta} ({delta_ref})"
    date_txt = (m.get("dataDate") or "").replace("-", ".")
    # 헤드라인은 처방형 actionReason(비중·분할 지시) 대신 구간명 + 인접 구간까지 거리 (JS 렌더와 동일)
    dist = (snapshot.get("data") or {}).get("api_dashboard_signal_distance") or {}
    headline = (m.get("signalDisplay") or "--") + " 구간"
    hparts = []
    if dist.get("hasData") and dist.get("lowerLabelDisplay") and dist.get("pointsToLower") is not None:
        hparts.append(f"{dist['lowerLabelDisplay']}까지 −{dist['pointsToLower']}점")
    if dist.get("hasData") and dist.get("higherLabelDisplay") and dist.get("pointsToHigher") is not None:
        hparts.append(f"{dist['higherLabelDisplay']}까지 +{dist['pointsToHigher']}점")
    if hparts:
        headline += " · " + " · ".join(hparts)
    reps = [
        (r'(<div class="gv" id="gaugeVal">)[^<]*(</div>)', str(score) if score is not None else "--"),
        (r'(<div class="hero-h" id="heroHeadline">)[^<]*(</div>)', _html.escape(headline)),
        (r'(<span id="heroBadgeText">)[^<]*(</span>)', _html.escape(m.get("signalDisplay") or "--")),
        (r'(<span class="hero-delta" id="heroDelta">)[^<]*(</span>)', delta_txt),
        (r'(<span class="hero-price" id="heroPrice">)[^<]*(</span>)', price),
        (r'(<span class="date" id="topDate">)[^<]*(</span>)', date_txt or "--"),
    ]
    out = s
    for pat, val in reps:
        out, n = _re.subn(pat, lambda mm, v=val: mm.group(1) + v + mm.group(2), out, count=1)
        if n != 1:
            print(f"  [WARN] static hero: pattern not found: {pat[:40]}")
    if out != s:
        with open(index_path, "w", encoding="utf-8") as f:
            f.write(out)
        return True
    return False

if __name__ == "__main__":
    _idx = os.path.join(os.path.dirname(os.path.abspath(OUT)), "..", "index.html")
    if inject_static_hero(snapshot, os.path.normpath(_idx)):
        print("  static hero values written to index.html")
