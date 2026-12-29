"""수집할 RSS 목록. 매체를 추가·삭제하려면 이 파일만 고치면 된다."""
from typing import NamedTuple


class Source(NamedTuple):
    name: str       # 매체/기관 이름 (같은 이름은 같은 매체로 센다)
    url: str        # RSS/Atom 주소
    official: bool  # 공식 기관 발표 여부


SOURCES = [
    Source("한국은행", "https://www.bok.or.kr/portal/bbs/B0000552/news.rss?menuNo=200690", True),  # 보도자료 전체
    Source("한국은행", "https://www.bok.or.kr/portal/bbs/P0000559/news.rss?menuNo=200690", True),  # 통화정책
    Source("미국 연방준비제도", "https://www.federalreserve.gov/feeds/press_all.xml", True),
    Source("유럽중앙은행", "https://www.ecb.europa.eu/rss/press.html", True),
    Source("한국경제", "https://www.hankyung.com/feed/economy", False),
    Source("한국경제", "https://www.hankyung.com/feed/finance", False),
    Source("한국경제", "https://www.hankyung.com/feed/it", False),
    Source("한국경제", "https://www.hankyung.com/feed/international", False),
    # 금융위원회: 2026-12-29 확인 시 "RSS 서비스 점검 중"(503). 점검이 끝나면 주석을 푼다.
    # Source("금융위원회", "https://www.fsc.go.kr/about/fsc_bbs_rss/?fid=0111", True),
]
