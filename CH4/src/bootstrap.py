"""서버 시작 시 필요한 샘플 파일(사내 규정 텍스트, 상품 1,000건 JSON)을 자동 준비한다."""
import json
import random

from shared.core.config import settings
from shared.core.logger import get_logger

logger = get_logger(__name__)

POLICIES = {
    "hr_leave.txt": ("hr_leave", "연차휴가 규정", "인사팀", """제1조(연차휴가 부여) 1년간 80% 이상 출근한 직원에게 15일의 유급 연차휴가를 부여한다. 3년 이상 근속한 직원에게는 2년마다 1일씩 가산하여 최대 25일까지 부여한다.

제2조(연차 신청) 연차휴가는 사용 예정일 3일 전까지 사내 인사시스템에 신청하며 팀장의 승인을 받아야 한다. 5일 이상 연속 사용 시에는 7일 전까지 신청한다.

제3조(연차 이월) 사용하지 않은 연차는 다음 해 3월 31일까지 이월할 수 있으며 이월 기간이 지나면 소멸한다. 회사는 미사용 연차에 대해 수당을 지급하지 않는다.

제4조(병가) 업무 외 질병·부상으로 인한 병가는 연 최대 10일까지 유급으로 사용할 수 있으며 3일 이상 사용 시 진단서를 제출해야 한다.

제5조(경조휴가) 본인 결혼 5일, 자녀 결혼 1일, 배우자 출산 10일, 부모·배우자 사망 5일의 경조휴가를 부여한다."""),
    "ga_expense.txt": ("ga_expense", "경비 처리 규정", "총무팀", """제1조(교통비) 업무 목적의 대중교통 이용 요금은 실비로 정산한다. 택시는 오후 10시 이후 야근 귀가 또는 긴급 업무 시에만 사용할 수 있다.

제2조(식대) 야근 식대는 1인당 15,000원 한도 내에서 지원한다. 팀 회식비는 1인당 40,000원을 초과할 수 없으며 사전 승인을 받아야 한다.

제3조(출장비) 국내 출장 시 숙박비는 1박 100,000원, 일비는 30,000원을 지급한다. 해외 출장은 별도의 출장 규정을 따른다.

제4조(경비 정산 기한) 경비는 지출일로부터 30일 이내에 영수증을 첨부하여 정산해야 하며 기한이 지나면 정산이 불가하다.

제5조(법인카드) 법인카드는 업무 목적으로만 사용하며 개인 용도로 사용한 경우 전액 환수하고 징계할 수 있다."""),
    "sec_policy.txt": ("sec_policy", "정보보안 규정", "보안팀", """제1조(비밀번호) 업무 시스템 비밀번호는 12자 이상, 영문·숫자·특수문자를 포함해야 하며 90일마다 변경해야 한다.

제2조(외부 저장매체) USB 등 외부 저장매체의 사용은 원칙적으로 금지하며 업무상 필요 시 보안팀의 사전 승인을 받아야 한다.

제3조(재택근무 보안) 재택근무 시 반드시 회사 VPN을 통해 접속해야 하며 공용 와이파이에서 업무 자료를 열람해서는 안 된다.

제4조(보안 사고 보고) 정보 유출이 의심되는 경우 인지 즉시 1시간 이내에 보안팀에 신고해야 한다.

제5조(생성형 AI 사용) 고객 개인정보와 영업비밀은 외부 생성형 AI 서비스에 입력할 수 없다. 사내 승인된 AI 도구만 업무에 사용한다."""),
}

BRANDS = {
    "노트북": ["LG전자", "삼성전자", "ASUS", "레노버", "HP"],
    "모니터": ["LG전자", "삼성전자", "델", "BenQ"],
    "스마트폰": ["삼성전자", "애플", "샤오미"],
    "태블릿": ["삼성전자", "애플", "레노버"],
    "이어폰": ["삼성전자", "소니", "애플", "젠하이저"],
}
CPUS = ["인텔 코어 i5", "인텔 코어 i7", "인텔 코어 울트라5", "인텔 코어 울트라7", "AMD 라이젠5", "AMD 라이젠7"]
GPUS = ["내장 그래픽", "RTX 4050", "RTX 4060", "RTX 4070"]
RAMS = [8, 16, 32]
STORAGES = [256, 512, 1024]
LINEUPS = ["16ZD90SP", "17Z90SP", "15NT950", "14Z90S", "NT960XFG", "GU605MI", "82XV00", "15S-FQ5"]


