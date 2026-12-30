import os
import time
import requests
import pandas as pd
import yfinance as yf
from datetime import datetime

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")  # GitHub Secrets에 등록할 것. 코드에 하드코딩 금지
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

def send_telegram_msg(message: str):
    """텔레그램 메시지 전송 (최대 3회 재시도 및 25초 타임아웃)"""
    if not BOT_TOKEN or not CHAT_ID:
        print("[Telegram] 토큰 또는 Chat ID가 설정되지 않았습니다.")
        return
        
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHAT_ID,
        "text": message,
        "parse_mode": "Markdown",
        "disable_web_page_preview": True
    }
    for attempt in range(1, 4):
        try:
            resp = requests.post(url, json=payload, timeout=25)
            if resp.status_code == 200:
                return
        except Exception as e:
            print(f"[{attempt}/3] 텔레그램 전송 실패: {e}")
        time.sleep(2)

# ==========================================
# 🚦 1. 윌리엄 오닐 시장 신호등 판정 함수
# ==========================================
def analyze_market_traffic_light():
    """SPY(거래량 신뢰도) 기준 분산일·FTD 계산. 표기용 지수 종가는 ^GSPC 사용."""
    try:
        df = yf.Ticker("SPY").history(period="1y")
        if len(df) < 60:
            return "🟡 노란불", "지수 데이터 부족", "50%", 0, 0
        close, volume = df['Close'], df['Volume']
        current_price = close.iloc[-1]
        sma50 = close.rolling(50).mean().iloc[-1]
        try:
            index_price = round(float(yf.Ticker("^GSPC").history(period="5d")['Close'].iloc[-1]), 2)
        except Exception:
            index_price = round(float(current_price) * 10, 2)

        # 분산일: -0.2% 이상 하락 + 거래량 증가. 25거래일 경과 또는 종가 대비 +5% 회복 시 소멸
        dist_days = []  # (위치 인덱스, 종가)
        n = len(df)
        for i in range(max(1, n - 25), n):
            chg = close.iloc[i] / close.iloc[i - 1] - 1
            if chg <= -0.002 and volume.iloc[i] > volume.iloc[i - 1]:
                dist_days.append((i, close.iloc[i]))
        dist_days = [(i, c) for i, c in dist_days if current_price < c * 1.05]
        dist_count = len(dist_days)

        # FTD: 최근 저점 이후 반등 시도 4일차부터, +1.25% 이상 + 거래량 증가
        ftd = False
        lookback = df.iloc[-40:]
        low_pos = int(lookback['Close'].values.argmin())
        rally_day = len(lookback) - 1 - low_pos
        if rally_day >= 3:
            chg = close.iloc[-1] / close.iloc[-2] - 1
            if chg >= 0.0125 and volume.iloc[-1] > volume.iloc[-2]:
                ftd = True

        below_50 = current_price < sma50 * 0.99  # 1% 이상 이탈해야 빨간불 (미세 하회 출렁임 방지)
        if ftd and dist_count < 5:
            status = "🟢 초록불 (FTD 확인)"
            cash_guideline = "30% ~ 60% (점진적 노출 확대)"
            comment = f"팔로스루데이(FTD)가 확인됐습니다. 분산일 {dist_count}개, 주도주 피벗 돌파부터 소액 진입 가능합니다."
        elif below_50 or dist_count >= 5:
            status = "🔴 빨간불 (Market in Correction)"
            cash_guideline = "80% ~ 100% (매수 금지)"
            comment = f"지수가 50일선을 1% 이상 하회했거나 분산일({dist_count}개)이 과다 누적된 리스크 관리 국면입니다."
        elif dist_count >= 3 or current_price < sma50:
            status = "🟡 노란불 (Uptrend Under Pressure)"
            cash_guideline = "50% ~ 70% (방어적 운용)"
            comment = f"분산일 {dist_count}개 누적 또는 50일선 부근 공방 중입니다. 손절선을 -3%로 단축하십시오."
        else:
            status = "🟢 초록불 (Confirmed Uptrend)"
            cash_guideline = "0% ~ 20% (적극 매수 허용)"
            comment = "주요 이평선 위에서 분산일이 통제되고 있어 주도주 피벗 돌파에 적극 진입 가능한 상태입니다."
        return status, comment, cash_guideline, dist_count, index_price
    except Exception as e:
        print(f"지수 분석 실패: {e}")
        return "⚪ 판정 불가", "네트워크 오류", "50%", 0, 0

