from briefing.ports import ExternalStep
from briefing.tools.notion import NotionStep
from briefing.tools.sheets import SheetsStep
from briefing.tools.slack import SlackStep


def build_steps() -> list[ExternalStep]:
    """실행 순서. Slack은 Notion 주소를 쓰고 사람에게 알리므로 마지막이다."""
    return [SheetsStep(), NotionStep(), SlackStep()]
