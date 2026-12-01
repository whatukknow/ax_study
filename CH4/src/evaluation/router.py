from fastapi import APIRouter

from shared.core.schemas import APIResponse
from src.evaluation.golden_qa import build_golden_qa
from src.evaluation.regression import evaluate_mode, run_regression
from src.evaluation.schemas import GoldenQA, RegressionReport, RegressionRequest, RunRequest, RunResult

router = APIRouter(prefix="/v1/evaluations", tags=["evaluations"])


@router.get("/dataset", response_model=APIResponse[list[GoldenQA]])
async def get_dataset():
    return APIResponse.ok(build_golden_qa())


@router.post("/run", response_model=APIResponse[RunResult])
async def run(req: RunRequest):
    return APIResponse.ok(await evaluate_mode(req.mode, req.top_k, req.limit))


@router.post("/regression", response_model=APIResponse[RegressionReport])
async def regression(req: RegressionRequest | None = None):
    req = req or RegressionRequest()
    return APIResponse.ok(await run_regression(req.top_k, req.limit))
