from langgraph.graph import END, START, StateGraph
from business.domain.state import PopupHeadquarterState
from business.infrastructure.langgraph.headquarter_supervisor import headquarter_supervisor_node
from business.infrastructure.langgraph.subgraphs.fnb_team import fnb_team_app
from shared.core.exceptions import SharedException
from shared.core.logger import get_logger

logger = get_logger(__file__)

async def call_fnb_team_subgraph(state: PopupHeadquarterState) -> dict:
    """
    [상태 격리 및 변환 래퍼 노드]
    상위 본부 상태(PopupHeadquarterState) -> 하위 팀 상태(FnbProductTeamState) 변환 호출
    """
    logger.info("[Hierarchy] 총괄 본부장 -> F&B 상품기획팀 서브그래프로 작업 위임")
    sub_input = {"menu_task": state["project_vision"], "recipe_and_costing": ""}
    
    sub_output = await fnb_team_app.ainvoke(sub_input)

    spec = sub_output.get("recipe_and_costing", "")
    # 빈 스펙이면 본부장이 위임을 무한 반복하므로 즉시 실패 처리
    if not spec:
        raise SharedException("F&B 상품기획팀이 빈 결과를 반환했습니다.", status_code=502, error_code="BAD_GATEWAY")

    logger.info("[Hierarchy] F&B 상품기획팀 -> 총괄 본부장 복귀 (recipe_and_costing -> final_launch_spec)")
    return {"final_launch_spec": spec}

def route_division(state: PopupHeadquarterState) -> str:
    return state.get("assigned_division", "FINISH")

def build_hierarchical_popup_graph() -> StateGraph:
    top_builder = StateGraph(PopupHeadquarterState)

    top_builder.add_node("headquarter_supervisor", headquarter_supervisor_node)
    top_builder.add_node("fnb_team_node", call_fnb_team_subgraph)

    top_builder.add_edge(START, "headquarter_supervisor")
    top_builder.add_edge("fnb_team_node", "headquarter_supervisor")

    top_builder.add_conditional_edges(
        "headquarter_supervisor",
        route_division,
        {
            "fnb_product_team": "fnb_team_node",
            "FINISH": END,
        },
    )

    return top_builder
