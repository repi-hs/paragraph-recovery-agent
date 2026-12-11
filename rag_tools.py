"""복구 지침 TXT에서 관련 조항 전문을 검색하는 문서 워커."""

from collections import Counter
from math import log, sqrt
from pathlib import Path
import re
from unicodedata import normalize

from config import DOC_FILE, classify_question, is_external_approval, policy_topics, requested_policy_articles


TOP_K = 3
MIN_SIMILARITY = 0.12

_ARTICLE_START = re.compile(r"(?m)^[ \t]*(\d+\.\d+)[ \t]+")
_CHAPTER_START = re.compile(r"(?m)^[ \t]*제[ \t]*\d+[ \t]*장[ \t]+")
_WORDS = re.compile(r"[가-힣a-z0-9]+")
_VERSION_OR_DOCUMENT_ID = re.compile(r"(?<![a-z0-9])[dv]\s*-?\s*[0-9]+(?![a-z0-9])", re.IGNORECASE)
_VERSION_REQUESTS = {"recovery", "comparison"}
_VERSION_QUERY = "사고 전 버전 사고 직후 버전 최신 버전 문단 ID 부분 복구 범위 후속 편집 겹침 판단 기준"
_POLICY_TOPIC_QUERIES = {
    "scope": "문단을 덮어쓴 경우 부분 복구 범위 사고 전 버전 복구 후보",
    "overlap": "편집 겹침 판단 기준 후속 편집 동일 문단 미리보기 보류 팀원 확인",
    "approval": "미리보기 승인 거절 검토 상태 기록",
}


def split_articles(text: str) -> list[tuple[str, str]]:
    """스타터와 같이 번호가 붙은 조항을 다음 조항 직전까지 보존한다."""
    starts = list(_ARTICLE_START.finditer(text))
    if not starts:
        raise ValueError("복구 지침에 '1.1 조항 이름' 형식의 조항이 필요합니다.")

    articles = []
    for index, start in enumerate(starts):
        end = starts[index + 1].start() if index + 1 < len(starts) else len(text)
        content = _CHAPTER_START.split(text[start.start():end], maxsplit=1)[0].strip()
        articles.append((start.group(1), content))
    return articles


def _bigrams(text: str) -> Counter[str]:
    words = _WORDS.findall(normalize("NFKC", text).casefold())
    return Counter(word[index:index + 2] for word in words for index in range(len(word) - 1))


def _unit_vector(
    terms: Counter[str], idf: dict[str, float], unseen_idf: float
) -> dict[str, float]:
    weights = {term: count * idf.get(term, unseen_idf) for term, count in terms.items()}
    magnitude = sqrt(sum(weight ** 2 for weight in weights.values()))
    return {term: weight / magnitude for term, weight in weights.items()} if magnitude else {}


def search_policy(
    query: str, path: Path | None = None, *, purpose: str | None = None
) -> list[dict[str, str]]:
    """명시한 조항을 찾거나 문자 2-gram TF-IDF 검색으로 관련 조항을 찾는다."""
    query = normalize("NFKC", query)
    if is_external_approval(query):
        return []
    numbers = requested_policy_articles(query) if purpose in (None, "policy") else ()
    limit = TOP_K
    if purpose in _VERSION_REQUESTS:
        detected = classify_question(query, has_ids=bool(_VERSION_OR_DOCUMENT_ID.search(query)))
        if detected not in _VERSION_REQUESTS:
            return []
        # 복구와 비교에서는 입력 표현에 관계없이 세 버전의 비교 기준을 검색한다.
        query = _VERSION_QUERY
    elif purpose == "policy":
        if classify_question(query, has_ids=bool(_VERSION_OR_DOCUMENT_ID.search(query))) != "policy":
            return []
        if not numbers:
            topics = policy_topics(query)
            if topics:
                query = " ".join(_POLICY_TOPIC_QUERIES[topic] for topic in topics)
                limit = len(topics)
    elif purpose is not None:
        return []

    source = DOC_FILE if path is None else path
    articles = split_articles(source.read_text(encoding="utf-8-sig"))
    if numbers:
        content_by_number = dict(articles)
        return [
            {"source": source.name, "article": number, "text": content_by_number[number]}
            for number in numbers if number in content_by_number
        ]
    article_terms = [_bigrams(content) for _, content in articles]
    document_counts = Counter(term for counts in article_terms for term in counts)
    idf = {
        term: log((1 + len(articles)) / (1 + count)) + 1
        for term, count in document_counts.items()
    }
    # 식별자는 MCP 조회에 쓰이며 지침의 주제를 나타내지 않는다.
    query = _VERSION_OR_DOCUMENT_ID.sub(" ", query)
    unseen_idf = log(1 + len(articles)) + 1
    query_vector = _unit_vector(_bigrams(query), idf, unseen_idf)
    if not query_vector:
        return []

    ranked = []
    for (number, content), terms in zip(articles, article_terms):
        vector = _unit_vector(terms, idf, unseen_idf)
        similarity = sum(weight * vector.get(term, 0.0) for term, weight in query_vector.items())
        if similarity >= MIN_SIMILARITY:
            ranked.append((similarity, {"source": source.name, "article": number, "text": content}))
    ranked.sort(key=lambda result: result[0], reverse=True)
    return [result for _, result in ranked[:limit]]