# ==========================================
# 2. 미국 상장 유니버스 수집
# ==========================================
def get_us_tickers() -> list:
    url = "https://raw.githubusercontent.com/rreichel3/US-Stock-Symbols/main/all/all_tickers.txt"
    try:
        resp = requests.get(url, timeout=15)
        raw_tickers = resp.text.strip().split("\n")
        cleaned = [
            t.strip().replace(".", "-") for t in raw_tickers 
            if t.strip() and not any(c in t for c in ["^", "/", "~", "$", "+"])
        ]
        return cleaned  # 알파벳순 앞부분만 자르면 뒤쪽 티커가 통째로 누락됨
    except Exception:
        # 비상용 기본 티커 목록 (URL 연결 장애 시)
        return ["NVDA", "AAPL", "MSFT", "AMZN", "META", "GOOGL", "FROG", "AMAL", "TSLA", "VRTX", "MRK"]

# ==========================================
# 📊 3. 윌리엄 오닐 스타일 가중 RS 계산 및 랭킹 정렬
# ==========================================
def calculate_rs_score(close_series: pd.Series) -> float:
    """
    윌리엄 오닐 가중 RS 공식:
    RS = (2 * 3M 수익률) + 6M 수익률 + 9M 수익률 + 12M 수익률
    """
    try:
        if len(close_series) < 180:
            return 0.0
            
        curr = close_series.iloc[-1]
        p_3m = (curr - close_series.iloc[-60]) / close_series.iloc[-60] if len(close_series) >= 60 else 0
        p_6m = (curr - close_series.iloc[-120]) / close_series.iloc[-120] if len(close_series) >= 120 else 0
        p_9m = (curr - close_series.iloc[-180]) / close_series.iloc[-180] if len(close_series) >= 180 else 0
        p_12m = (curr - close_series.iloc[0]) / close_series.iloc[0]

        return float((2 * p_3m) + p_6m + p_9m + p_12m)
    except Exception:
        return 0.0

def rank_candidates_by_rs(candidates: list, universe_rs: list) -> list:
    """유동성 필터를 통과한 전체 유니버스 대비 백분위(1~99)로 RS Rating 산출."""
    if not candidates:
        return []
    pool = sorted(universe_rs) if universe_rs else sorted(c.get("rs_raw", 0.0) for c in candidates)
    import bisect
    for item in candidates:
        pct = bisect.bisect_left(pool, item.get("rs_raw", 0.0)) / max(len(pool), 1)
        item["rs_score"] = max(1, min(99, int(round(pct * 98)) + 1))
    candidates.sort(key=lambda x: x.get("rs_raw", 0.0), reverse=True)
    return candidates

# ==========================================
# 💎 4. CANSLIM 펀더멘털(C, A, I) 정밀 진단
# ==========================================
_CIK_MAP = None
_EDGAR_HEADERS = {"User-Agent": "sepa-telegram-bot research contact@example.com"}

def _edgar_cik(ticker: str):
    global _CIK_MAP
    if _CIK_MAP is None:
        r = requests.get("https://www.sec.gov/files/company_tickers.json",
                         headers=_EDGAR_HEADERS, timeout=20)
        r.raise_for_status()
        _CIK_MAP = {v["ticker"]: v["cik_str"] for v in r.json().values()}
    return _CIK_MAP.get(ticker.replace("-", ".")) or _CIK_MAP.get(ticker)

