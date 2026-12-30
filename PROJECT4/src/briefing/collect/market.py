"""모닝브리핑 수치. 미국 지표는 FRED(세인트루이스 연은)의 공개 CSV(키 불필요)를 읽고,
국내 금리·환율·지수·금은 API 키가 있을 때 openapi.py가 가져온다.

갱신이 며칠 늦는 항목이 있어 값마다 기준일을 함께 적는다.
"""
import asyncio
from datetime import date, timedelta

from briefing.collect.feeds import fetch
from briefing.collect.openapi import korea_lines
from briefing.config import env

URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={}&cosd={}"
SERIES = [  # (FRED 코드, 이름, 금리 여부)
    ("DJIA", "다우", False), ("SP500", "S&P500", False), ("NASDAQCOM", "나스닥", False),
    ("DGS2", "미 국채 2년", True), ("DGS10", "미 국채 10년", True),
    ("DEXKOUS", "원/달러", False), ("DCOILWTICO", "WTI(달러)", False),
]
NEEDS_KEY = [("ECOS_API_KEY", "국내 금리·기준금리"), ("DATA_GO_KR_KEY", "코스피·코스닥·금")]


def describe(name: str, is_rate: bool, csv: str) -> str:
    rows = []
    for line in csv.strip().splitlines()[1:]:
        day, _, value = line.partition(",")
        try:
            rows.append((day, float(value)))
        except ValueError:  # 휴장일은 빈 값이다
            continue
    if len(rows) < 2:
        raise ValueError("값이 부족합니다")
    (_, before), (day, now) = rows[-2:]
    if is_rate:
        return f"{name}: {now:.2f}% ({(now - before) * 100:+.0f}bp, {day} 기준)"
    return f"{name}: {now:,.2f} ({(now - before) / before * 100:+.2f}%, {day} 기준)"


async def market_lines(fetcher=fetch) -> list[str]:
    start = (date.today() - timedelta(days=20)).isoformat()

    async def one(code, name, is_rate):
        try:
            data = await asyncio.wait_for(fetcher(URL.format(code, start)), timeout=30)
            return describe(name, is_rate, data.decode("utf-8-sig"))
        except Exception:
            return f"{name}: 가져오지 못함"

    # 한국은행 환율(당일에 가깝다)이 있으면 FRED 환율은 뺀다
    series = [s for s in SERIES if not (s[0] == "DEXKOUS" and env("ECOS_API_KEY"))]
    lines = [*await asyncio.gather(*(one(*each) for each in series)),
             *await korea_lines(date.today().isoformat())]
    missing = [label for key, label in NEEDS_KEY if not env(key)]
    return [*lines, "미연동(API 키 없음): " + ", ".join(missing)] if missing else lines
