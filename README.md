# 협업 문서의 문단 복구를 위한 인지감성 멀티 에이전트

팀원이 보고서 문단을 잘못 덮어썼을 때 사고로 바뀐 범위와 남겨야 할 후속 편집을 안내한다. 사고 직전·직후·최신 저장본을 비교해 겹침이 없으면 부분 복구 미리보기를 만들고, 겹치면 팀원 확인을 안내한다.

Google Cloud Vertex AI의 Gemini가 질문의 의도와 감정 표현을 분석한다. 조사 감독은 문서 워커와 시스템 워커에 필요한 조사를 맡긴다. 문서 워커는 복구 지침 TXT의 조항을 Gemini 임베딩으로 검색하고, 시스템 워커는 로컬 MCP 서버로 가상 문서 이력을 읽는다. 문단 비교와 승인 상태 전이는 LangGraph에서 실행하며, Gemini가 조회 사실과 응대 지침으로 답변을 작성한다. [구조도](구조도.md)에 노드와 파일의 대응을 정리했다.

문서와 편집 이력은 과제용 가상 데이터다. 승인은 **읽기 전용 미리보기의 승인·거절을 기록하는 모사**이며, 원본 반영과 외부 전달은 하지 않는다.

## 실행

Python 3.12에서 이 폴더를 열고 프로젝트 가상환경에 의존성을 설치한다.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path -LiteralPath .env)) { Copy-Item .env.example .env }
```

`.env`의 `GEMINI_API_KEY`에 수업용 **Vertex AI 익스프레스 모드 키**를 설정한다. 기본 생성 모델은 `gemini-3.8-flash`, 임베딩 모델은 `gemini-embedding-001`이다. 계정에서 다른 모델을 사용해야 하면 `.env`의 `GEMINI_MODEL` 또는 `GEMINI_EMBED_MODEL`을 지정한다. `.env`는 Git과 배포 ZIP에서 제외한다. [Google Cloud의 익스프레스 모드 API 안내](https://docs.cloud.google.com/gemini/platform/models/start/express-mode/express-mode-api-quickstart?hl=en)를 참조한다.

```powershell
.\.venv\Scripts\python.exe -X utf8 project.py
```

대화 모드에서 질문을 입력한다. 문서·버전 ID가 없으면 확인 질문에 이어 답할 수 있다. `D2`와 `V11`은 각각 `D002`와 `V011`로 인식한다. 미리보기 뒤 `y` 또는 `n`을 입력하면 그래프가 재개된다. `종료`로 대화를 마친다.

| 질문 예시 | 동작 |
| --- | --- |
| D001의 사고 직후 저장본은 V002예요. 덮어쓴 문단을 복구할 미리보기를 보여 주세요. | 버전 비교와 지침에 근거해 미리보기 또는 팀원 확인을 제시한다. |
| D001 V002부터 바뀐 문단만 확인하고 싶어요. | 차이를 계산해 보여 주고 승인 단계 없이 종료한다. |
| D002 최신본의 P13에는 뭐라고 적혀 있나요? | MCP에서 해당 문단의 본문을 읽는다. |
| 미리보기를 승인하면 원본에 적용되나요? | 복구 지침의 승인 범위를 설명한다. |
| 조회 가능한 문서가 있나요? | 가상 문서 목록을 조회한다. |

## 같은 조건에서 비교하기

```powershell
.\.venv\Scripts\python.exe -X utf8 project.py --case neutral
.\.venv\Scripts\python.exe -X utf8 project.py --case anxious
.\.venv\Scripts\python.exe -X utf8 project.py --case neutral --data data/versions_overlap.json
```

첫 실행은 V001·V002·V003을 비교한다. 두 번째는 질문에 불안 표현만 추가한다. 세 번째는 동일한 질문과 사고 전후본을 유지하고 최신본을 V004로 바꾼다. 정상 미리보기에서 P02는 사고 전 본문을 사용하고 P03은 최신 본문을 유지한다. V004의 P02에는 후속 편집이 있어 미리보기가 보류된다. 촬영과 같은 검토 결과를 재현하려면 첫 실행에서 `y`, 두 번째에서 `n`을 입력한다. 세 번째는 승인 입력 없이 종료한다. 자동 실험에서는 `--decision approve` 또는 `--decision reject`를 사용할 수 있다.

`--case missing`은 없는 문서, `--case unknown`은 범위 밖 질문, `--case restored`는 최신본에 이미 복구된 문단을 확인한다. `--message "질문"`으로 임의 질문 한 건을 실행할 수 있다.

## 확인 및 기록

`results/`의 실행별 JSONL에서 `analysis`, `agent_start` / `agent_finish`, `rag_result`, `mcp_call` / `mcp_result`, `comparison`, `write`, `paused`, `approval`, `finish`를 확인한다. `rag_result`에 조항과 검색 방식이, `comparison`에 프로그램이 계산한 문단 비교 결과가 남는다. `approved_mock`과 `rejected_mock`은 미리보기 검토 상태다. 외부 모델에는 가상 문서와 질문이 전달되므로 실습에서는 합성 데이터를 사용한다.

`evidence/`의 이름이 붙은 실험 파일 12개는 논문 실험 기록이다. `neutral.jsonl`, `anxious.jsonl`, `overlap.jsonl`은 각각 기본·불안·최신본 변경 조건이다. `partial_policy.jsonl`은 지침 2.1과 9.9를 함께 요청해 확인된 조항과 없는 조항을 구분한 사례다. 나머지 사례는 대화 중 ID 보충, 비교 전용 요청, 없는 문서, 이미 복구된 문단, 문단 열람, 지침 질의, 범위 밖 요청, 새로운 표현의 복구 요청을 다룬다.

영상은 커밋 `1ff4d2c`의 실행 코드로 녹화했다. 첫 화면의 `certutil -hashfile project.py SHA256` 출력은 해당 파일의 SHA-256 값이다. 촬영 당시의 원본 이벤트는 `evidence/video/`에 별도로 보관한다. 파일명은 영상 속 실행 ID와 일치한다.

| 영상에서 확인할 장면 | 실행 ID | 확인할 결과 |
| --- | --- | --- |
| 기본 질문 · 0:54 승인 | `20261211T195348_43a52fb2` | 지침 검색과 저장본 조회 후 P02 미리보기, P03 보존, 승인 기록 |
| 불안 표현 추가 · 2:26 답변 비교 | `20261211T195537_97c04620` | 같은 미리보기에서 P03 보존부터 안내 |
| 최신본만 교체 · 2:44 답변 비교 | `20261211T195654_5b1227ee` | V004의 P02와 후속 편집이 겹쳐 미리보기 보류 |

영상 마지막의 `%DEMO_COMPARE%`는 촬영용 비교 명령이다. 방금 실행한 세 JSONL에서 질문, 조회 결과, 판정, 생성된 답변의 첫 두 문장을 읽어 터미널에 함께 표시한다. 전체 답변은 아래 명령으로 확인할 수 있다.

```powershell
Get-ChildItem evidence/video/*.jsonl | Sort-Object Name | ForEach-Object {
    Write-Output $_.BaseName
    Get-Content -LiteralPath $_.FullName -Encoding UTF8 | ForEach-Object {
        $event = ConvertFrom-Json -InputObject $_
        if ($event.event -eq 'write') { Write-Output $event.reply }
    }
}
```

촬영 기록의 `start.message`, `mcp_result`, `comparison`, `write.reply`를 차례로 비교한다. 기본·불안 조건에서 버전과 문단 비교 결과는 같지만 검색된 조항의 순위와 구성은 달라질 수 있다. 승인·거절 입력은 답변을 생성한 뒤에 받는다.

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest -v test_project
```

이 테스트는 실제 로컬 MCP와 지침 파일, 문단 비교를 점검한다. 검색의 시험 벡터는 키 없이 테스트하기 위한 것이며, 실제 생성·임베딩 응답은 위 CLI 명령의 실행 로그에서 확인한다.
