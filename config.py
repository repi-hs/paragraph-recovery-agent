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
    "불안": "걱정의 대상을 짚고, 보존할 수 있는 팀원 편집과 확인이 필요한 부분부터 설명한다.",
}

UNCERTAIN_STYLE = "감정을 단정하지 않고 조회로 확인한 사실과 다음 조치를 안내한다."

QUESTION = "D001 문서의 V002가 사고 직후 저장본입니다. 잘못 덮어쓴 문단의 부분 복구 미리보기를 만들어 주세요."
CASES = {
    "neutral": QUESTION,
    "anxious": QUESTION + " 팀원이 나중에 고친 내용까지 사라질까 봐 불안해요.",
    "flustered": QUESTION + " 너무 당황해서 어디부터 확인해야 할지 모르겠어요.",
    "uncertain": QUESTION + " 안심이 되는 것 같기도 하고 걱정이 되는 것 같기도 해서 제 기분을 잘 모르겠어요.",
    "missing": QUESTION.replace("D001", "D999"),
    "unknown": "프린터의 무선 연결 비밀번호를 재설정해 주세요.",
    "restored": QUESTION,
}
