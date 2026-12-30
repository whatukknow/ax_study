"""수집할 RSS 목록. 매체를 추가·삭제하려면 이 파일만 고치면 된다."""
from typing import NamedTuple


class Source(NamedTuple):
    name: str       # 매체/기관 이름 (같은 이름은 같은 매체로 센다)
    url: str        # RSS/Atom 주소
    official: bool  # 공식 기관 발표 여부
    group: str = "경제"  # 후보를 고를 때 분야가 밀리지 않게 하는 묶음


# 2026-12-30 확인: 아래 피드는 모두 읽혔고 robots.txt가 허용한다. 제목·공개 요약·링크만 쓴다.
SOURCES = [
    Source("한국은행", "https://www.bok.or.kr/portal/bbs/B0000552/news.rss?menuNo=200690", True),  # 보도자료 전체
    Source("한국은행", "https://www.bok.or.kr/portal/bbs/P0000559/news.rss?menuNo=200690", True),  # 통화정책
    Source("미국 연방준비제도", "https://www.federalreserve.gov/feeds/press_all.xml", True),
    Source("유럽중앙은행", "https://www.ecb.europa.eu/rss/press.html", True),
    Source("한국경제", "https://www.hankyung.com/feed/economy", False),
    Source("한국경제", "https://www.hankyung.com/feed/finance", False),
    Source("한국경제", "https://www.hankyung.com/feed/it", False),
    Source("한국경제", "https://www.hankyung.com/feed/international", False),
    Source("연합뉴스", "https://www.yna.co.kr/rss/economy.xml", False),
    Source("연합뉴스", "https://www.yna.co.kr/rss/market.xml", False),
    Source("매일경제", "https://www.mk.co.kr/rss/30100041/", False),
    Source("이데일리", "http://rss.edaily.co.kr/finance_news.xml", False),
    # 딜·PEF·M&A
    Source("인베스트조선", "https://www.investchosun.com/rss/", False, "딜"),
    Source("연합인포맥스", "https://news.einfomax.co.kr/rss/allArticle.xml", False, "딜"),
    Source("매일경제", "https://www.mk.co.kr/rss/50200011/", False, "딜"),
    # 부동산
    Source("한국경제", "https://www.hankyung.com/feed/realestate", False, "부동산"),
    Source("매일경제", "https://www.mk.co.kr/rss/50300009/", False, "부동산"),
    Source("이데일리", "http://rss.edaily.co.kr/realestate_news.xml", False, "부동산"),
    # 반도체·AI·로봇
    Source("전자신문", "https://rss.etnews.com/04046.xml", False, "테크"),
    Source("디일렉", "https://www.thelec.kr/rss/allArticle.xml", False, "테크"),
    Source("AI타임스", "https://www.aitimes.com/rss/allArticle.xml", False, "테크"),
    Source("로봇신문", "https://www.irobotnews.com/rss/allArticle.xml", False, "테크"),
    # 바이오·제약
    Source("더바이오", "https://www.thebionews.net/rss/allArticle.xml", False, "바이오"),
    Source("히트뉴스", "https://www.hitnews.co.kr/rss/allArticle.xml", False, "바이오"),
    Source("뉴스MP", "https://www.newsmp.com/rss/allArticle.xml", False, "바이오"),
    # 소비재·유통
    Source("장업신문", "https://www.jangup.com/rss/allArticle.xml", False, "소비재"),
    Source("식품외식경영", "https://www.foodbank.co.kr/rss/allArticle.xml", False, "소비재"),
    # 벤처·스타트업
    Source("벤처스퀘어", "https://www.venturesquare.net/feed", False, "비상장"),
    Source("플래텀", "https://platum.kr/feed", False, "비상장"),
    Source("와우테일", "https://wowtale.net/feed/", False, "비상장"),
    Source("바이라인네트워크", "https://byline.network/feed/", False, "비상장"),
    # 제외: 더벨(robots.txt 차단), 딜사이트·코스인·더브이씨(XML에 DTD가 있어 안전 해석기가 거부),
    #       약업신문(XML 오류)
    # 금융위원회: 2026-12-29 확인 시 "RSS 서비스 점검 중"(503). 점검이 끝나면 주석을 푼다.
    # Source("금융위원회", "https://www.fsc.go.kr/about/fsc_bbs_rss/?fid=0111", True),
]
