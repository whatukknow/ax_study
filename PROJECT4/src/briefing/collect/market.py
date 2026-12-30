"""모닝브리핑 수치. FRED(세인트루이스 연은)의 공개 CSV를 읽는다. 키가 필요 없다.

FRED는 며칠 늦게 갱신되는 항목이 있어 값마다 기준일을 함께 적는다.
금 현물과 국내 금리는 이 경로에 없어 '미연동'으로 표시한다.
"""
import asyncio
from datetime import date, timedelta

from briefing.collect.feeds import fetch

URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={}&cosd={}"
SERIES = [  # (FRED 코드, 이름, 금리 여부)
    ("DJIA", "다우", False), ("SP500", "S&P500", False), ("NASDAQCOM", "나스닥", False),
    ("DGS2", "미 국채 2년", True), ("DGS10", "미 국채 10년", True),
    ("DEXKOUS", "원/달러", False), ("DCOILWTICO", "WTI(달러)", False),
]
MISSING = "금: 미연동 · 국내 국채금리: 미연동"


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

    return [*await asyncio.gather(*(one(*series) for series in SERIES)), MISSING]
