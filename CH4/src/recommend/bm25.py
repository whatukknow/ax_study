import json
from functools import lru_cache

from rank_bm25 import BM25Okapi

from shared.core.config import settings
from src.recommend.tokenizer import tokenize


def load_catalog() -> list[dict]:
    path = settings.data_dir / "korean_products.json"
    return json.loads(path.read_text(encoding="utf-8"))


def product_text(p: dict) -> str:
    spec = " ".join(f"{k} {v}" for k, v in p["specs"].items())
    return f"{p['name']} {p['model_code']} {p['brand']} {p['category']} {spec} {p['description']}"


class BM25Index:
    def __init__(self, products: list[dict]):
        self.products = products
        self.bm25 = BM25Okapi([tokenize(product_text(p)) for p in products])

    def search(self, query: str, category: str | None = None, max_price: int | None = None,
               limit: int = 50) -> list[tuple[dict, float]]:
        scores = self.bm25.get_scores(tokenize(query))
        ranked = sorted(zip(self.products, scores), key=lambda x: x[1], reverse=True)
        out = []
        for p, s in ranked:
            if s <= 0:
                break
            if category and p["category"] != category:
                continue
            if max_price is not None and p["price"] > max_price:
                continue
            out.append((p, float(s)))
            if len(out) >= limit:
                break
        return out


@lru_cache
def get_bm25_index() -> BM25Index:
    return BM25Index(load_catalog())
