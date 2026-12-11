import argparse
import json
from pathlib import Path

from mcp.server.fastmcp import FastMCP


DEFAULT_VERSIONS_FILE = Path(__file__).resolve().parent / "data" / "versions_base.json"
versions_file = DEFAULT_VERSIONS_FILE
mcp = FastMCP("document-version-history")


class VersionLookupError(ValueError):
    pass


def load_documents() -> dict:
    try:
        data = json.loads(versions_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise VersionLookupError("version_data_unavailable") from error

    if not isinstance(data, dict) or not isinstance(data.get("documents"), dict):
        raise VersionLookupError("invalid_version_data")
    return data["documents"]


def find_document(documents: dict, document_id: str) -> dict:
    if document_id not in documents:
        raise VersionLookupError("unknown_document")
    document = documents[document_id]
    if not isinstance(document, dict) or not isinstance(document.get("versions"), list):
        raise VersionLookupError("invalid_version_data")
    return document


def index_versions(document: dict) -> dict:
    versions = {}
    for version in document["versions"]:
        if not isinstance(version, dict) or not isinstance(version.get("version_id"), str):
            raise VersionLookupError("invalid_version_data")
        version_id = version["version_id"]
        if version_id in versions:
            raise VersionLookupError("invalid_version_chain")
        versions[version_id] = version
    return versions


def version_chain(versions: dict, latest_id: str | None) -> list[dict]:
    if not isinstance(latest_id, str) or latest_id not in versions:
        raise VersionLookupError("invalid_version_chain")

    # 최신본에서 같은 문서의 부모를 따라간다.
    visited = set()
    chain = []
    version_id = latest_id
    while version_id is not None:
        if (
            not isinstance(version_id, str)
            or version_id not in versions
            or version_id in visited
        ):
            raise VersionLookupError("invalid_version_chain")
        visited.add(version_id)
        version = versions[version_id]
        if "parent_version_id" not in version:
            raise VersionLookupError("invalid_version_chain")
        chain.append(version)
        version_id = version["parent_version_id"]
    return chain


def version_metadata(version: dict) -> dict:
    if not isinstance(version.get("saved_at"), str) or not isinstance(version.get("editor"), str):
        raise VersionLookupError("invalid_version_data")
    return {
        field: version[field]
        for field in ("version_id", "parent_version_id", "saved_at", "editor")
    }


def check_paragraphs(version: dict) -> None:
    paragraphs = version.get("paragraphs")
    if not isinstance(paragraphs, list):
        raise VersionLookupError("invalid_version_data")
    paragraph_ids = set()
    for paragraph in paragraphs:
        if (
            not isinstance(paragraph, dict)
            or not isinstance(paragraph.get("paragraph_id"), str)
            or not isinstance(paragraph.get("text"), str)
        ):
            raise VersionLookupError("invalid_version_data")
        paragraph_id = paragraph["paragraph_id"]
        if paragraph_id in paragraph_ids:
            raise VersionLookupError("invalid_version_data")
        paragraph_ids.add(paragraph_id)


def document_summary(document: dict, document_id: str) -> dict:
    title = document.get("title", document_id)
    if not isinstance(title, str):
        raise VersionLookupError("invalid_version_data")
    return {"document_id": document_id, "title": title}


@mcp.tool()
def get_document_history(document_id: str) -> dict:
    """지정한 문서의 저장 이력을 읽는다. 빈 문서 ID에는 문서 목록을 반환한다."""
    try:
        documents = load_documents()
        if not document_id:
            return {
                "documents": [
                    document_summary(find_document(documents, key), key)
                    for key in sorted(documents)
                ],
            }

        document = find_document(documents, document_id)
        latest_id = document.get("latest_version_id")
        chain = version_chain(index_versions(document), latest_id)
        return {
            **document_summary(document, document_id),
            "latest_version_id": latest_id,
            "versions": [version_metadata(version) for version in reversed(chain)],
        }
    except VersionLookupError as error:
        return {"error": str(error)}


@mcp.tool()
def get_document_snapshot(document_id: str, version_id: str) -> dict:
    """지정한 저장본의 문단을 읽는다. 빈 버전 ID에는 최신본을 읽는다."""
    try:
        document = find_document(load_documents(), document_id)
        versions = index_versions(document)
        if version_id and version_id not in versions:
            raise VersionLookupError("unknown_version")

        requested_id = version_id or document.get("latest_version_id")
        snapshot = version_chain(versions, requested_id)[0]
        check_paragraphs(snapshot)
        return {
            **document_summary(document, document_id),
            "version": {
                **version_metadata(snapshot),
                "paragraphs": snapshot["paragraphs"],
            },
        }
    except VersionLookupError as error:
        return {"error": str(error)}


@mcp.tool()
def get_document_versions(document_id: str, incident_version_id: str) -> dict:
    """문서의 사고 직전 저장본, 사고 직후 저장본, 최신본을 읽는다."""
    try:
        document = find_document(load_documents(), document_id)
        versions = index_versions(document)
        incident = versions.get(incident_version_id)
        if incident is None:
            raise VersionLookupError("unknown_incident")

        latest_id = document.get("latest_version_id")
        chain = version_chain(versions, latest_id)
        if incident not in chain or incident["parent_version_id"] is None:
            raise VersionLookupError("invalid_version_chain")

        before = versions[incident["parent_version_id"]]
        latest = chain[0]
        for version in (before, incident, latest):
            version_metadata(version)
            check_paragraphs(version)
    except VersionLookupError as error:
        return {"error": str(error)}

    return {
        "document_id": document_id,
        "before": before,
        "incident": incident,
        "latest": latest,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="가상 협업 문서의 저장본을 조회하는 MCP 서버")
    parser.add_argument("versions_file", nargs="?", type=Path, default=DEFAULT_VERSIONS_FILE)
    versions_file = parser.parse_args().versions_file
    mcp.run(transport="stdio")
