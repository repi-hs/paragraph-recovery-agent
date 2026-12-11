"""가상 문서의 실행 경로, 요청 분류와 감정별 응대 순서."""

from pathlib import Path
import re
from typing import Literal
from unicodedata import normalize


ROOT = Path(__file__).resolve().parent
DOC_FILE = ROOT / "data" / "recovery_policy.txt"
BASE_DATA = ROOT / "data" / "versions_base.json"
RESTORED_DATA = ROOT / "data" / "versions_restored.json"
NORMAL_QUESTION = "협업 문서 D001 V002 문단을 잘못 덮어썼어요. 부분 복구 범위와 편집 겹침 기준을 알려 주세요."
CASES = {
    "neutral": NORMAL_QUESTION,
    "flustered": NORMAL_QUESTION + " 너무 당황했어요.",
    "anxious": NORMAL_QUESTION + " 팀원 편집까지 사라질까 봐 불안해요.",
    "missing": NORMAL_QUESTION.replace("D001", "D999"),
    "unknown": "D001 V002 프린터 무선 연결 비밀번호는 어떻게 재설정하나요?",
    "restored": NORMAL_QUESTION,
}
EMOTION_CUES = {
    "당황": r"(?<![가-힣])(?:당황|막막|큰\s*일|멘붕|어쩌지)",
    "불안": r"(?<![가-힣])(?:불안|걱정|조마조마|마음이\s*놓이지\s*않)",
}
STYLE_RULES = {
    "중립": ("impact", "preserve", "action"),
    "당황": ("impact", "action", "preserve"),
    "불안": ("preserve", "impact", "action"),
}
REQUIRED_ARTICLES = {"1.1", "1.2"}

QuestionPurpose = Literal["recovery", "comparison", "snapshot", "policy", "history", "unsupported"]