def _edgar_series(cik: int, concept: str) -> list:
    r = requests.get(
        f"https://data.sec.gov/api/xbrl/companyconcept/CIK{cik:010d}/us-gaap/{concept}.json",
        headers=_EDGAR_HEADERS, timeout=20)
    if r.status_code != 200:
        return []
    units = r.json().get("units", {})
    for key in ("USD/shares", "USD"):
        if key in units:
            return units[key]
    return next(iter(units.values()), []) if units else []

def _quarterly_yoy(entries: list):
    """최근 분기(약 90일 기간, 10-Q/10-K) 값과 전년 동기 값의 성장률. (성장률, 현재값, 전년값)"""
    from datetime import date
    quarters = []
    for e in entries:
        if e.get("form") not in ("10-Q", "10-K") or "start" not in e:
            continue
        days = (date.fromisoformat(e["end"]) - date.fromisoformat(e["start"])).days
        if 60 <= days <= 120:
            quarters.append(e)
    if not quarters:
        return None
    quarters.sort(key=lambda e: (e["end"], e["filed"]))
    cur = quarters[-1]
    cur_end = date.fromisoformat(cur["end"])
    prior = [e for e in quarters
             if 330 <= (cur_end - date.fromisoformat(e["end"])).days <= 400]
    if not prior:
        return None
    prev = prior[-1]
    if prev["val"] == 0:
        return None
    return (cur["val"] - prev["val"]) / abs(prev["val"]), cur["val"], prev["val"]

def _annual_yoy(entries: list):
    """최근 사업연도(10-K, 약 365일) 값의 전년 대비 성장률."""
    from datetime import date
    years = []
    for e in entries:
        if e.get("form") != "10-K" or "start" not in e:
            continue
        days = (date.fromisoformat(e["end"]) - date.fromisoformat(e["start"])).days
        if 300 <= days <= 400:
            years.append(e)
    if len(years) < 2:
        return None
    years.sort(key=lambda e: (e["end"], e["filed"]))
    cur, prev = years[-1], years[-2]
    if prev["val"] == 0:
        return None
    return (cur["val"] - prev["val"]) / abs(prev["val"])


def _inst_ownership_yahoo(ticker: str):
    """기관 지분율은 EDGAR에 없어 Yahoo에서 기회적으로 조회한다.
    GitHub Actions에서 차단되면 None을 반환하고 표시는 '-'로 남는다."""
    try:
        t = yf.Ticker(ticker)
        info = t.get_info() or {}
        inst = info.get("heldPercentInstitutions")
        if inst is not None:
            return float(inst)
    except Exception:
        pass
    try:
        mh = yf.Ticker(ticker).major_holders
        if mh is not None and len(mh) > 0:
            # major_holders: index에 설명, 'Value' 컬럼에 비율이 들어있는 형태
            for idx in mh.index:
                if "institution" in str(idx).lower():
                    return float(mh.loc[idx].iloc[0])
    except Exception:
        pass
    return None

