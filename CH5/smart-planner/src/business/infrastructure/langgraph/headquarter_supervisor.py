from typing import Literal
from pydantic import BaseModel, Field
from business.domain.state import PopupHeadquarterState
from shared.core.logger import get_logger
from shared.infra.llm import get_llm

logger = get_logger(__file__)

class HeadquarterDecisionSchema(BaseModel):
    next_division: Literal["fnb_product_team", "FINISH"] = Field(
        description="F&B 상품 개발 및 원가 산정이 필요하면 'fnb_product_team', 최종 스펙이 승인되었으면 'FINISH'를 선택합니다."
    )
    rationale: str = Field(description="총괄 본부장의 의사결정 근거")

def headquarter_supervisor_node(state: PopupHeadquarterState) -> dict:
    """성수동 팝업 프로젝트 전체 비전을 검토하고 부서 단위로 업무를 위임하는 총괄 본부장 노드"""
    llm = get_llm()
    structured_llm = llm.with_structured_output(HeadquarterDecisionSchema)

    has_spec = bool(state.get("final_launch_spec"))
    prompt = f"""
        당신은 성수동 팝업스토어 런칭 TF의 총괄 본부장(Top Supervisor)입니다.
        프로젝트 전사 비전: {state['project_vision']}

        현재 F&B 상품 스펙 보고서 유무: {'승인 완료됨' if has_spec else '미수립'}
        상품 스펙이 없으면 'fnb_product_team'에게 기획을 위임하고, 완성되었으면 'FINISH'를 선택하세요."""

    decision: HeadquarterDecisionSchema = structured_llm.invoke(prompt)
    logger.info("[Top Headquarter] 본부장 지시: %s (근거: %s)", decision.next_division, decision.rationale)

    next_division = decision.next_division
    # 스펙이 이미 있으면 재위임 반복을 막기 위해 FINISH 강제
    if has_spec and next_division != "FINISH":
        logger.info("[Top Headquarter] 스펙이 이미 수립되어 FINISH로 마감합니다.")
        next_division = "FINISH"
    # 스펙 없이 마감하면 빈 결과가 되므로 위임 강제
    elif not has_spec and next_division != "fnb_product_team":
        logger.info("[Top Headquarter] 스펙이 없어 fnb_product_team에게 위임합니다.")
        next_division = "fnb_product_team"

    return {"assigned_division": next_division}
