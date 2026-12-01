"""data/korean_products.json 에서 결정적으로 Golden QA 평가셋을 만든다."""
import json
import random

from shared.core.config import settings
from shared.core.exceptions import NotFoundError
from src.evaluation.schemas import GoldenQA


def load_products() -> list[dict]:
    path = settings.data_dir / "korean_products.json"
    if not path.exists():
        raise NotFoundError("data/korean_products.json 이 없습니다. 서버를 먼저 기동하세요.")
    return json.loads(path.read_text(encoding="utf-8"))


def _spec_line(p: dict) -> str:
    return ", ".join(f"{k}={v}" for k, v in p["specs"].items())


def build_golden_qa() -> list[GoldenQA]:
    products = load_products()
    rnd = random.Random(7)
    laptops = [p for p in products if p["category"] == "노트북"]
    items: list[GoldenQA] = []

    # exact_keyword: 모델코드로 정확 조회
    for i, p in enumerate(rnd.sample(laptops, 4), 1):
        items.append(GoldenQA(
            id=f"G-EK-{i}", query_type="exact_keyword",
            question=f"{p['model_code']} 모델의 가격과 사양을 알려줘",
            ground_truth=f"{p['name']}의 가격은 {p['price']:,}원이며 사양은 {_spec_line(p)}입니다.",
            reference_ids=[p["id"]]))

    # single_hop: 제품 하나의 속성
    for i, p in enumerate(rnd.sample(laptops, 3), 1):
        items.append(GoldenQA(
            id=f"G-SH-{i}", query_type="single_hop",
            question=f"{p['brand']} 노트북 {p['model_code']}의 CPU와 RAM은 무엇인가요?",
            ground_truth=f"{p['model_code']}는 CPU {p['specs']['cpu']}, RAM {p['specs']['ram_gb']}GB 입니다.",
            reference_ids=[p["id"]]))

    # multi_hop: 두 제품 비교
    for i in range(1, 4):
        a, b = rnd.sample(laptops, 2)
        cheaper = a if a["price"] <= b["price"] else b
        items.append(GoldenQA(
            id=f"G-MH-{i}", query_type="multi_hop",
            question=f"{a['model_code']}와 {b['model_code']} 중 더 저렴한 모델은 무엇이고 가격은 얼마인가요?",
            ground_truth=f"{cheaper['model_code']}가 더 저렴하며 가격은 {cheaper['price']:,}원입니다.",
            reference_ids=[a["id"], b["id"]]))
    return items