def check_canslim_fundamentals(ticker: str) -> dict:
    """
    SEC EDGAR 공시 데이터로 직접 계산한다.
    Yahoo info(quoteSummary)는 GitHub Actions IP에서 차단돼 전부 N/A가 되므로 쓰지 않는다.
    - C: 최근 분기 희석 EPS 전년 동기 성장 >= 20% (적자 기업은 매출 성장으로 대체)
    - A: 최근 사업연도 EPS 성장 >= 15% (적자 기업은 매출 성장으로 대체)
    - I: EDGAR에서 제공하지 않아 표시하지 않음
    """
    summary = {
        "ticker": ticker, "is_canslim": False, "c_pass": False, "a_pass": False,
        "i_pass": False, "eps_growth": "N/A", "inst_ownership": "-",
        "fwd_growth": "N/A", "error": None,
    }
    try:
        cik = _edgar_cik(ticker)
        if not cik:
            summary["error"] = "EDGAR에서 CIK를 찾지 못함 (외국기업/ADR 가능성)"
            return summary
        eps = _edgar_series(cik, "EarningsPerShareDiluted")
        rev = []
        for concept in ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues"):
            rev = _edgar_series(cik, concept)
            if rev:
                break

        q = _quarterly_yoy(eps)
        if q and q[2] > 0:
            summary["eps_growth"] = f"{q[0] * 100:.1f}%"
            summary["c_pass"] = q[0] >= 0.20
        else:
            qr = _quarterly_yoy(rev)
            if qr:
                summary["eps_growth"] = f"매출 {qr[0] * 100:.1f}% (적자라 매출 대체)"
                summary["c_pass"] = qr[0] >= 0.20

        a = _annual_yoy(eps)
        # 연간 EPS가 적자 구간이면 성장률 해석이 왜곡되므로 매출로 대체
        annual_eps_vals = [e["val"] for e in eps if e.get("form") == "10-K"]
        if a is not None and annual_eps_vals and annual_eps_vals[-1] > 0:
            summary["fwd_growth"] = f"연간EPS {a * 100:.1f}%"
            summary["a_pass"] = a >= 0.15
        else:
            ar = _annual_yoy(rev)
            if ar is not None:
                summary["fwd_growth"] = f"연간매출 {ar * 100:.1f}%"
                summary["a_pass"] = ar >= 0.15

        if summary["eps_growth"] == "N/A" and summary["fwd_growth"] == "N/A":
            summary["error"] = "EDGAR 재무 데이터 부족"
    except Exception as e:
        summary["error"] = f"{type(e).__name__}: {e}"
        print(f"[{ticker}] CANSLIM EDGAR 조회 실패: {summary['error']}")

    inst = _inst_ownership_yahoo(ticker)
    if inst is not None:
        summary["inst_ownership"] = f"{inst * 100:.1f}%"
        summary["i_pass"] = inst >= 0.20

    summary["is_canslim"] = summary["c_pass"] and summary["a_pass"]
    return summary