_DOCUMENT_CONTEXT = re.compile(r"문단|단락|문장|문서|보고서|회의록|본문|팀원|편집|덮어\s*(?:쓰|썼|쓴|써|씌)")
_ACCIDENT = re.compile(r"덮어\s*(?:쓰|썼|쓴|써|씌)|사고\s*(?:전|직후|가)|잘못\s*(?:편집|수정|바꿨|저장|지웠)")
_RECOVERY_TERM = re.compile(r"복구|복원|원복|되살|되돌|살려|되찾|미리\s*보기|원래\s*(?:대로|내용)")
_BEFORE_STATE = (
    r"(?:사고\s*(?:이전|전)|(?:덮어\s*쓰기|편집|수정)\s*전)"
    r"\s*(?:의\s*)?(?:(?:상태|내용|문장|문단|본문)\s*)?으?로"
)
_RECOVERY_ACTION = re.compile(
    r"(?:복구|복원|원복)\s*(?:를\s*)?(?:해\s*(?:보|봐|주|줘|줄|[.?!]?$)|하고\s*싶|할\s*수|가능|부탁)"
    r"|되살(?:려(?!면)|릴\s*수)|되돌(?:려|리고\s*싶|릴\s*수)|살려\s*(?:줘|주세요)"
    r"|미리\s*보기를?\s*(?:만들|보여|띄워|볼\s*수)|복구\s*(?:초안|안)을?\s*(?:만들|보여)"
    r"|원래\s*(?:대로|내용(?:으로)?)\s*(?:바꿔|돌려)"
    r"|돌려\s*(?:놔|놓(?:아|고\s*싶(?!지)|을\s*수\s*있))"
    rf"|{_BEFORE_STATE}\s*(?:바꿔|돌려)\s*(?:줘|주세요|달라|줄\s*(?:래|수\s*있)|(?=[.!?]|$))"
)
_PREVIEW_ACTION = re.compile(
    r"미리\s*보기(?:로|를|는)?\s*[,，]?\s*"
    r"(?:(?:승인|거절|반려)(?:은|는)?\s*하지\s*말고\s*)?(?:먼저\s*)?(?:만들|보여|띄워|볼\s*수)"
)
_NEGATED_VERB = r"(?:(?:지(?:는|도)?|진)\s*(?:마|말|않)|면\s*안\s*(?:돼|되))"
_NEGATED_ACTION = r"(?:서는|선)\s*안\s*(?:돼|되)"
RESTORE_NEGATION = (
    rf"(?:되돌리|되살리|돌려\s*놓){_NEGATED_VERB}"
    rf"|(?:되돌려|되살려|돌려\s*(?:놔|놓아)){_NEGATED_ACTION}"
    rf"|돌려\s*(?:놔|놓아)\s*주{_NEGATED_VERB}"
    r"|돌려\s*놓고\s*싶지\s*않"
    rf"|{_BEFORE_STATE}\s*(?:바꾸|돌리|(?:바꿔|돌려)\s*주){_NEGATED_VERB}"
    rf"|{_BEFORE_STATE}\s*(?:바꿔|돌려){_NEGATED_ACTION}"
)
_RECOVERY_NEGATION = re.compile(
    r"(?:복구|복원|원복)(?:는|를|도|을)?\s*(?:(?:일단|우선|지금은|당장은|잠깐)\s*)?"
    r"(?:하(?:지(?:는|도)?|진)\s*(?:마|말|않)|하면\s*안\s*(?:돼|되)"
    r"|말고|없이|대신|보류|중단|안\s*(?:하|해|할)|(?:할\s*)?(?:필요|생각)(?:은|가)?\s*없)"
    rf"|{RESTORE_NEGATION}"
    r"|미리\s*보기(?:는|를|도)?\s*(?:(?:일단|우선|지금은|당장은|잠깐)\s*)?"
    r"(?:없이|말고|대신|보류|필요(?:는|가)?\s*없|(?:만들|보여\s*주|띄우)지\s*(?:마|말|않))"
)
_READ_ONLY = re.compile(
    r"읽기\s*전용|(?:조회|열람|비교|확인|차이|변경\s*점)\s*만|(?:가능\s*여부|할\s*수\s*있는지)만"
    r"|(?:바뀐|달라진|수정된|변경된)\s*(?:곳|부분|문단|내용)만"
    r"|(?:바뀌었|달라졌|변했|(?:변경|수정|편집)\s*(?:됐|되었))\s*는지\s*만"
)
_REQUEST_IDS = re.compile(
    r"(?<![a-z0-9])[dv]\s*-?\s*[0-9]+(?![a-z0-9])"
    r"(?:에서|이랑|은|는|이|가|을|를|의|에|로|과|와|랑)?",
    re.IGNORECASE,
)
_DOCUMENT_ID = re.compile(r"(?<![a-z0-9])d\s*-?\s*[0-9]+(?![a-z0-9])", re.IGNORECASE)
_PARAGRAPH_ID = re.compile(r"(?<![a-z0-9])p\s*-?\s*[0-9]+(?![a-z0-9])", re.IGNORECASE)
_SCOPED_PARAGRAPH = re.compile(
    rf"{_PARAGRAPH_ID.pattern}\s*(?:문단|단락)?(?:에는|에|은|는|을|를|만)?\s*$",
    re.IGNORECASE,
)
_PARAGRAPH_CONTENT = re.compile(r"내용|본문|문구|텍스트|뭐(?:야|라고)|무슨")
_VERSION_ID = re.compile(r"(?<![a-z0-9])v\s*-?\s*[0-9]+(?![a-z0-9])", re.IGNORECASE)
_LATEST_SNAPSHOT = re.compile(r"(?:최신|현재|마지막|최근)(?:에)?\s*(?:저장(?:한|된)?\s*)?(?:본|버전)")
_SNAPSHOT_SOURCE = re.compile(r"저장본|버전|판본|원문")
_SNAPSHOT_CONTENT = re.compile(r"내용|본문|문구|텍스트|원문|전문|전체|보여|읽어|열어|뭐라고|적혀|써\s*있|쓰여|담겨")
_BARE_RECOVERY = re.compile(
    r"^(?:(?:이것|이거|지금|그냥|원래대로|다시)\s+)*(?:(?:부분\s*)?(?:복구|복원|원복)"
    rf"|되살려|되돌(?:려|리)|돌려\s*(?:놓|놔)|{_BEFORE_STATE}|미리\s*보기)"
)
_COMPARISON = re.compile(
    r"비교|차이|변경\s*(?:점|사항|내용|여부)|편집\s*(?:내용|내역)|수정\s*내역|후속\s*(?:편집|수정)"
    r"|바뀐|달라진|달라졌|바뀌었|바뀌었는|달라졌는|변경된|수정된|편집된|겹친|겹치는|변화|변한"
    r"|(?:변경|수정|편집)\s*(?:됐|되었)|덮어\s*쓴|고친\s*(?:곳|부분|내용)|손댄\s*(?:곳|부분|문단)"
    r"|(?:뭐|누가|무엇|어디|어떤\s*(?:문단|부분))(?:가|을|를|이)?\s*(?:변했|고쳤|수정했|편집했|덮어\s*썼)"
)
_BARE_COMPARISON = re.compile(
    r"^(?:(?:혹시|지금|현재|이전과|그\s*이후|확인해서)\s+)*"
    r"(?:사고|덮어\s*쓴|뭐가|어디|어떤|어느|바뀐|달라진|차이|변경|비교|수정\s*내역)"
)
_HISTORY = re.compile(
    r"(?:가장\s*)?(?:최신|현재|마지막|최근)(?:에)?\s*(?:저장(?:한|된)?\s*)?(?:본|버전)(?!의)"
    r"|(?:저장|변경|편집|수정|판본|버전)\s*(?:이력|기록|목록|리스트)"
    r"|(?:버전|판본)(?:은|이|을)?\s*(?:몇\s*개|뭐가|무엇이|시간\s*순)"
    r"|(?:언제|몇\s*시에)\s*(?:저장|수정|편집)"
)
_DOCUMENT_CATALOG = re.compile(
    r"문서\s*(?:목록|리스트)|조회\s*(?:가능한|할\s*수\s*있는)\s*문서"
    r"|(?:어떤|무슨|어느)\s*(?:가상\s*)?문서(?:를|가|들이?)?\s*(?:조회|열(?:어|람)|있|볼)"
)
_APPROVAL = re.compile(r"승인|거절|반려|승낙|검토\s*(?:상태|결과)")
_BARE_APPROVAL = re.compile(
    r"^(?:(?:어떻게|혹시|그럼|여기서)\s*)*(?:승인|거절|반려|승낙|검토)"
    r"(?:\s*[.!?]?$|(?:은|는|을|를|이|가|의)?\s*"
    r"(?:하면|하는|할\s*(?:수|때)|하려면|해\s*(?:도|야)|해요|하나요|해야|방법|절차|뭐|뜻|어떻게|후)"
    r"|\s*(?:과|와|/|·)\s*(?:승인|거절|반려|승낙))"
)
_APPROVAL_CONDITION = re.compile(
    r"(?:승인|거절|반려|승낙)(?:을|를)?\s*(?:하면|할\s*때|했을\s*때|한\s*뒤|후|시(?![가-힣]))"
)
_EXTERNAL_APPROVAL_CONTEXT = re.compile(
    r"카드|결제|예약|송금|이체|가맹점|신용|거래|환불|승차권|항공권|프린터"
)
_RECOVERY_APPROVAL = re.compile(r"(?:복구|복원|원복|미리\s*보기).{0,18}(?:승인|거절|반려|승낙)")
_ARTICLE_NUMBER = re.compile(r"(?<![a-zA-Z0-9.])[0-9]+\.[0-9]+(?![a-zA-Z0-9.])")
_ARTICLE_CONTEXT = re.compile(r"조항|규정|지침|정책|항목|(?:[0-9]+[.][0-9]+)\s*(?:조|항|절)")
_BARE_ARTICLE = re.compile(
    r"^\s*(?:제\s*)?[0-9]+\.[0-9]+(?:\s*(?:[,/·~와과]|이랑|랑|하고|및)\s*[0-9]+\.[0-9]+)*"
    r"\s*(?:에는|은|는|가|의|를|을)?\s*(?:정확히\s*|무슨\s*|어떤\s*)?"
    r"(?:내용|뭐|쓰여|설명|알려|말해|뜻)"
)
_OVERLAP = re.compile(r"겹(?:치|침|친|쳤)|충돌|동일\s*문단|같은\s*문단")
_BARE_OVERLAP = re.compile(r"^(?:겹치|겹침|겹쳤|충돌)")
_POLICY_MARKER = re.compile(
    r"기준|규칙|지침|규정|절차|원칙|도구\s*사용법|(?:무슨|어떤)\s*경우|무엇을\s*기준"
    r"|(?:겹치|충돌하|덮어쓰|잘못\s*수정하)(?:면|을\s*때|는\s*경우)"
    r"|(?:복구|복원|원복|되돌리|되살리)(?:하는|는)?\s*(?:방법|범위|법)"
)
_RECOVERY_SCOPE = re.compile(
    r"(?:복구|복원|원복|되돌리|되살리)(?:의|하는|는)?\s*(?:범위|기준|절차|방법|법)"
)
_NEGATION_BEFORE = re.compile(r"(?<![가-힣])안\s*$")
_NEGATION_AFTER = re.compile(
    r"^(?:(?:하|되|돼|스럽)?(?:지(?:는|도)?|진)\s*(?:않|안|못)"
    r"|(?:은|는|이|가|도)?\s*(?:없|아니|아닌|아닙|안\s*(?:하|해|돼|되|났))"
    r"|(?:한|하는|되는|된|스럽다는|스러운)?\s*(?:건|게|것은|것이)\s*(?:아니|아닌|아닙|없))"
)
_EMOTION_PREFIX = re.compile(
    r"(?:(?:너무|정말|진짜|완전|조금|살짝|좀|무척|매우|많이|몹시|지금|솔직히|별로|전혀|안)\s*)*"
    r"(?:[^,.!?]{0,65}(?:사라질|지워질|날아갈|없어질|잃을|날릴)\s*까\s*봐\s*)?"
)
_EMOTION_ENDING = re.compile(
    r"[가-힣]*(?:\s+(?:아니|없|않|됐|돼|되|나|났|중|안|건|게|것|가|한|했다|합니다)[가-힣]*){0,4}"
)
_SENTENCE_BREAK = re.compile(r"(?<=[.!?。！？])\s+|[\r\n]+")
_SUFFIX_BREAK = re.compile(r"[,，]\s*|(?<=[요죠다])\s+")
_WORK_REFERENCE = re.compile(r"문단|단락|문서|보고서|본문|저장본|사고\s*(?:전|직후)")


