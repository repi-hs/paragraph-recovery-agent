"""문서 복구 프로젝트의 모델, 자료, 감정별 응대 지침."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent
DOC_FILE = ROOT / "data" / "recovery_policy.txt"
BASE_DATA = ROOT / "data" / "versions_base.json"
RESTORED_DATA = ROOT / "data" / "versions_restored.json"
MODEL = "gemini-3.8-flash"
EMBED_MODEL = "gemini-embedding-001"
TOP_K = 3
AGENT_LIMIT = 12
GRAPH_LIMIT = 24
MAX_CLARIFICATIONS = 2
REQUIRED_ARTICLES = ("1.1", "1.2")

STYLE_RULES = {
    "중립": "복구할 문단 또는 조회·보류 결과부터 간결하게 설명한다. 후속 편집은 다음에 설명한다.",
    "당황": "실수로 당황한 표현을 한 번 짧게 인정하고, 영향이 있는 문단과 바로 할 조치부터 설명한다.",
    "불안": "무엇을 잃을까 걱정하는지 짧게 공감한다. 첫 문장에서 팀원 편집을 보존할 수 있는지 문단 ID와 함께 먼저 안내한다. 겹치는 편집은 보존을 장담하지 말고 확인할 부분을 짚는다.",
}

UNCERTAIN_STYLE = "감정을 단정하지 않고 조회로 확인한 사실과 다음 조치를 안내한다."

QUESTION = "팀 보고서 D001에서 문단을 잘못 덮어썼어. 그 직후 저장본이 V002야. 그 문단만 복구한 모습을 미리 보여 줄래?"
CASES = {
    "neutral": QUESTION,
    "anxious": QUESTION + " 나 때문에 팀원이 나중에 고친 것까지 다 날아가면 어떡하지? 너무 불안해서 손이 떨려.",
    "flustered": QUESTION + " 갑자기 이렇게 되니까 너무 당황해서 어디부터 봐야 할지 모르겠어.",
    "uncertain": QUESTION + " 안심이 되기도 하고 걱정도 돼서 내가 지금 어떤 기분인지 잘 모르겠어.",
    "missing": QUESTION.replace("D001", "D999"),
    "unknown": "프린터 무선 연결 비밀번호를 다시 설정해 줄래?",
    "restored": QUESTION,
}
