"""API 키가 있을 때만 쓰는 공식 출처. 키가 없으면 해당 항목을 건너뛴다.

- ECOS_API_KEY   한국은행: 국고채 3·10년, 원/달러 매매기준율, 기준금리
- DATA_GO_KR_KEY 공공데이터포털(금융위원회): 코스피, 코스닥, KRX 금시장 금 시세 (영업일 하루 뒤 갱신)
- DATA_GO_KR_GOLD_KEY (선택) 금 시세 키가 위와 다를 때만
- DART_API_KEY   금융감독원: 상장사 주요 공시
- FRED_API_KEY   세인트루이스 연은: 미국 주요 경제지표 발표 예정일

키는 요청 주소에 들어가므로 오류 메시지나 로그에 주소를 남기지 않는다.
"""
import asyncio
import json
from datetime import date as Date
from datetime import timedelta
from urllib.parse import quote, urlencode

from briefing.collect.feeds import fetch
from briefing.config import env
from briefing.models import Event

ECOS = "https://ecos.bok.or.kr/api/StatisticSearch/{key}/json/kr/1/100/{table}/D/{start}/{end}/{item}"
ECOS_SERIES = [  # (통계표, 항목, 이름, 금리 여부)
    ("722Y001", "0101000", "한은 기준금리", True), ("817Y002", "010200000", "국고채 3년", True),
    ("817Y002", "010210000", "국고채 10년", True), ("731Y001", "0000001", "원/달러(매매기준율)", False),
]
INDEX = "https://apis.data.go.kr/1160100/GetMarketIndexInfoService_V3/getStockMarketIndex_V3"
GOLD = "https://apis.data.go.kr/1160100/GetGeneralProductInfoService_V3/getGoldPriceInfo_V3"
DART_LIST = "https://opendart.fss.or.kr/api/list.json"
DART_VIEW = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo="
# 돈·지배구조가 움직이는 공시만
DART_WORDS = ("단일판매", "공급계약", "유상증자결정", "전환사채권발행결정", "신주인수권부사채", "회사합병", "회사분할",
              "타법인주식", "영업양수", "영업양도", "최대주주변경", "자기주식취득결정", "신규시설투자", "회생절차", "부도")
MAX_FILINGS = 15
FRED_DATES = "https://api.stlouisfed.org/fred/releases/dates"
RELEASES = {  # FRED 발표 이름 → 한국어
    "Consumer Price Index": "미국 소비자물가(CPI) 발표",
    "Producer Price Index": "미국 생산자물가(PPI) 발표",
    "Employment Situation": "미국 고용보고서 발표",
    "Gross Domestic Product": "미국 GDP 발표",
    "Personal Income and Outlays": "미국 개인소득·PCE 물가 발표",
    "Advance Monthly Sales for Retail and Food Services": "미국 소매판매 발표",
}


async def _json(url: str, fetcher) -> dict:
    data = await asyncio.wait_for((fetcher or fetch)(url), timeout=30)
    return json.loads(data.decode("utf-8-sig"))


def _line(name: str, is_rate: bool, rows: list[tuple[str, float]]) -> str:
    """rows는 (YYYYMMDD, 값). 가장 최근 값과 직전 값을 비교한다."""
    rows = sorted(rows)
    if len(rows) < 2:
        raise ValueError("값이 부족합니다")
    (_, before), (day, now) = rows[-2:]
    day = f"{day[:4]}-{day[4:6]}-{day[6:]}"
    if is_rate:
        return f"{name}: {now:.2f}% ({(now - before) * 100:+.0f}bp, {day} 기준)"
    return f"{name}: {now:,.2f} ({(now - before) / before * 100:+.2f}%, {day} 기준)"


def _items(data: dict) -> list[dict]:
    body = data.get("response", data)["body"]
    return (body.get("items") or {}).get("item") or []


async def _safe(name: str, job) -> str:
    try:
        return await job
    except Exception:
        return f"{name}: 가져오지 못함"