def is_document_catalog(query: str) -> bool:
    """문서 ID별 이력 대신 조회할 수 있는 문서 전체 목록을 묻는지 확인한다."""
    return bool(_DOCUMENT_CATALOG.search(normalize("NFKC", query)))


def requests_latest_snapshot(query: str) -> bool:
    """단일 본문 조회에 최신 저장본이 명시되어 있는지 확인한다."""
    return bool(_LATEST_SNAPSHOT.search(normalize("NFKC", query)))


def requested_policy_articles(query: str) -> tuple[str, ...]:
    """질의가 명시한 조항 번호를 중복 제거한 원래 순서로 반환한다."""
    query = normalize("NFKC", query)
    if not (_ARTICLE_CONTEXT.search(query) or _BARE_ARTICLE.match(query)):
        return ()
    return tuple(dict.fromkeys(_ARTICLE_NUMBER.findall(query)))


def is_external_approval(query: str) -> bool:
    """결제·예약 등의 승인과 문단 복구 미리보기의 승인을 구별한다."""
    return bool(
        _APPROVAL.search(query)
        and _EXTERNAL_APPROVAL_CONTEXT.search(query)
        and not _RECOVERY_APPROVAL.search(query)
    )


def read_only_requested(query: str) -> bool:
    if _READ_ONLY.search(query):
        return True
    denials = list(_RECOVERY_NEGATION.finditer(query))
    if not denials:
        return False
    for denial in denials:
        if not _SCOPED_PARAGRAPH.search(query[:denial.start()]):
            return True
    return _RECOVERY_ACTION.search(query, denials[-1].end()) is None


