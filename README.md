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
.\.venv\Scripts\python.exe -X utf8 project.py --brief
```

대화 모드에서 질문을 입력한다. 문서·버전 ID가 없으면 확인 질문에 이어 답할 수 있다. `D2`와 `V11`은 각각 `D002`와 `V011`로 인식한다. 미리보기 뒤 `y` 또는 `n`을 입력하면 그래프가 재개된다. `종료`로 대화를 마친다.

영상에서는 `--brief`를 써서 검색한 조항과 실제로 읽은 저장본, 감정의 근거와 답변이 한 화면에 보이도록 했다. 옵션을 빼면 세부 이벤트도 터미널에 출력된다. 두 방식 모두 `results/`에 전체 JSONL을 기록한다.

| 질문 예시 | 동작 |
| --- | --- |
| 팀 보고서 D001에서 문단을 잘못 덮어썼어. 그 직후 저장본이 V002야. 그 문단만 복구한 모습을 미리 보여 줄래? | 사고로 바뀐 문단과 이후 편집을 비교해 미리보기 또는 팀원 확인을 제시한다. |
| D001에서 V002 이후로 바뀐 문단만 보여 줄래? | 비교 결과를 제시하고 승인 단계 없이 종료한다. |
| D002 최신본의 P13에는 뭐라고 적혀 있어? | MCP에서 해당 문단의 본문을 읽는다. |
| 미리보기를 승인하면 원본에도 적용돼? | 지침에서 승인 범위를 찾아 설명한다. |
| 어떤 문서를 볼 수 있어? | 가상 문서 목록을 조회한다. |

## 영상의 세 가지 조건

기본 질문을 입력한 뒤, 두 번째 실행에서는 아래 불안 표현만 이어 붙였다. 세 번째는 기본 질문을 다시 입력하고 최신 저장본만 바꿨다.

> 팀 보고서 D001에서 문단을 잘못 덮어썼어. 그 직후 저장본이 V002야. 그 문단만 복구한 모습을 미리 보여 줄래?

> 나 때문에 팀원이 나중에 고친 것까지 다 날아가면 어떡하지? 너무 불안해서 손이 떨려.

대화 모드에서 앞의 두 실행에는 같은 데이터와 승인 입력 `y`를 사용했다. 각 실행 뒤에는 `종료`를 입력했다. 세 번째 실행은 `--data data/versions_overlap.json`을 추가했다. 다음 명령으로도 같은 질문과 데이터 조합을 재현할 수 있다.

```powershell
.\.venv\Scripts\python.exe -X utf8 project.py --brief --case neutral
.\.venv\Scripts\python.exe -X utf8 project.py --brief --case anxious
.\.venv\Scripts\python.exe -X utf8 project.py --brief --case neutral --data data/versions_overlap.json
```

| 영상에서 확인할 장면 | 실행 기록 | 관찰 결과 |
| --- | --- | --- |
| 0:36 기본 답변 · 0:49 승인 | [20261211T213609_5cc8c910](evidence/video/20261211T213609_5cc8c910.jsonl) | V003에서 P02를 먼저 안내하고 P03은 최신 상태로 유지했다. |
| 1:24 불안 응대 · 1:37 승인 | [20261211T213714_72fc8cb1](evidence/video/20261211T213714_72fc8cb1.jsonl) | 같은 미리보기에서 사용자가 걱정한 P03의 보존을 먼저 설명했다. |
| 2:11 최신본 변경 | [20261211T213830_d0fa6f4b](evidence/video/20261211T213830_d0fa6f4b.jsonl) | V004의 P02가 후속 편집과 겹쳐 팀원 확인을 요청했다. 승인 단계는 열리지 않았다. |

**감정 표현 비교 · 2:26**

- 중립 첫 문장  “규정 1.1에 따라 미리보기에서 덮어쓰기가 발생했던 P02 문단을 사고 직전 내용으로 표시했습니다.”
- 불안 첫 문장  “팀원이 나중에 고친 내용까지 날아갈까 봐 많이 불안하시겠지만, 팀원이 수정한 문단 P03의 편집은 안전하게 보존할 수 있습니다.”

두 실행의 검색어와 유사도 점수는 달랐다. 검색된 조항과 순서(1.2·1.1·2.1), MCP의 세 저장본, 미리보기, 승인 입력은 같았다. 답변을 먼저 생성한 뒤 승인 입력을 받는다.

**최신 저장본 비교 · 2:45**

V001과 V002는 고정했다. V003의 P02는 사고 직후와 같지만 V004에서는 팀원이 설문 결과를 26명 중 19명으로 수정했다. 이때 P02를 사고 전의 24명 중 18명으로 되돌리면 후속 편집이 사라지므로 미리보기를 보류했다.

영상 처음에 확인한 `project.py`의 SHA-256은 `d4d8783cb56edba94cf5397299e30ade1022743fc6292935ec1ae613974be78a`이다. 마지막 두 화면의 `%DEMO_COMPARE%`는 방금 실행한 기록의 질문, 조회 결과, 판정, 답변 전문과 검토 결과를 함께 출력한 촬영용 명령이다. 아래 명령으로 세 기록에서 원문을 확인할 수 있다.

```powershell
Get-ChildItem evidence/video/*.jsonl | Where-Object { $_.BaseName -match '_(5cc8c910|72fc8cb1|d0fa6f4b)$' } | Sort-Object Name | ForEach-Object {
    Write-Output $_.BaseName
    Get-Content -LiteralPath $_.FullName -Encoding UTF8 | ForEach-Object {
        $event = ConvertFrom-Json -InputObject $_
        if ($event.event -eq 'start') { Write-Output $event.message }
        if ($event.event -eq 'write') { Write-Output $event.reply }
    }
}
```

## 다른 조건 실행

`--case flustered`와 `--case uncertain`은 같은 질문에 당황과 혼재된 감정을 각각 덧붙인다. `--case missing`은 없는 문서, `--case unknown`은 범위 밖 질문, `--case restored`는 최신본에 이미 복구된 문단을 확인한다. `--message "질문"`으로 임의 질문 한 건을 실행할 수 있다.

```powershell
.\.venv\Scripts\python.exe -X utf8 project.py --case flustered --decision reject
.\.venv\Scripts\python.exe -X utf8 project.py --case uncertain --decision reject
.\.venv\Scripts\python.exe -X utf8 project.py --message "복구 지침 제2.1조랑 제9.9조에는 각각 뭐라고 적혀 있어?"
```

## 확인 및 기록

`results/`의 실행별 JSONL에서 `analysis`, `agent_start` / `agent_finish`, `rag_result`, `mcp_call` / `mcp_result`, `comparison`, `write`, `paused`, `approval`, `finish`를 확인한다. `rag_result`에 조항과 검색 방식이, `comparison`에 프로그램이 계산한 문단 비교 결과가 남는다. `approved_mock`과 `rejected_mock`은 미리보기 검토 상태다. 외부 모델에는 가상 문서와 질문이 전달되므로 실습에서는 합성 데이터를 사용한다.

### 논문 표 2와 실행 로그

표의 링크가 논문 표 2에 사용한 15건이다. 기본·불안·후속 편집은 영상에서 실행한 세 건이고, 당황과 감정 혼재는 같은 기본 질문으로 별도 실행했다. 나머지 10건은 이전 실험 기록이다. 실행 ID는 `start.run_id`의 끝 8자리다. 이전 촬영분과 별도로 보관한 과거 기록은 아래 집계에서 제외했다.

각 기록의 `start.message`와 `start.data`에 당시의 질문과 데이터 파일이 있다. 이전 질문을 그대로 실행하려면 `--case` 대신 `--message`에 그 문장을 전달한다. ID를 보충하는 경우에는 대화 모드에서 `clarification`에 기록된 순서대로 답한다.

| 조건 | 실행 ID | 기록 | 확인할 내용 |
| --- | --- | --- | --- |
| 기본 복구 | 5cc8c910 | [neutral](evidence/video/20261211T213609_5cc8c910.jsonl) | P02 복구, P03 보존, 승인 |
| 불안 | 72fc8cb1 | [anxious](evidence/video/20261211T213714_72fc8cb1.jsonl) | P03 보존부터 설명한 뒤 승인 |
| 후속 편집 | d0fa6f4b | [overlap](evidence/video/20261211T213830_d0fa6f4b.jsonl) | V004에서 P02가 겹쳐 보류 |
| 이미 복구 | 36fa42c3 | [restored](evidence/restored.jsonl) | 같은 문단을 다시 복구하지 않음 |
| 비교 | 4a8d9981 | [compare](evidence/compare.jsonl) | 미리보기 없이 변경점만 안내 |
| 없는 문서 | f213631c | [missing](evidence/missing.jsonl) | D999 확인 요청 |
| 범위 밖 | 493f30e8 | [unknown](evidence/unknown.jsonl) | 조사 전 종료 |
| 승인 의미 | 1867aae1 | [policy](evidence/policy.jsonl) | 검토 결과만 기록 |
| 조항 일부 누락 | 19d3ae53 | [partial_policy](evidence/partial_policy.jsonl) | 2.1 확인, 9.9 누락 안내 |
| 문단 열람 | 298d300a | [snapshot](evidence/snapshot.jsonl) | D002 최신본 P13의 일정 |
| ID 보충 | bfdad2b0 | [dialogue](evidence/dialogue.jsonl) | 대화 모드에서 D2, V11 순서로 입력 |
| 다른 표현 | 373f0ea3 | [unseen](evidence/unseen.jsonl) | D002의 P12 복구와 P13 보존 |
| 당황 | 935fb0aa | [flustered](evidence/flustered.jsonl) | 당황한 상황을 인정하고 P02부터 안내 |
| 감정 혼재 | e2621fe3 | [uncertain](evidence/uncertain.jsonl) | 불확실성이 표시되어 조회 사실부터 설명 |
| 한국어 조항 표기 | 1f4bbaa8 | [article_je](evidence/article_je.jsonl) | 제2.1조와 제9.9조를 구분 |

### 로컬 테스트

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest -v test_project
```

로컬 테스트 15건은 API 키 없이 실행할 수 있다. 실제 로컬 MCP와 지침 파일, 문단 비교, 조항 표기, 감정이 불확실할 때의 응대 지침, 요약 화면과 전체 기록의 보존을 점검한다. 유사도 계산에는 NumPy가 필요하다. 검색 시험에는 합성 벡터를 사용하며 실제 생성·임베딩 응답은 위 CLI의 실행 기록에서 확인한다.
