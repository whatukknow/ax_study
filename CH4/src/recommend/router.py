import asyncio

from fastapi import APIRouter

from shared.core.schemas import APIResponse
from src.recommend import hybrid, personalize
from src.recommend.schemas import (CatalogSyncResult, HybridSearchRequest, HybridSearchResult,
                                   PersonalizedRequest, PersonalizedResult)

router = APIRouter(prefix="/v1/recommend", tags=["recommend"])


@router.post("/catalog/sync", response_model=APIResponse[CatalogSyncResult])
async def catalog_sync():
    return APIResponse.ok(await asyncio.to_thread(hybrid.sync_catalog))


@router.post("/search/hybrid", response_model=APIResponse[HybridSearchResult])
async def search_hybrid(req: HybridSearchRequest):
    hits = await asyncio.to_thread(hybrid.hybrid_search, req)
    return APIResponse.ok(HybridSearchResult(query=req.query, results=hits))


@router.post("/personalized", response_model=APIResponse[PersonalizedResult])
async def personalized(req: PersonalizedRequest):
    return APIResponse.ok(await asyncio.to_thread(personalize.personalize, req))