def policy_topics(query: str) -> tuple[str, ...]:
    """표현이 달라도 검색에 쓸 복구 지침의 공통 주제를 찾는다."""
    topics = []
    if _OVERLAP.search(query):
        topics.append("overlap")
    if _APPROVAL.search(query):
        topics.append("approval")
    if _RECOVERY_SCOPE.search(query) or (
        not topics and (_RECOVERY_TERM.search(query) or _ACCIDENT.search(query))
    ):
        topics.append("scope")
    return tuple(topics)


def classify_question(query: str, *, has_ids: bool) -> QuestionPurpose:
    """문서의 실제 조회·복구 요청과 일반 지침 문의를 구별한다."""
    query = normalize("NFKC", query).strip()
    has_paragraph = bool(_PARAGRAPH_ID.search(query))
    about_document = has_paragraph or bool(_DOCUMENT_CONTEXT.search(query))
    recovery_topic = bool(_RECOVERY_TERM.search(query))
    recovery_action = bool(_RECOVERY_ACTION.search(query) or _PREVIEW_ACTION.search(query))
    without_ids = _REQUEST_IDS.sub(" ", query).strip()
    bare_recovery = bool(_BARE_RECOVERY.match(without_ids))
    comparison_context = about_document or (has_ids and _BARE_COMPARISON.match(without_ids))
    compares = bool(_COMPARISON.search(query))
    snapshot = bool(
        (has_paragraph or about_document or _SNAPSHOT_SOURCE.search(query))
        and (_VERSION_ID.search(query) or requests_latest_snapshot(query))
        and _SNAPSHOT_CONTENT.search(query)
    )

    if is_external_approval(query):
        return "unsupported"
    if requested_policy_articles(query):
        return "policy"
    if is_document_catalog(query):
        return "history"
    if read_only_requested(query):
        if compares and (comparison_context or has_ids):
            return "comparison"
        if snapshot:
            return "snapshot"
        if _READ_ONLY.search(query) and (about_document or has_ids):
            return "comparison"
        return "unsupported"
    approval_context = _APPROVAL.search(query) and (
        recovery_topic or about_document or _BARE_APPROVAL.match(without_ids)
    )
    if approval_context and (not recovery_action or _APPROVAL_CONDITION.search(query)):
        return "policy"
    if recovery_action and (about_document or bare_recovery):
        return "recovery"
    if has_ids and recovery_topic and _ACCIDENT.search(query):
        return "recovery"

    mentions_overlap = bool(_OVERLAP.search(query)) and (
        about_document or recovery_topic or bool(_BARE_OVERLAP.match(without_ids))
    )
    recovery_context = recovery_topic and (about_document or bare_recovery)
    if _POLICY_MARKER.search(query) and (mentions_overlap or recovery_context or _ACCIDENT.search(query)):
        return "policy"
    if comparison_context and compares:
        return "comparison"
    if snapshot:
        return "snapshot"
    if has_paragraph and _PARAGRAPH_CONTENT.search(query):
        return "comparison"
    if _HISTORY.search(query) and (about_document or _DOCUMENT_ID.search(query) or _HISTORY.match(without_ids)):
        return "history"
    if recovery_context:
        return "recovery"
    if mentions_overlap:
        return "policy"
    return "unsupported"