# ==========================================
# 5. 메인 실행 루틴 (SEPA + RS 우선순위 + CANSLIM 2단계)
# ==========================================
def main():
    status, comment, cash_guideline, dist_count, index_price = analyze_market_traffic_light()
    
    tickers = get_us_tickers()
    passed_stocks = []
    universe_rs = []  # RS 백분위 기준 모집단
    failed_tickers = 0
    
    batch_size = 100
    print(f"시장 신호등: {status} | 종목 스크리닝 시작...")
    
    for i in range(0, len(tickers), batch_size):
        batch = tickers[i:i + batch_size]
        try:
            data = yf.download(batch, period="1y", group_by='ticker', threads=True, progress=False)
            for ticker in batch:
                try:
                    df = data[ticker] if len(batch) > 1 else data
                    df = df.dropna(subset=['Close'])
                    if len(df) < 200:
                        continue
                    
                    close = df['Close']
                    high = df['High']
                    low = df['Low']
                    volume = df['Volume']
                    current_price = close.iloc[-1]
                    
                    # 1. 가격 및 기본 유동성 필터 ($12 이상, 50일 평균 거래대금 500만 달러 이상)
                    vol_avg50 = volume.rolling(50).mean().iloc[-1]
                    dollar_vol = current_price * vol_avg50
                    if current_price < 12.0 or vol_avg50 < 250000 or dollar_vol < 5000000:
                        continue
                    universe_rs.append(calculate_rs_score(close))
                        
                    # 2. 평소 주가 탄력성 검증 (14일 ATR 비율 >= 2.3% : 둔한 은행/보험주 배제)
                    tr1 = high - low
                    tr2 = (high - close.shift(1)).abs()
                    tr3 = (low - close.shift(1)).abs()
                    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
                    atr14 = tr.rolling(14).mean().iloc[-1]
                    atr_ratio = (atr14 / current_price) * 100
                    if atr_ratio < 2.3:
                        continue

                    # 3. 3개월 모멘텀 검증 (최근 60거래일간 주가 +12% 이상 상승한 주도주)
                    ret_60d = (current_price - close.iloc[-60]) / close.iloc[-60] * 100
                    if ret_60d < 12.0:
                        continue

                    sma50 = close.rolling(50).mean().iloc[-1]
                    sma150 = close.rolling(150).mean().iloc[-1]
                    sma200 = close.rolling(200).mean().iloc[-1]
                    sma200_20d_ago = close.rolling(200).mean().iloc[-20]
                    
                    high_52w = high.max()
                    low_52w = low.min()
                    
                    # 4. 미네르비니 추세 템플릿
                    c_trend1 = current_price > sma150 and current_price > sma200
                    c_trend2 = sma150 > sma200
                    c_trend3 = sma200 > sma200_20d_ago
                    c_trend4 = sma50 > sma150 and sma50 > sma200
                    c_trend5 = current_price > sma50
                    c_trend6 = current_price >= (low_52w * 1.30)
                    
                    # 5. 정예 VCP 필터
                    drop_pct = (current_price - high_52w) / high_52w * 100
                    c_near_high = drop_pct >= -8.0
                    
                    vol_recent5 = volume.iloc[-5:].mean()
                    vol_prior50 = volume.iloc[-55:-5].mean()
                    vol_ratio = (vol_recent5 / vol_prior50) * 100 if vol_prior50 > 0 else 100.0  # 하루짜리 휴장일 착시 방지
                    c_vdu = (15.0 <= vol_ratio <= 55.0)
                    
                    recent_5d_range = ((high.iloc[-5:].max() - low.iloc[-5:].min()) / current_price) * 100
                    c_tight = (1.5 <= recent_5d_range <= 6.0)
                    
                    if (c_trend1 and c_trend2 and c_trend3 and c_trend4 and 
                        c_trend5 and c_trend6 and c_near_high and c_vdu and c_tight):
                        
                        # 오닐 가중 RS Raw Score 사전 계산 (추가 네트워크 호출 없이 다운로드된 df 활용)
                        rs_raw_val = calculate_rs_score(close)
                        
                        passed_stocks.append({
                            "ticker": ticker,
                            "price": round(current_price, 2),
                            "drop_pct": round(drop_pct, 1),
                            "vol_ratio": round(vol_ratio, 1),
                            "tight_pct": round(recent_5d_range, 1),
                            "atr_pct": round(atr_ratio, 1),
                            "ret_60d": round(ret_60d, 1),
                            "high_52w": round(high_52w, 2),
                            "rs_raw": rs_raw_val
                        })
                except Exception:
                    continue
        except Exception:
            continue

    # ==========================================
    # [우선순위 정렬] 오닐 가중 RS 기준으로 종목 정렬 및 1~99 점수 산출
    # ==========================================
    print(f"유니버스 RS 모집단 {len(universe_rs)}개, 실패 티커 {failed_tickers}개")
    ranked_stocks = rank_candidates_by_rs(passed_stocks, universe_rs)
    total_count = len(ranked_stocks)

    # ==========================================
    # 🚀 [1단계 발송] SEPA Tier 1 기술적 선별 결과
    # ==========================================
    msg1 = f"🚦 *[SEPA 시장 신호등 & 데일리 브리핑]*\n"
    msg1 += f"• **상태**: {status}\n"
    msg1 += f"• **S&P 500 종가**: `{index_price}`pt (유효 분산일: {dist_count}개)\n"
    msg1 += f"• **권장 현금 비중**: `{cash_guideline}`\n"
    msg1 += f"• **진단**: _{comment}_\n"
    msg1 += "━━━━━━━━━━━━━━━━━━━━\n\n"
    
    if "🔴 빨간불" in status:
        msg1 += f"⚠️ *[하락장 경보: 신규 매수 전면 금지 (현금 100%)]*\n"
        msg1 += f"시장 하락 압력 속에서도 차트를 방어 중인 탄력 성장주 **총 {total_count}개**입니다. (FTD 전까지 관심종목 관찰)\n\n"
    else:
        msg1 += f"🏆 *[오늘의 Tier 1 탄력 주도주 ({total_count}개) - RS 우선순위 순]*\n"
        msg1 += "_필터: 고점 -8% + VDU 고갈(15~55%) + 5일 진폭(1.5~6%) + RS 가중치 정렬_\n\n"

    if ranked_stocks:
        for idx, s in enumerate(ranked_stocks[:20], 1):
            msg1 += f"*{idx}위. {s['ticker']}* (⭐ **RS {s['rs_score']}**): `${s['price']}`\n"
            msg1 += f"   • 고점 괴리: `{s['drop_pct']}%` (전고점 `${s['high_52w']}`)\n"
            msg1 += f"   • 거래량 수축: `평균의 {s['vol_ratio']}%` 🧊\n"
            msg1 += f"   • 5일 캔들 응축: `진폭 {s['tight_pct']}%` (일변동: `{s['atr_pct']}%`)\n"
            msg1 += f"   • 3개월 모멘텀: `+{s['ret_60d']}%`\n\n"
            
        if "🔴 빨간불" in status:
            msg1 += "👉 *실전 전략*: 아무리 자리가 예뻐도 시장 FTD 확인 전까지는 '눈으로만 관찰'하십시오."
        else:
            msg1 += "👉 *실전 대응*: 피벗/핸들 상단 돌파 시 -4% 스탑로스로 1차 분할 진입"
    else:
        msg1 += "ℹ️ 정체/저변동성 종목 배제 후 조건 통과 종목 0개 (적절한 베이스 형성 대기)"
            
    send_telegram_msg(msg1)

    # 종목이 없으면 2단계 실적 체크를 건너뜁니다.
    if not ranked_stocks:
        return

    # 1단계와 2단계 메시지 사이 간격 (순차 노출 및 텔레그램 API 레이트 리밋 방지)
    time.sleep(2)

    # ==========================================
    # 💎 [2단계 발송] CANSLIM 펀더멘털 더블체크
    # ==========================================
    canslim_passed = []
    canslim_failed = []

    print("통과 종목 CANSLIM 펀더멘털 검증 중...")
    for s in ranked_stocks[:20]:
        c_eval = check_canslim_fundamentals(s['ticker'])
        time.sleep(1)  # Yahoo 레이트리밋 완화
        c_eval["rs_score"] = s["rs_score"]
        c_eval["price"] = s["price"]
        
        if c_eval["is_canslim"]:
            canslim_passed.append(c_eval)
        else:
            canslim_failed.append(c_eval)

    msg2 = "💎 *[2단계] CANSLIM 펀더멘털 더블체크*\n"
    msg2 += f"SEPA 상위 {len(ranked_stocks[:20])}개 중 **{len(canslim_passed)}개 적합 판정**\n"
    msg2 += "━━━━━━━━━━━━━━━━━━━━\n\n"

    if canslim_passed:
        msg2 += "🌟 *[최우선 매수 후보: SEPA 기술적 + CANSLIM 실적 겸비]*\n"
        for idx, p in enumerate(canslim_passed, 1):
            msg2 += (
                f"**{idx}순위. {p['ticker']}** (RS: `{p['rs_score']}` | `${p['price']}`)\n"
                f"   • 분기 EPS 성장: `{p['eps_growth']}` (기준: +20% 이상)\n"
                f"   • 연간 성장: `{p['fwd_growth']}`\n"
                f"   • 기관 보유 지분율: `{p['inst_ownership']}`\n\n"
            )

    data_failed = [f for f in canslim_failed if f.get("error")]
    if data_failed:
        msg2 += f"🚫 *[데이터 조회 실패 {len(data_failed)}개 — 실적 미달이 아니라 조회 문제]*\n"
        msg2 += f"사유 예시: `{data_failed[0]['error']}`\n\n"
    if canslim_failed:
        msg2 += "⚠️ *[차트만 완성형 (실적 기준 미달 또는 적자/데이터부족)]*\n"
        for f in canslim_failed:
            msg2 += f"• **{f['ticker']}** (RS `{f['rs_score']}`): 분기 `{f['eps_growth']}` / 연간 `{f['fwd_growth']}` / 기관 `{f['inst_ownership']}`\n"

    send_telegram_msg(msg2)

if __name__ == "__main__":
    main()