def _make_products(n: int = 1000) -> list[dict]:
    rnd = random.Random(42)
    categories = list(BRANDS)
    weights = [0.4, 0.15, 0.2, 0.1, 0.15]
    products, used_codes = [], set()
    for i in range(1, n + 1):
        cat = rnd.choices(categories, weights)[0]
        brand = rnd.choice(BRANDS[cat])
        while True:
            base = rnd.choice(LINEUPS) if cat == "노트북" else f"{cat[:1].upper()}{rnd.randint(100, 999)}X"
            code = f"{base}-KR{rnd.randint(0, 9999):04d}"
            if code not in used_codes:
                used_codes.add(code)
                break
        if cat == "노트북":
            specs = {"cpu": rnd.choice(CPUS), "gpu": rnd.choice(GPUS), "ram_gb": rnd.choice(RAMS),
                     "storage_gb": rnd.choice(STORAGES), "display": f"{rnd.choice([14, 15.6, 16, 17])}인치"}
            price = 700_000 + specs["ram_gb"] * 25_000 + specs["storage_gb"] * 400 + (400_000 if specs["gpu"] != "내장 그래픽" else 0) + rnd.randint(0, 600_000)
        elif cat == "모니터":
            specs = {"display": f"{rnd.choice([24, 27, 32, 34])}인치", "resolution": rnd.choice(["FHD", "QHD", "4K"]), "refresh_hz": rnd.choice([60, 75, 144, 165])}
            price = rnd.randint(150_000, 900_000)
        elif cat == "스마트폰":
            specs = {"ram_gb": rnd.choice([8, 12, 16]), "storage_gb": rnd.choice([128, 256, 512]), "display": f"{rnd.choice([6.1, 6.7, 6.9])}인치"}
            price = rnd.randint(500_000, 1_900_000)
        elif cat == "태블릿":
            specs = {"ram_gb": rnd.choice([6, 8, 12]), "storage_gb": rnd.choice([128, 256, 512]), "display": f"{rnd.choice([10.9, 11, 12.4])}인치"}
            price = rnd.randint(300_000, 1_500_000)
        else:
            specs = {"type": rnd.choice(["무선", "노이즈캔슬링", "오픈형"]), "battery_hours": rnd.choice([6, 8, 24, 30])}
            price = rnd.randint(50_000, 450_000)
        spec_text = ", ".join(f"{k}={v}" for k, v in specs.items())
        products.append({
            "id": f"P{i:04d}",
            "name": f"{brand} {cat} {code}",
            "brand": brand,
            "category": cat,
            "model_code": code,
            "price": int(price // 1000 * 1000),
            "specs": specs,
            "description": f"{brand}의 {cat} {code}. {spec_text}. 사무·학습·콘텐츠 소비에 적합한 제품.",
            "review_summary": rnd.choice(["가볍고 배터리가 오래간다는 평이 많음", "성능 대비 가격이 합리적이라는 후기", "화면이 선명하고 발열이 적다는 평가", "휴대성이 좋아 출장용으로 만족도 높음"]),
        })
    return products


def ensure_sample_files() -> dict:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    policy_dir = settings.data_dir / "policies"
    policy_dir.mkdir(exist_ok=True)
    created = []
    for fname, (doc_id, title, dept, body) in POLICIES.items():
        p = policy_dir / fname
        if not p.exists():
            p.write_text(f"{title}\n\n{body}\n", encoding="utf-8")
            created.append(str(p.relative_to(settings.data_dir)))
    meta = policy_dir / "_meta.json"
    if not meta.exists():
        meta.write_text(json.dumps(
            {f: {"doc_id": d, "title": t, "department": dep} for f, (d, t, dep, _) in POLICIES.items()},
            ensure_ascii=False, indent=2), encoding="utf-8")
    prod = settings.data_dir / "korean_products.json"
    if not prod.exists():
        prod.write_text(json.dumps(_make_products(), ensure_ascii=False, indent=1), encoding="utf-8")
        created.append("korean_products.json")
    logger.info("샘플 파일 준비 완료 (신규 생성: %s)", created or "없음")
    return {"created": created}


def init_collections() -> None:
    from shared.core.vector_store import get_vector_store

    for name in (settings.policy_collection, settings.product_collection):
        try:
            get_vector_store(name)
            logger.info("PGVector 컬렉션 초기화 완료: %s", name)
        except Exception as e:  # DB 미기동이어도 서버는 뜬다 (엔드포인트 호출 시 오류 응답)
            logger.warning("PGVector 컬렉션 초기화 실패(%s): %s", name, e)
