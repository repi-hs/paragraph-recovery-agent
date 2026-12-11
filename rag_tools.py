"""조항 단위로 지침을 색인하고 검색 결과와 출처를 반환한다."""

from pathlib import Path
import re

from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_core.vectorstores import InMemoryVectorStore

import config

_ARTICLE = re.compile(r"(?m)^([0-9]+\.[0-9]+)[ \t]+")


class PolicySearch:
    def __init__(self, path: Path, embeddings: Embeddings):
        self.path = path
        self.embeddings = embeddings
        self.documents: dict[str, Document] = {}
        self.store: InMemoryVectorStore | None = None

    def load(self) -> None:
        raw = self.path.read_text(encoding="utf-8-sig")
        matches = list(_ARTICLE.finditer(raw))
        numbers = [m.group(1) for m in matches]
        if not numbers or len(numbers) != len(set(numbers)):
            raise ValueError("지침에는 중복 없는 조항 번호가 필요합니다.")
        self.documents = {}
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(raw)
            text = raw[match.start():end].strip()
            self.documents[match.group(1)] = Document(
                page_content=text,
                metadata={"source": self.path.name, "article": match.group(1)},
            )

    async def search(
        self, query: str, *, exact: tuple[str, ...] = (), include: tuple[str, ...] = (),
    ) -> list[dict]:
        if not self.documents:
            self.load()
        if exact:
            return [self.row(self.documents[article], "조항 번호") for article in exact if article in self.documents]

        if self.store is None:
            self.store = await InMemoryVectorStore.afrom_documents(list(self.documents.values()), self.embeddings)
        ranked = await self.store.asimilarity_search_with_score(query, k=config.TOP_K)
        rows = {
            doc.metadata["article"]: self.row(doc, "벡터 검색", round(float(score), 4))
            for doc, score in ranked if score >= 0.42
        }
        # 복구와 변경 비교에는 지침의 범위와 겹침 기준이 모두 있어야 한다.
        for article in include:
            if article not in rows and article in self.documents:
                rows[article] = self.row(self.documents[article], "필수 조항 조회")
        return list(rows.values())

    @staticmethod
    def row(doc: Document, method: str, score: float | None = None) -> dict:
        result = {**doc.metadata, "text": doc.page_content, "method": method}
        if score is not None:
            result["score"] = score
        return result