async def korea_lines(today: str, fetcher=None) -> list[str]:
    """키가 있는 국내 수치만 돌려준다."""
    end = Date.fromisoformat(today)
    start = (end - timedelta(days=20)).strftime("%Y%m%d")
    jobs = []

    async def ecos(table, item, name, is_rate):
        url = ECOS.format(key=quote(env("ECOS_API_KEY"), safe=""), table=table, start=start,
                          end=end.strftime("%Y%m%d"), item=item)
        rows = (await _json(url, fetcher))["StatisticSearch"]["row"]
        return _line(name, is_rate, [(r["TIME"], float(r["DATA_VALUE"])) for r in rows])

    async def portal(url, name, params, pick, key):
        key = key if "%" in key else quote(key, safe="")  # 인코딩된 키를 넣었으면 그대로
        query = urlencode({"resultType": "json", "numOfRows": 100, "beginBasDt": start, **params})
        rows = [r for r in _items(await _json(f"{url}?serviceKey={key}&{query}", fetcher)) if pick(r)]
        return _line(name, False, [(r["basDt"], float(r["clpr"])) for r in rows])

    if env("ECOS_API_KEY"):
        jobs += [_safe(name, ecos(table, item, name, is_rate)) for table, item, name, is_rate in ECOS_SERIES]
    if env("DATA_GO_KR_KEY"):
        for index in ("코스피", "코스닥"):
            jobs.append(_safe(index, portal(INDEX, index, {"idxNm": index}, lambda r, i=index: r.get("idxNm") == i,
                                            env("DATA_GO_KR_KEY"))))
    gold_key = env("DATA_GO_KR_GOLD_KEY") or env("DATA_GO_KR_KEY")  # 서비스마다 키가 다를 때
    if gold_key:
        jobs.append(_safe("금(원/g)", portal(GOLD, "금(원/g)", {}, lambda r: "1kg" in r.get("itmsNm", ""), gold_key)))
    return list(await asyncio.gather(*jobs))


async def dart_filings(today: str, fetcher=None) -> list[Event]:
    """어제·오늘 접수된 상장사(코스피·코스닥) 주요 공시."""
    key = env("DART_API_KEY")
    if not key:
        return []
    end = Date.fromisoformat(today)
    found = []
    for market in ("Y", "K"):
        for page in range(1, 6):
            query = urlencode({"crtfc_key": key, "bgn_de": (end - timedelta(days=1)).strftime("%Y%m%d"),
                               "end_de": end.strftime("%Y%m%d"), "corp_cls": market,
                               "page_no": page, "page_count": 100})
            data = await _json(f"{DART_LIST}?{query}", fetcher)
            if data.get("status") == "013":  # 조회된 자료 없음
                break
            if data.get("status") != "000":
                raise ValueError(f"DART 오류 코드 {data.get('status')}")
            for row in data.get("list", []):
                report = " ".join(row.get("report_nm", "").split())
                if any(word in report for word in DART_WORDS) and "정정" not in report:
                    day = row["rcept_dt"]
                    found.append(Event(date=f"{day[:4]}-{day[4:6]}-{day[6:]}",
                                       title=f"{row['corp_name']} · {report}"[:200],
                                       sources=[DART_VIEW + row["rcept_no"]]))
            if page >= int(data.get("total_page", 1)):
                break
    found.sort(key=lambda e: e.date, reverse=True)
    return found[:MAX_FILINGS]


async def release_calendar(today: str, fetcher=None, days: int = 14) -> list[Event]:
    """앞으로 days일 안의 미국 주요 지표 발표일."""
    key = env("FRED_API_KEY")
    if not key:
        return []
    start = Date.fromisoformat(today)
    query = urlencode({"api_key": key, "file_type": "json", "include_release_dates_with_no_data": "true",
                       "realtime_start": today, "realtime_end": (start + timedelta(days=days)).isoformat(),
                       "sort_order": "asc", "order_by": "release_date", "limit": 1000})
    data = await _json(f"{FRED_DATES}?{query}", fetcher)
    events = {}
    for row in data["release_dates"]:
        title = RELEASES.get(row.get("release_name"))
        if title and today < row.get("date", "") <= (start + timedelta(days=days)).isoformat():
            events[(row["date"], title)] = Event(date=row["date"], title=title,
                                                 sources=[f"https://fred.stlouisfed.org/release?rid={row['release_id']}"])
    return [events[k] for k in sorted(events)]