def _emotion_only(sentence: str) -> bool:
    phrase = sentence.strip().rstrip(".!?。！？").strip()
    if (
        _REQUEST_IDS.search(phrase)
        or _PARAGRAPH_ID.search(phrase)
        or _WORK_REFERENCE.search(phrase)
        or _RECOVERY_ACTION.search(phrase)
    ):
        return False
    for pattern in EMOTION_CUES.values():
        for match in re.finditer(pattern, phrase):
            if (
                _EMOTION_PREFIX.fullmatch(phrase[:match.start()])
                and _EMOTION_ENDING.fullmatch(phrase[match.end():])
            ):
                return True
    return False


def analyze_emotion(query: str) -> tuple[str, bool, str]:
    """감정 라벨, 서로 다른 긍정 단서의 공존 여부, 독립 감정 문장을 제외한 질의를 반환한다."""
    query = normalize("NFKC", query)
    found = set()
    for emotion, pattern in EMOTION_CUES.items():
        for match in re.finditer(pattern, query):
            prefix = query[:match.start()]
            suffix = query[match.end():]
            if not (_NEGATION_BEFORE.search(prefix) or _NEGATION_AFTER.match(suffix)):
                found.add(emotion)
                break

    sentences = [
        sentence for sentence in _SENTENCE_BREAK.split(query.strip()) if not _emotion_only(sentence)
    ]
    if sentences:
        last = sentences[-1]
        for boundary in _SUFFIX_BREAK.finditer(last):
            if _emotion_only(last[boundary.end():]):
                sentences[-1] = last[:boundary.start()].rstrip()
                break
    label = next(iter(found)) if len(found) == 1 else "중립"
    return label, len(found) > 1, " ".join(sentences)
