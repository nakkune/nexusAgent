# NexusAgent — Python 기반 LLM 채팅 & FastMCP 통합 에이전트 플랫폼 PRD

> **문서 버전**: `v1.0.0`  
> **작성일**: `2026-12-08`  
> **제품 가칭**: **NexusAgent**  
> **대상 독자**: 백엔드/프론트엔드 엔지니어, AI/MCP 시스템 개발자, 자동화 코딩 에이전트  
> **문서 목적**: 본 문서는 제품 기획(PRD), 시스템 아키텍처, DB 스키마, REST/SSE API 계약, FastMCP 통합 명세, Python 핵심 인터페이스 청사진 및 인수 기준을 단일 문서로 제공하여, **별도 구두 설명 없이 이 문서만으로 상용 제품 수준의 LLM 채팅 + FastMCP 에이전트 플랫폼을 즉시 구현 및 확장**할 수 있도록 한다.

---

## 목차

1. [문서 개요 및 제품 비전](#1-문서-개요-및-제품-비전)
2. [제품 범위 및 단계별 로드맵](#2-제품-범위-및-단계별-로드맵)
3. [시스템 아키텍처](#3-시스템-아키텍처)
4. [기술 스택 및 프로젝트 디렉토리 구조](#4-기술-스택-및-프로젝트-디렉토리-구조)
5. [상세 기능 요구사항 (FR-001 ~ FR-008)](#5-상세-기능-요구사항-fr-001--fr-008)
6. [데이터 모델 및 DB 스키마](#6-데이터-모델-및-db-스키마)
7. [REST API 및 SSE 스트리밍 프로토콜 명세](#7-rest-api-및-sse-스트리밍-프로토콜-명세)
8. [핵심 코드 아키텍처 및 확장성 설계 (구현 청사진)](#8-핵심-코드-아키텍처-및-확장성-설계-구현-청사진)
9. [UI/UX 화면 설계 및 인터랙션 명세](#9-uiux-화면-설계-및-인터랙션-명세)
10. [비기능 요구사항 (NFR) 및 보안 설계](#10-비기능-요구사항-nfr-및-보안-설계)
11. [테스트 전략, 인수 조건(AC) 및 개발 실행 가이드](#11-테스트-전략-인수-조건ac-및-개발-실행-가이드)

---

## 1. 문서 개요 및 제품 비전

### 1.1 배경 및 문제 정의
최근 생성형 AI 애플리케이션은 단순 질의응답(Chat)을 넘어 외부 도구·데이터베이스·파일 시스템·SaaS API와 상호작용하는 **에이전트(Agent) 워크플로우**로 빠르게 전환되고 있다. 그러나 현장에서는 다음과 같은 구조적 공백이 존재한다.

1. **파편화된 개발 경험**: 상용 채팅 UI(ChatGPT, Claude Desktop, Open WebUI 등)는 사용성이 뛰어나지만 사내 맞춤형 Python 에이전트 로직이나 커스텀 보안 정책(HITL 승인 등)을 코드 레벨로 깊게 통합하기 어렵다.
2. **도구 연동 표준화 부재**: 에이전트마다 개별 Function Calling 래퍼를 작성하면 유지보수 비용이 폭증한다. **MCP(Model Context Protocol)** 및 Python 진영의 사실상 표준인 **FastMCP**를 일급 시민(First-Class Citizen)으로 지원하는 통합 호스트/런타임이 필요하다.
3. **양방향 운용의 어려움**: 채팅 UI에서 에이전트가 외부 FastMCP 도구를 **호출(Host/Client)** 하는 것뿐만 아니라, 반대로 우리가 구축한 에이전트 자체를 **FastMCP 서버(Agent-as-MCP-Server)** 로 노출하여 다른 IDE/에이전트(Cursor, Claude Desktop 등)에서 호출할 수 있는 양방향 아키텍처가 요구된다.

### 1.2 제품 비전 및 핵심 차별점
**NexusAgent**는 Python 단일 생태계(`FastAPI + FastMCP + Async SQLAlchemy`) 위에서 동작하며, 다음 4가지 핵심 가치를 제공한다.

| 핵심 가치 | 설명 |
|---|---|
| **1. 상용급 채팅 UX 내장** | 실시간 SSE 토큰 스트리밍, 마크다운/코드 하이라이팅/수식(KaTeX)/Mermaid 렌더링, Thinking(추론 과정) 접기 카드, Tool 실행 타임라인 카드, 생성 중단 및 재생성 제공 |
| **2. 멀티 LLM 벤더 중립성** | 자체 `BaseLLMProvider` 추상 계층을 통해 OpenAI, Anthropic, Google Gemini, 로컬 LLM(Ollama, vLLM), OpenRouter를 코드 변경 없이 런타임 전환 |
| **3. FastMCP 양방향 풀스택** | ① 외부/내장 FastMCP 서버를 연결·호출하는 **MCP Host**, ② 드롭인 `.py` FastMCP 서버를 자동 실행·관리하는 **런타임**, ③ 에이전트 자체를 MCP 도구로 노출하는 **MCP Server 모드** 동시 지원 |
| **4. 엔터프라이즈급 안전성 & 확장성** | 도구 실행 3단계 정책(`AUTO_ALLOW` / `REQUIRE_APPROVAL` / `DENY`), Human-in-the-Loop(HITL) 인자 수정 승인, Fernet API 키 암호화, Plugin Hook 및 RAG/Memory 확장 슬롯 내장 |

### 1.3 타깃 사용자 페르소나
- **AI 애플리케이션 개발자**: Python만으로 빠르게 사내/개인용 상용 수준 AI 에이전트 웹앱을 구축하고 커스텀 MCP 도구를 붙이고자 하는 개발자.
- **도구/플랫폼 엔지니어**: FastMCP 서버를 작성한 뒤 즉시 웹 채팅 UI로 검증하고, 감사 로그와 승인 통제하에 운영하려는 엔지니어.
- **파워 유저 / 리서처**: 여러 LLM(클라우드 + 로컬 Ollama)을 한 화면에서 전환하며 로컬 파일·SQLite·웹 리서치 도구를 안전하게 실행하려는 사용자.

### 1.4 핵심 사용 시나리오 (Use Cases)
1. **시나리오 A — 일반 멀티 LLM 채팅**: 사용자가 좌측 패널에서 새 대화를 만들고, 모델을 `gpt-4.1` 또는 `ollama/qwen2.5`로 전환하며 파일·이미지를 첨부해 스트리밍 채팅을 수행한다.
2. **시나리오 B — FastMCP 도구를 사용하는 자율 에이전트**: 사용자가 `"현재 프로젝트의 logs 폴더를 분석하고 에러 요약을 sqlite에 기록해줘"`라고 입력하면, 에이전트가 ReAct 루프를 돌며 `workspace__list_dir`, `workspace__read_file`은 자동 실행(`AUTO_ALLOW`)하고, 쓰기/삭제 도구는 사용자에게 HITL 승인 카드를 띄워 승인 후 실행한다.
3. **시나리오 C — 커스텀 FastMCP 서버 드롭인 실행**: 개발자가 `mcp_servers/my_erp_tool.py`에 `@mcp.tool()` 데코레이터로 사내 API 도구를 작성해 넣으면, NexusAgent가 이를 감지하여 프로세스로 기동하고 채팅 UI 우측 인스펙터와 Playground에서 즉시 테스트·사용할 수 있다.
4. **시나리오 D — Agent-as-MCP-Server 모드**: `uv run nexus-agent mcp-serve` 명령으로 NexusAgent 자체를 FastMCP 서버로 실행하면, Claude Desktop이나 Cursor 등 외부 MCP 클라이언트가 `ask_agent` 도구를 통해 NexusAgent의 프리셋·메모리·하위 도구를 호출한다.

---

## 2. 제품 범위 및 단계별 로드맵

### 2.1 MoSCoW 우선순위 및 단계별 로드맵

| Phase | 목표 | 포함 기능 (MoSCoW) | 완료 기준 요약 |
|---|---|---|---|
| **Phase 1 (MVP)** | 단일 사용자용 풀스택 채팅 + FastMCP 실행 코어 | - **[Must]** FastAPI + Zero-build SPA 채팅 UI (SSE 스트리밍, 마크다운, 코드 복사, Stop)<br>- **[Must]** `OpenAICompatibleProvider` (OpenAI + Ollama 지원)<br>- **[Must]** `AgentOrchestrator` ReAct 루프 (`max_iterations`)<br>- **[Must]** `MCPHubManager` (`stdio`, `streamable-http`), 내장 샘플 FastMCP 서버 3종<br>- **[Must]** SQLite 영속성 (`conversations`, `messages`, `tool_executions`, `mcp_servers`) | 웹 UI에서 LLM과 대화하며 FastMCP 도구를 2회 이상 연쇄 호출하고 재기동 후 대화가 복원됨 |
| **Phase 2 (상용 완성)** | 멀티 프로바이더, HITL 보안, MCP 고급 기능, 관측성 | - **[Must]** `AnthropicProvider`, `GeminiProvider` 추가<br>- **[Must]** HITL 3단계 정책 엔진 & 승인 UI (1회/세션/인자 수정/거부)<br>- **[Should]** MCP Resource(`@멘션`), Prompt(`/슬래시`), Tool Playground<br>- **[Should]** `--mcp-server` (Agent-as-MCP-Server) 모드<br>- **[Should]** 토큰/비용 집계 대시보드, Fernet API 키 암호화, Thinking 카드, Mermaid/KaTeX | 위험 도구 호출 시 실행이 일시 정지되고 UI 승인 후 재개되며, 비용·지연시간이 기록됨 |
| **Phase 3 (엔터프라이즈 확장)** | 멀티 유저, 벡터 RAG, 플러그인 생태계 | - **[Could]** 선택적 JWT 인증 & 사용자별 세션 격리<br>- **[Could]** PostgreSQL (`asyncpg`) 전환 및 Alembic 마이그레이션<br>- **[Could]** `BaseRetriever` / `BaseMemoryStore` 플러그인 (Qdrant/Chroma/pgvector)<br>- **[Could]** OpenTelemetry 분산 트레이싱 & `entry_points` 외부 플러그인 로딩 | 다중 사용자 환경에서 PostgreSQL + 외부 플러그인 팩이 코드 수정 없이 로드됨 |

### 2.2 비범위 (Out of Scope for Phase 1~2)
- 자체 LLM 모델 가중치 학습, 파인튜닝, vLLM/llama.cpp 서버 프로세스 내장 호스팅 (외부 API/로컬 엔드포인트 연결에 집중).
- 실시간 다중 사용자 동시 편집(CRDT) 화이트보드 및 음성/영상 WebRTC 통화.
- Kubernetes Operator 수준의 멀티 노드 오토스케일링 (Docker Compose 단일/수직 확장 중심).

---

## 3. 시스템 아키텍처

### 3.1 전체 계층 아키텍처 (Layered Architecture)

NexusAgent는 UI 교체 가능성(Web SPA / CLI / 외부 MCP 클라이언트)을 보장하기 위해 **Presentation — API/Gateway — Orchestration — Integration(LLM & MCP) — Persistence** 5개 계층으로 엄격히 분리한다.

```mermaid
flowchart TB
    subgraph Presentation["Presentation Layer (교체 가능한 클라이언트)"]
        WebUI["Web Chat SPA (static/)<br/>HTML5 + Modular ES JS + Marked/KaTeX/Mermaid"]
        CLI["CLI / Headless Client<br/>(향후 Textual TUI 확장 슬롯)"]
        ExtMCPClient["외부 MCP Client<br/>(Claude Desktop, Cursor 등)"]
    end

    subgraph Gateway["API & Transport Gateway (FastAPI / FastMCP)"]
        REST["REST API (/api/v1/*)<br/>Conversations, Providers, MCP, Approvals, Metrics"]
        SSE["SSE Stream Endpoint<br/>POST /conversations/{id}/messages"]
        AgentMCP["Agent-as-MCP-Server<br/>(FastMCP Server Mode: --mcp-server)"]
    end

    subgraph Core["Agent Core & Security Engine"]
        Orch["AgentOrchestrator<br/>ReAct Loop, Parallel Tool Call, Context Compaction"]
        Policy["Policy & HITL Engine<br/>AUTO_ALLOW / REQUIRE_APPROVAL / DENY + Async Future Queue"]
        Hooks["Plugin Hook Pipeline<br/>before_llm_call / before_tool_call / after_tool_call / on_error"]
        PresetMgr["Preset & Prompt Registry<br/>System Prompt + Allowed Tools + Model Params"]
    end

    subgraph Integration["Integration Layer (Providers & MCP Hub)"]
        LLMReg["LLMProviderRegistry<br/>OpenAICompatible / Anthropic / Gemini"]
        MCPHub["MCPHubManager (fastmcp.Client)<br/>Namespace Isolation, Health Check, Reconnect"]
        MCPRuntime["Managed FastMCP Runner<br/>mcp_servers/*.py Drop-in Subprocess Manager"]
    end

    subgraph Data["Persistence & Observability"]
        DB[("SQLAlchemy 2.0 Async<br/>SQLite (aiosqlite) / PostgreSQL (asyncpg)")]
        Crypto["Fernet Secret Vault<br/>API Keys & Sensitive Headers"]
        Obs["Observability<br/>structlog JSON + Usage/Cost Ledger + OTel Hook"]
    end

    WebUI -->|REST + SSE| REST
    WebUI -->|SSE Events| SSE
    CLI -->|REST + SSE| REST
    ExtMCPClient -->|stdio / streamable-http| AgentMCP

    REST --> Orch
    SSE --> Orch
    AgentMCP --> Orch

    Orch --> Policy
    Orch --> Hooks
    Orch --> PresetMgr
    Orch --> LLMReg
    Orch --> MCPHub

    MCPHub -->|stdio / HTTP / SSE| MCPRuntime
    MCPHub -->|stdio / HTTP / SSE| ExtServer["외부 MCP Servers<br/>(GitHub, Slack, DB 등)"]

    Orch --> DB
    Policy --> DB
    LLMReg --> Crypto
    Orch --> Obs
```

### 3.2 핵심 상호작용 시퀀스 (채팅 + FastMCP 도구 호출 + HITL 승인)

```mermaid
sequenceDiagram
    autonumber
    actor User as 사용자 (Web UI)
    participant API as FastAPI SSE Gateway
    participant Orch as AgentOrchestrator
    participant LLM as BaseLLMProvider
    participant Policy as Policy & HITL Engine
    participant Hub as MCPHubManager
    participant MCP as FastMCP Server

    User->>API: POST /api/v1/conversations/{id}/messages (prompt, attachments)
    API->>Orch: run_turn(conversation_id, user_input)
    Orch-->>API: SSE event: message_start
    API-->>User: message_start

    loop ReAct Iteration (1 .. max_iterations)
        Orch->>LLM: stream_chat(messages, tools, params)
        loop Streaming Chunks
            LLM-->>Orch: thinking_delta / text_delta / tool_call_chunk
            Orch-->>API: SSE event: thinking_delta / text_delta
            API-->>User: 실시간 타이핑 & 추론 카드 렌더
        end

        alt LLM 응답에 tool_calls 없음
            Orch-->>API: SSE event: usage, done
            API-->>User: 스트리밍 완료
        else LLM 응답에 tool_calls 존재
            loop 각 ToolCall (병렬 또는 순차)
                Orch-->>API: SSE event: tool_call_start
                Orch->>Policy: evaluate(server_id, tool_name, arguments)
                alt policy == DENY
                    Policy-->>Orch: Denied (사유 반환)
                    Orch-->>API: SSE event: tool_call_result (status=denied)
                else policy == REQUIRE_APPROVAL
                    Policy->>Policy: ApprovalRequest 생성 및 asyncio.Future 대기
                    Orch-->>API: SSE event: approval_required (approval_id, args)
                    API-->>User: HITL 승인 카드 표시 (허용/수정허용/거부)
                    User->>API: POST /api/v1/approvals/{approval_id}/decision
                    API->>Policy: resolve(approval_id, decision, modified_args)
                    Policy-->>Orch: 승인 결과 반환
                    Orch-->>API: SSE event: approval_resolved
                end

                alt 승인됨 또는 AUTO_ALLOW
                    Orch->>Hub: call_tool("server__tool", final_args)
                    Hub->>MCP: MCP tools/call
                    MCP-->>Hub: CallToolResult
                    Hub-->>Orch: ToolResult (content, is_error, duration_ms)
                    Orch-->>API: SSE event: tool_call_result
                end
            end
            Note over Orch: ToolResult를 messages 히스토리에 추가 후 다음 루프 진행
        end
    end
```

### 3.3 계층 간 의존성 규칙
1. `Presentation`은 오직 `Gateway(REST/SSE)` 계약만 참조하며, 백엔드 Python 모듈을 직접 import하지 않는다.
2. `AgentOrchestrator`는 구체적인 벤더 SDK(`openai`, `anthropic`)나 특정 MCP 서버 구현을 알지 못하며, 오직 `BaseLLMProvider`와 `MCPHubManager` 추상 인터페이스에만 의존한다.
3. `MCPHubManager`는 모든 외부/내장 도구를 `{server_id}__{tool_name}` 네임스페이스로 정규화하여 도구명 충돌을 원천 차단한다.
4. 모든 I/O(DB, HTTP, LLM 스트림, MCP Subprocess)는 `asyncio` 비동기 논블로킹으로 구현한다.

---

## 4. 기술 스택 및 프로젝트 디렉토리 구조

### 4.1 기술 스택 선정표

| 영역 | 기술 / 라이브러리 | 최소/권장 버전 | 선정 이유 |
|---|---|---|---|
| **언어 & 패키지 관리** | Python / `uv` | Python `3.11+` (권장 `3.12`) | `asyncio.TaskGroup`, 타입 힌팅 개선, `uv`의 초고속 가상환경/락파일 관리 |
| **웹 프레임워크** | `FastAPI` + `Uvicorn` | `fastapi >= 0.115` | 네이티브 비동기, Pydantic v2 통합, OpenAPI 자동 문서화, SSE 응답 지원 |
| **데이터 검증 & 설정** | `Pydantic v2` + `pydantic-settings` + `PyYAML` | `pydantic >= 2.9` | 엄격한 스키마 검증, 직렬화 성능, `.env` + YAML 계층 설정 |
| **MCP / FastMCP** | `fastmcp` + `mcp` | `fastmcp >= 2.3` | Pythonic MCP 서버 작성(`@mcp.tool`) 및 통합 클라이언트(`fastmcp.Client`) 지원 |
| **LLM SDK** | `openai`, `anthropic`, `google-genai`, `httpx` | 최신 안정판 | 공식 스트리밍·Tool Calling 지원 및 `OpenAICompatible` 범용 어댑터 제공 |
| **데이터베이스 ORM** | `SQLAlchemy 2.0 (asyncio)` + `aiosqlite` + `Alembic` | `sqlalchemy >= 2.0.35` | 제로 설정 SQLite 개발 환경 + `DATABASE_URL` 변경만으로 PostgreSQL(`asyncpg`) 확장 |
| **보안 & 암호화** | `cryptography` (Fernet), `PyJWT` (선택) | `cryptography >= 43.0` | DB 저장 LLM API 키/MCP 시크릿 헤더 대칭키 암호화 |
| **프론트엔드 UI** | Zero-build SPA (`ES Modules`, `CSS Variables`, `Marked.js`, `Highlight.js`, `KaTeX`, `Mermaid`) | CDN 또는 `static/vendor/` 로컬 번들 | Node.js 빌드 파이프라인 없이 Python 패키지만으로 즉시 실행 및 오프라인 폐쇄망 대응 가능 |
| **로깅 & 관측성** | `structlog` | `structlog >= 24.4` | JSON 구조화 로그, `trace_id`/`conversation_id` 컨텍스트 바인딩 |
| **테스트** | `pytest`, `pytest-asyncio`, `httpx.AsyncClient` | `pytest >= 8.3` | 비동기 오케스트레이터, SSE 스트림, FastMCP 인메모리 테스트 |

### 4.2 `pyproject.toml` 핵심 명세

```toml
[project]
name = "nexus-agent"
version = "0.1.0"
description = "Production-ready Python LLM Chat & FastMCP Agent Platform"
requires-python = ">=3.11"
dependencies = [
    "fastapi>=0.115.0",
    "uvicorn[standard]>=0.32.0",
    "pydantic>=2.9.0",
    "pydantic-settings>=2.6.0",
    "pyyaml>=6.0.2",
    "sqlalchemy[asyncio]>=2.0.35",
    "aiosqlite>=0.20.0",
    "alembic>=1.14.0",
    "fastmcp>=2.3.0",
    "mcp>=1.2.0",
    "openai>=1.55.0",
    "anthropic>=0.40.0",
    "google-genai>=0.5.0",
    "httpx>=0.27.2",
    "sse-starlette>=2.1.3",
    "cryptography>=43.0.0",
    "structlog>=24.4.0",
    "tiktoken>=0.8.0",
    "typer>=0.13.0",
]

[project.optional-dependencies]
postgres = ["asyncpg>=0.30.0"]
dev = [
    "pytest>=8.3.0",
    "pytest-asyncio>=0.24.0",
    "ruff>=0.7.0",
    "mypy>=1.13.0",
]

[project.scripts]
nexus-agent = "nexus_agent.cli:app"
```

### 4.3 프로젝트 디렉토리 구조 (완전한 스캐폴딩 청사진)

```text
python-mcp-agent/
├── Agent기능PRD.md                     # 본 PRD 문서
├── pyproject.toml                       # 패키지 및 의존성 정의
├── .env.example                         # 환경변수 템플릿
├── Dockerfile                           # 컨테이너 배포용 이미지 정의
├── docker-compose.yml                   # App + (선택) PostgreSQL + (선택) Ollama 구성
├── alembic.ini                          # DB 마이그레이션 설정
│
├── configs/                             # 선언적 설정 파일 디렉토리
│   ├── config.yaml                      # 앱 전역 설정 (엔진 제한, 로깅, UI 기본값)
│   ├── mcp_servers.json                 # 등록된 FastMCP/MCP 서버 목록 및 트랜스포트 정의
│   ├── security_policy.yaml             # HITL 도구 실행 정책 규칙
│   └── presets/                         # 기본 Agent 페르소나 YAML/JSON
│       ├── general_assistant.yaml
│       └── code_mcp_engineer.yaml
│
├── mcp_servers/                         # 드롭인(Drop-in) 내장 FastMCP 서버 디렉토리
│   ├── __init__.py
│   ├── workspace_fs.py                  # 내장 서버 1: 샌드박스 파일 읽기/쓰기/검색
│   ├── web_tools.py                     # 내장 서버 2: 안전한 웹 페이지 페치/HTML->Markdown
│   └── local_sqlite_utils.py            # 내장 서버 3: SQLite 질의/JSON 변환/시스템 시간
│
├── src/
│   └── nexus_agent/
│       ├── __init__.py
│       ├── cli.py                       # Typer CLI (serve, mcp-serve, doctor, db-migrate)
│       ├── main.py                      # FastAPI 앱 팩토리, Lifespan(MCP Hub 기동/종료)
│       │
│       ├── core/                        # 설정, 보안, 로깅, 예외
│       │   ├── config.py                # Settings 로더 (.env + config.yaml 병합)
│       │   ├── security.py              # Fernet 암호화, 경로/SSRF 검증 유틸
│       │   ├── logging.py               # structlog JSON 설정 및 trace_id 바인딩
│       │   └── exceptions.py            # 도메인 표준 예외 클래스
│       │
│       ├── domain/                      # 프레임워크 비의존 도메인 모델 & 인터페이스
│       │   ├── schemas.py               # Pydantic v2 DTO (ChatMessage, AgentEvent 등)
│       │   ├── enums.py                 # PolicyAction, TransportType, RunStatus 등
│       │   └── interfaces.py            # ABC (BaseLLMProvider, BaseMemoryStore, BaseRetriever, PluginHook)
│       │
│       ├── db/                          # 영속성 계층
│       │   ├── session.py               # AsyncEngine, async_sessionmaker
│       │   ├── models.py                # SQLAlchemy ORM 8개 테이블
│       │   ├── repositories.py          # ConversationRepo, MessageRepo, MCPRepo 등
│       │   └── migrations/              # Alembic 버전 스크립트
│       │
│       ├── llm/                         # 멀티 LLM & 로컬 LLM 어댑터
│       │   ├── registry.py              # Provider 인스턴스 팩토리 및 동적 조회
│       │   ├── pricing.py               # 모델별 토큰 단가표 및 비용 계산기 (로컬 모델 $0.00)
│       │   ├── openai_compat.py         # OpenAI, Ollama, vLLM, LM Studio, llama.cpp, OpenRouter 통합 어댑터
│       │   ├── ollama_provider.py       # Ollama 네이티브 관리 확장 (/api/tags, /api/ps, /api/pull)
│       │   ├── local_utils.py           # ThinkTagStreamParser, PromptToolCallFallback, 로컬 런타임 자동 탐지
│       │   ├── anthropic_provider.py    # Anthropic Claude 어댑터 (Thinking 블록 지원)
│       │   └── gemini_provider.py       # Google Gemini 어댑터
│       │
│       ├── mcp_hub/                     # FastMCP Client & Server 런타임
│       │   ├── hub_manager.py           # 다중 MCP 연결 풀, 네임스페이스 매핑, Health Check
│       │   ├── process_runner.py        # mcp_servers/*.py 서브프로세스 관리, 로그 버퍼
│       │   ├── converter.py             # MCP Tool Schema <-> LLM Function Schema 변환기
│       │   └── agent_mcp_server.py      # Agent-as-MCP-Server (--mcp-server 모드 구현)
│       │
│       ├── agent/                       # 에이전트 오케스트레이션 엔진
│       │   ├── orchestrator.py          # ReAct 루프, 병렬 도구 호출, 스트리밍 이벤트 방출
│       │   ├── context_manager.py       # 토큰 카운팅 및 컨텍스트 윈도우 자동 요약
│       │   ├── policy_engine.py         # 3단계 정책 평가기
│       │   ├── hitl_manager.py          # 비동기 Approval Future 레지스트리 & 타임아웃 관리
│       │   └── plugin_loader.py         # Hook 파이프라인 & entry_points 로더
│       │
│       └── api/                         # FastAPI 라우터 계층
│           ├── deps.py                  # DI 컨테이너 (Orchestrator, Hub, DB Session 주입)
│           ├── router.py                # /api/v1 통합 라우터
│           ├── conversations.py         # 대화 세션 CRUD, 내보내기, 검색
│           ├── chat.py                  # SSE 스트리밍, Stop, 메시지 수정/재생성
│           ├── approvals.py             # HITL 승인/거부 결정 API
│           ├── providers.py             # LLM 프로바이더 CRUD & 연결 테스트
│           ├── mcp.py                   # MCP 서버 CRUD, 토글, 리소스/프롬프트 조회, Playground
│           ├── presets.py               # Agent 프리셋 CRUD
│           └── system.py                # Health Check, Usage Metrics, 감사 로그 조회
│
├── static/                              # Zero-build 모던 채팅 Web UI
│   ├── index.html                       # 3-패널 레이아웃 셸
│   ├── css/
│   │   ├── tokens.css                   # 다크/라이트 테마 디자인 토큰
│   │   └── app.css                      # 레이아웃, 카드, 마크다운 스타일
│   ├── js/
│   │   ├── main.js                      # 앱 부트스트랩 및 상태 스토어
│   │   ├── api_client.js                # REST + fetch-based SSE 스트림 파서
│   │   ├── chat_view.js                 # 메시지, Thinking 카드, Tool 카드, HITL 배너 렌더
│   │   ├── sidebar.js                   # 세션 목록, 검색, 프리셋 선택
│   │   ├── inspector.js                 # 우측 패널 (모델 파라미터, MCP 서버 토글, Playground)
│   │   └── markdown_renderer.js         # Marked + Highlight.js + KaTeX + Mermaid 통합 + XSS sanitize
│   └── vendor/                          # (선택) 오프라인 환경용 JS 라이브러리 로컬 캐시
│
└── tests/
    ├── conftest.py                      # In-memory SQLite, MockLLMProvider, FastMCP Test Client
    ├── unit/
    │   ├── test_orchestrator.py
    │   ├── test_policy_hitl.py
    │   ├── test_mcp_converter.py
    │   └── test_context_manager.py
    └── integration/
        ├── test_api_conversations.py
        ├── test_sse_streaming.py
        └── test_fastmcp_end_to_end.py
```

---

## 5. 상세 기능 요구사항 (FR-001 ~ FR-008)

### FR-001: 상용급 채팅 UI/UX
- **FR-001.1 대화 세션 관리**:
  - 새 대화 생성, 제목 자동 생성(첫 번째 사용자 메시지 기반 LLM 요약 또는 앞 40자 Fallback), 제목 수동 편집, 상단 고정(Pin), 삭제, 키워드 전문 검색(`LIKE` / FTS).
  - 대화 내보내기: Markdown(`.md`) 및 구조화 JSON(`.json`, Tool Call 포함) 다운로드.
- **FR-001.2 실시간 스트리밍 & 제어**:
  - SSE 기반 토큰 단위 실시간 렌더링(버퍼링 없는 부드러운 스크롤 추적, 사용자가 위로 스크롤 시 자동 스크롤 일시 해제).
  - **생성 중단(Stop)**: 실행 중인 LLM 스트림 및 대기 중인 Tool/HTTP 태스크를 `AbortSignal` / `asyncio.Task.cancel()`로 즉시 중단하고 부분 응답을 DB에 보존.
- **FR-001.3 리치 콘텐츠 렌더링**:
  - GitHub Flavored Markdown(표, 체크리스트, 인용구), 언어별 코드 문법 강조(`Highlight.js`), 원클릭 **코드 복사 버튼**.
  - `KaTeX` 인라인/블록 수식 렌더링 및 `Mermaid` 다이어그램 실시간 SVG 렌더링(구문 오류 시 원문 코드 블록으로 안전 폴백).
  - 모든 HTML 출력은 XSS 방어(`DOMPurify` 또는 엄격한 sanitizer)를 거친다.
- **FR-001.4 에이전트 실행 가시화 카드**:
  - **Reasoning / Thinking 카드**: `thinking_delta` 이벤트를 접기/펼치기 가능한 아코디언 박스로 표시하고 소요 시간(예: `Thought for 3.2s`)을 노출.
  - **Tool Call 타임라인 카드**: 호출된 서버명/도구명, JSON 인자(접기 가능), 상태 배지(`Running` / `Waiting Approval` / `Success` / `Error` / `Denied`), 소요 시간(`ms`), 반환 결과 미리보기 표시.
- **FR-001.5 대화 편집 & 멀티모달 입력**:
  - 마지막 어시스턴트 응답 **재생성(Regenerate)** 및 과거 사용자 메시지 **수정 후 분기 재실행**(해당 시점 이후 메시지 아카이브/교체).
  - 이미지(`.png`, `.jpg`, `.webp`) 및 텍스트/코드 파일(`.txt`, `.md`, `.py`, `.json`, `.csv`, `.pdf` 텍스트 추출) 드래그앤드롭 첨부.
  - 다크/라이트 모드 토글, 키보드 단축키(`Enter` 전송, `Shift+Enter` 줄바꿈, `Ctrl/Cmd+K` 새 대화, `Esc` 생성 중단).

### FR-002: 멀티 LLM 프로바이더 & 모델 관리
- **FR-002.1 통합 어댑터 인터페이스**:
  - 모든 LLM 호출은 `BaseLLMProvider`를 통해 정규화되며, 벤더별 Tool Call 스키마/스트림 청크 차이를 내부에서 흡수한다.
- **FR-002.2 내장 프로바이더**:
  1. `OpenAICompatibleProvider`: `base_url` 설정을 통해 OpenAI 공식, Azure OpenAI, **Ollama(`http://localhost:11434/v1`)**, **vLLM**, **OpenRouter**, **LM Studio** 모두 단일 어댑터로 지원.
  2. `AnthropicProvider`: Claude 시리즈 지원, `thinking` 블록(`thinking_delta`) 및 `tool_use`/`tool_result` 블록 매핑.
  3. `GeminiProvider`: `google-genai` SDK 기반, Gemini 모델 시리즈 및 멀티모달/Function Calling 매핑.
- **FR-002.3 런타임 관리 & 파라미터 제어**:
  - UI 설정 모달에서 프로바이더 추가/수정/삭제 및 **연결 테스트(Ping & 모델 목록 조회)** 지원. API 키는 DB 저장 시 Fernet으로 암호화하고 응답 시 마스킹(`sk-***1234`)한다.
  - 대화별 또는 프리셋별 파라미터 오버라이드: `temperature` (0.0~2.0), `max_tokens`, `top_p`, `system_prompt`, `reasoning_effort` (`low`/`medium`/`high`).
- **FR-002.4 복원력(Resilience)**:
  - 일시적 네트워크 오류/429 Rate Limit 발생 시 지수 백오프(최대 3회) 재시도, 설정 시 Fallback 모델 자동 전환 옵션 제공.
- **FR-002.5 로컬 LLM(On-Premise / Offline) 전용 지원**:
  - **지원 런타임 프리셋 & 자동 탐지**: **Ollama**(`http://localhost:11434/v1`), **LM Studio**(`http://localhost:1234/v1`), **vLLM / SGLang**(`http://localhost:8000/v1`), **llama.cpp `llama-server`**(`http://localhost:8080/v1`), **LocalAI** 원클릭 프리셋 제공. `GET /api/v1/providers/local/discover` 호출 시 로컬 포트를 비동기 스캔(`/v1/models` 및 Ollama `/api/tags`)하여 실행 중인 런타임과 설치된 모델 목록을 UI에 자동 제안한다.
  - **무인증 연결 & 비용 `$0.00` 처리**: 로컬 LLM은 API 키가 비어 있어도 내부 더미 키(`"local-no-key"`)를 주입해 연결을 허용하며, `is_local=true` 프로바이더의 `usage_logs` 예상 비용은 항상 `$0.00`으로 기록한다.
  - **Capability 감지 & Tool Calling 폴백**: 모델별 네이티브 Function Calling 지원 여부(예: Qwen2.5/3, Llama-3.1/3.3, Mistral 등은 지원; 구형/경량 모델은 미지원)를 메타데이터로 판별한다. 미지원 모델에서도 MCP 도구를 쓸 수 있도록 선택적 **Prompt-based ReAct Fallback**(`<tool_call>{"name": ..., "arguments": ...}</tool_call>` XML/JSON 블록 파싱) 모드 또는 UI 호환성 경고 배지를 제공한다.
  - **로컬 추론 모델 `<think>` 태그 실시간 스트림 파싱**: DeepSeek-R1, QwQ, Qwen3 등 로컬 추론 모델이 `reasoning_content` 필드 또는 일반 텍스트 스트림 내 `<think>...</think>` 태그로 출력하는 추론 과정을 실시간 분리하여 표준 `thinking_delta` / `text_delta` SSE 이벤트로 변환한다.
  - **로컬 전용 파라미터 & Cold-start 타임아웃 분리**: `extra_body`를 통해 Ollama(`num_ctx`, `keep_alive`, `num_gpu`, `repeat_penalty`), vLLM(`repetition_penalty`, `min_p`) 등 런타임 특화 옵션을 전달한다. 대형 로컬 모델의 초기 VRAM 적재(Cold-start) 지연을 고려해 클라우드 기본 타임아웃과 분리된 `timeout_seconds`(기본 `240`초)를 적용한다.
  - **Ollama 네이티브 관리 API 연동**: Ollama 프로바이더에 한해 적재 중인 VRAM 모델 상태 조회(`/api/ps`) 및 UI에서 모델 다운로드 진행률 스트리밍(`/api/pull`)을 지원한다.
  - **완전 오프라인 / 폐쇄망 모드 (`OFFLINE_MODE=true`)**: 활성화 시 외부 CDN 스크립트 로딩을 차단하고 `static/vendor/` 로컬 번들만 서빙하며, 외부 호스트로의 텔레메트리·업데이트 확인 요청을 원천 차단한다.

### FR-003: Agent 오케스트레이션 엔진
- **FR-003.1 ReAct 실행 루프**:
  - `LLM 추론 → Tool Call 추출 → 정책 검사(HITL) → MCP 도구 실행 → 결과를 컨텍스트에 주입 → 재추론` 루프를 `max_iterations` (기본 12, 설정 가능 1~30) 내에서 반복한다.
  - 최대 반복 횟수 도달 시 루프를 강제 종료하고 사용자에게 현재까지 수집된 정보로 최종 요약을 생성하도록 유도한다.
- **FR-003.2 병렬 도구 호출 (Parallel Tool Calling)**:
  - 한 턴에 LLM이 여러 독립적인 `tool_calls`를 반환하면, 정책 평가 후 허용된 도구들을 `asyncio.gather(..., return_exceptions=True)`로 병렬 실행하여 총 지연시간을 단축한다.
- **FR-003.3 컨텍스트 윈도우 관리 & 자동 요약(Compaction)**:
  - `tiktoken`(또는 모델 근사치)으로 매 턴 프롬프트 토큰을 계산한다.
  - 모델 컨텍스트 한도의 `80%` 초과 시 오래된 대화 턴과 장황한 Tool 출력(예: 4,000자 이상 파일 내용)을 요약 노드로 압축(Compaction)하거나 슬라이딩 윈도우로 절단하되, **System Prompt와 최근 N턴은 항상 보존**한다.
- **FR-003.4 도구 오류 자가복구**:
  - MCP 도구 실행이 예외 또는 `isError=True`를 반환해도 오케스트레이터를 즉시 중단하지 않고, 구조화된 에러 메시지(`ToolExecutionError: <reason>`)를 LLM에 되돌려주어 LLM이 인자를 수정하거나 대안 도구를 선택할 수 있게 한다.
- **FR-003.5 Agent 프리셋 (페르소나)**:
  - `이름 + 아이콘 + System Prompt + 기본 모델 + 파라미터 + 허용 MCP 서버/도구 화이트리스트`를 하나의 프리셋으로 저장해 대화 시작 시 선택할 수 있다.

### FR-004: FastMCP 클라이언트 허브 (MCP Host)
- **FR-004.1 다중 트랜스포트 연결**:
  - `stdio`: 로컬 Python/Node/uvx/npx 커맨드 실행형 MCP 서버 연결.
  - `streamable-http`: 최신 MCP 표준 HTTP 스트리밍 서버 연결 (Bearer 토큰/커스텀 헤더 지원).
  - `sse`: 레거시 원격 SSE MCP 서버 호환 연결.
- **FR-004.2 자동 Discovery & 네임스페이스 격리**:
  - 서버 연결 시 `list_tools()`, `list_resources()`, `list_prompts()`를 자동 호출해 내부 레지스트리에 캐싱한다.
  - 모든 도구명은 `{server_id}__{original_tool_name}` 형식으로 정규화하여 다중 서버 간 이름 충돌을 방지한다(예: `workspace__read_file`, `github__get_issue`).
- **FR-004.3 동적 제어 & 상태 모니터링**:
  - 서버별 Enable/Disable 토글(비활성화 시 LLM `tools` 목록에서 즉시 제외), 수동 재연결(Reconnect), 주기적 Health Check(Ping 실패 시 상태를 `degraded`/`disconnected`로 갱신 및 지수 백오프 재연결).
  - 대화방 단위로 특정 MCP 서버나 도구만 선택 활성화할 수 있다.
- **FR-004.4 MCP Resource & Prompt 일급 지원**:
  - 채팅 입력창에서 `@` 입력 시 등록된 MCP Resource 목록을 자동완성으로 띄우고, 선택 시 `read_resource(uri)` 내용을 컨텍스트에 첨부한다.
  - `/` 입력 시 등록된 MCP Prompt 템플릿을 슬래시 명령어로 실행해 인자를 채워 넣을 수 있다.
- **FR-004.5 Tool Playground (단독 실행기)**:
  - 우측 인스펙터 또는 MCP 관리 탭에서 LLM을 거치지 않고도 특정 MCP 도구의 JSON Schema 기반 폼을 자동 생성해 파라미터를 직접 입력·실행하고 Raw 응답을 테스트할 수 있다.

### FR-005: 내장 FastMCP 서버 실행기 & Agent-as-MCP-Server
- **FR-005.1 드롭인 커스텀 FastMCP 서버 호스팅**:
  - `mcp_servers/` 폴더에 `FastMCP(...)` 인스턴스를 가진 `.py` 파일을 추가하거나 UI에서 경로를 등록하면 `ManagedMCPRunner`가 이를 서브프로세스로 기동·감시한다.
  - 프로세스 stdout/stderr 로그를 링 버퍼(최근 500줄)에 보관해 UI 로그 뷰어로 실시간 확인 가능하며, 비정상 종료 시 자동 재시작(최대 3회) 및 실행 타임아웃(기본 30초)을 적용한다.
- **FR-005.2 기본 제공 내장 FastMCP 서버 3종 (즉시 실행 가능)**:
  1. `workspace_fs`: 지정된 샌드박스 루트(`WORKSPACE_ROOT`) 내 파일 목록 조회, 읽기, 쓰기, 텍스트 검색(Path Traversal 차단 필수).
  2. `web_tools`: URL 본문 페치 및 Markdown 변환, JSON API GET 조회(사설 IP/메타데이터 대역 SSRF 차단 필수).
  3. `local_sqlite_utils`: 읽기 전용/지정 DB SQLite 질의, 현재 일시/타임존 변환, UUID/해시/JSON 포매팅 유틸리티.
- **FR-005.3 Agent-as-MCP-Server 모드 (`--mcp-server`)**:
  - `uv run nexus-agent mcp-serve --transport stdio|http --port 8090` 명령으로 NexusAgent 전체를 하나의 FastMCP 서버로 노출한다.
  - 외부 MCP 클라이언트에게 아래 3개 핵심 도구를 제공한다:
    - `ask_agent(prompt: str, preset_id: str = "default", conversation_id: str | None = None) -> dict`: 지정 프리셋과 연결된 하위 도구들을 사용해 에이전트 턴 실행 후 최종 답변과 사용된 도구 목록 반환.
    - `list_presets() -> list[dict]`: 사용 가능한 Agent 프리셋 목록 조회.
    - `get_conversation_summary(conversation_id: str) -> dict`: 특정 대화의 요약 및 최근 상태 조회.

### FR-006: Human-in-the-Loop (HITL) 보안 및 정책 엔진
- **FR-006.1 3단계 실행 정책**:
  - `AUTO_ALLOW`: 사용자 확인 없이 즉시 실행 (기본값: 읽기 전용 조회 도구).
  - `REQUIRE_APPROVAL`: 실행 전 오케스트레이터를 일시 정지하고 UI에 승인 요청 카드를 띄움 (기본값: 파일 쓰기/수정/삭제, 외부 상태 변경 API).
  - `DENY`: 호출 자체를 차단하고 차단 사유를 LLM에게 전달 (예: `.env` 읽기, 위험 명령 패턴).
- **FR-006.2 정책 매칭 우선순위**:
  1. 인자 패턴 규칙(예: `path` 인자에 `..` 또는 `.env` 포함 시 `DENY`)
  2. 특정 도구 규칙(`workspace_fs__write_file` → `REQUIRE_APPROVAL`)
  3. 서버 기본 정책(`server_id` 단위 기본값)
  4. 전역 기본 정책(안전 우선 기본값: 읽기 힌트 없으면 `REQUIRE_APPROVAL` 또는 설정 가능)
- **FR-006.3 승인 워크플로우 & UX**:
  - 사용자는 UI 승인 카드에서 다음 4가지 중 하나를 선택할 수 있다:
    1. **1회 승인 (Approve Once)**: 현재 호출만 실행.
    2. **세션 허용 (Approve for Session)**: 현재 대화 세션 동안 동일 도구(`server__tool`)를 자동 허용 캐시에 추가.
    3. **인자 수정 후 승인 (Edit & Approve)**: JSON 인자를 직접 수정한 뒤 실행.
    4. **거부 (Reject)**: 거부 사유(예: `"경로를 output/로 변경해서 다시 시도해"`)를 입력하면 LLM에 피드백으로 전달되어 에이전트가 수정 재시도 가능.
  - 승인 대기 타임아웃(기본 300초) 초과 시 자동 `DENY(timeout)` 처리되어 서버 리소스 누수를 방지한다.
- **FR-006.4 감사 로그 (Audit Trail)**:
  - 모든 도구 호출은 `tool_executions` 및 `approval_requests` 테이블에 호출 주체, 원본/수정 인자, 적용 정책, 승인자 결정, 실행 시간, 결과 해시를 영구 기록한다.

### FR-007: 영속성, 메모리 및 RAG 확장 슬롯
- **FR-007.1 대화 및 실행 상태 영속화**:
  - 서버 재시작 후에도 대화 목록, 메시지, Thinking 내용, Tool Call 인자/결과, 승인 이력이 100% 복원된다.
- **FR-007.2 확장 인터페이스 (Phase 3 대비 슬롯 내장)**:
  - `BaseMemoryStore`: 장기 사용자 선호/사실(Long-term Fact Memory) 저장·조회 추상 인터페이스 및 SQLite 기반 기본 No-op/Keyword 구현체.
  - `BaseRetriever`: RAG 문서 청킹·벡터 검색 추상 인터페이스(오케스트레이터 훅에서 자동 컨텍스트 주입 가능하도록 설계).

### FR-008: 설정 관리, 관측성 및 운영 대시보드
- **FR-008.1 계층적 설정**:
  - 우선순위: `DB 런타임 설정(UI 변경)` > `환경변수(.env)` > `configs/config.yaml` > `코드 기본값`.
- **FR-008.2 관측성 & 비용/사용량 대시보드**:
  - 매 LLM 응답마다 `prompt_tokens`, `completion_tokens`, `estimated_cost_usd`, `latency_ms`를 `usage_logs`에 누적.
  - UI 상단 또는 대시보드 탭에서 일/주/월별 토큰 사용량, 예상 비용, 모델별 비율, 도구별 성공률/평균 지연시간을 조회한다.
  - 모든 요청과 에이전트 턴은 고유 `trace_id`를 발급받아 `structlog` JSON 로그에 기록된다.

---

## 6. 데이터 모델 및 DB 스키마

### 6.1 엔티티 관계 다이어그램 (ERD)

```mermaid
erDiagram
    AGENT_PRESETS ||--o{ CONVERSATIONS : "uses (optional)"
    LLM_PROVIDERS ||--o{ CONVERSATIONS : "default provider"
    CONVERSATIONS ||--o{ MESSAGES : "contains"
    CONVERSATIONS ||--o{ TOOL_EXECUTIONS : "tracks"
    CONVERSATIONS ||--o{ USAGE_LOGS : "records"
    MESSAGES ||--o{ TOOL_EXECUTIONS : "triggers"
    TOOL_EXECUTIONS ||--o| APPROVAL_REQUESTS : "requires (optional)"
    MCP_SERVERS ||--o{ TOOL_EXECUTIONS : "executes on"

    CONVERSATIONS {
        string id PK "UUID"
        string title
        string preset_id FK
        string provider_id FK
        string model_name
        json model_params
        boolean is_pinned
        boolean is_archived
        datetime created_at
        datetime updated_at
    }

    MESSAGES {
        string id PK "UUID"
        string conversation_id FK
        string role "system|user|assistant|tool"
        text content
        text thinking_content
        json tool_calls "assistant tool calls"
        string tool_call_id "for role=tool"
        json attachments
        string status "completed|streaming|stopped|error"
        datetime created_at
    }

    TOOL_EXECUTIONS {
        string id PK "UUID"
        string conversation_id FK
        string message_id FK
        string mcp_server_id FK
        string tool_call_id
        string namespaced_tool "server__tool"
        json arguments
        json result_payload
        boolean is_error
        string policy_applied "AUTO_ALLOW|REQUIRE_APPROVAL|DENY"
        string status "pending|waiting_approval|running|success|error|denied"
        integer duration_ms
        datetime created_at
    }

    APPROVAL_REQUESTS {
        string id PK "UUID"
        string tool_execution_id FK
        string conversation_id FK
        string status "pending|approved_once|approved_session|edited|rejected|expired"
        json requested_args
        json resolved_args
        string decision_reason
        datetime expires_at
        datetime resolved_at
    }

    MCP_SERVERS {
        string id PK "slug e.g. workspace_fs"
        string display_name
        string transport "stdio|streamable_http|sse"
        json connection_config "command, args, url, encrypted_headers"
        boolean is_builtin
        boolean is_enabled
        string default_policy "AUTO_ALLOW|REQUIRE_APPROVAL|DENY"
        json tool_policies "per-tool policy override"
        string health_status "connected|disconnected|error"
        datetime last_checked_at
    }

    LLM_PROVIDERS {
        string id PK "UUID or slug"
        string name
        string provider_type "openai_compat|ollama|anthropic|gemini"
        string base_url
        text encrypted_api_key
        json available_models
        json model_capabilities "tool_calling, vision, thinking flags"
        json extra_params "num_ctx, keep_alive, repetition_penalty"
        boolean is_local
        integer timeout_seconds
        boolean is_default
        boolean is_enabled
        datetime created_at
    }

    AGENT_PRESETS {
        string id PK "slug"
        string name
        string description
        text system_prompt
        string default_provider_id
        string default_model
        json model_params
        json allowed_mcp_servers
        datetime created_at
    }

    USAGE_LOGS {
        string id PK "UUID"
        string conversation_id FK
        string provider_id
        string model_name
        integer prompt_tokens
        integer completion_tokens
        float estimated_cost_usd
        integer latency_ms
        datetime created_at
    }
```

### 6.2 테이블 상세 및 인덱스 명세

1. **`conversations`**:
   - 인덱스: `idx_conv_updated` (`is_archived`, `is_pinned DESC`, `updated_at DESC`) — 좌측 사이드바 정렬 고속화.
2. **`messages`**:
   - 인덱스: `idx_msg_conv_created` (`conversation_id`, `created_at ASC`) — 대화 히스토리 순차 로드.
   - 주의: `role='assistant'` 메시지가 Tool Call을 포함할 경우 `tool_calls` JSON 필드에 `[{id, name, arguments}]` 형태로 저장하며, 각 도구 결과는 `role='tool'`, `tool_call_id=...`로 별도 행에 저장해 OpenAI/Anthropic/Gemini 포맷 간 무손실 변환을 보장한다.
3. **`tool_executions`**:
   - 인덱스: `idx_tool_exec_conv` (`conversation_id`, `created_at DESC`), `idx_tool_exec_server` (`mcp_server_id`, `status`).
4. **`approval_requests`**:
   - 인덱스: `idx_approval_status` (`status`, `expires_at`). 서버 재기동 시 남아있는 `pending` 건은 시작 훅에서 일괄 `expired` 처리한다.
5. **`mcp_servers`**:
   - `connection_config` 내 민감 헤더(`Authorization`, `X-API-Key`)는 저장 전 Fernet 암호화 키로 래핑한다.
6. **`llm_providers`**:
   - `encrypted_api_key`: Fernet 토큰 문자열 저장. 로컬 Ollama/LM Studio/vLLM/llama.cpp 등(`is_local=true`) 키가 불필요한 경우 `NULL` 또는 빈 값을 허용하고 런타임 호출 시 더미 키를 사용한다.
   - `extra_params` & `model_capabilities`: 로컬 런타임 기본 옵션(`{"num_ctx": 32768, "keep_alive": "15m"}`) 및 모델별 `tool_calling`/`thinking`/`vision` 지원 여부를 캐싱한다.
7. **`agent_presets`**:
   - `allowed_mcp_servers`: `null`이면 활성화된 모든 MCP 서버 허용, 리스트(`["workspace_fs"]`)면 해당 서버만 바인딩.
8. **`usage_logs`**:
   - 인덱스: `idx_usage_created` (`created_at DESC`, `model_name`).

### 6.3 핵심 Pydantic v2 도메인 스키마 (`src/nexus_agent/domain/schemas.py`)

```python
from datetime import datetime
from enum import Enum
from typing import Any, Literal
from pydantic import BaseModel, Field


class Role(str, Enum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class PolicyAction(str, Enum):
    AUTO_ALLOW = "AUTO_ALLOW"
    REQUIRE_APPROVAL = "REQUIRE_APPROVAL"
    DENY = "DENY"


class TransportType(str, Enum):
    STDIO = "stdio"
    STREAMABLE_HTTP = "streamable_http"
    SSE = "sse"


class ToolCall(BaseModel):
    id: str
    name: str  # namespaced: "{server_id}__{tool_name}"
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolResult(BaseModel):
    tool_call_id: str
    name: str
    content: str
    is_error: bool = False
    duration_ms: int = 0
    raw_payload: Any | None = None


class Attachment(BaseModel):
    filename: str
    mime_type: str
    content_base64: str | None = None
    extracted_text: str | None = None


class ChatMessage(BaseModel):
    role: Role
    content: str = ""
    thinking_content: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)
    tool_call_id: str | None = None
    attachments: list[Attachment] = Field(default_factory=list)


class ModelParams(BaseModel):
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    max_tokens: int = Field(default=4096, ge=1, le=200000)
    top_p: float = Field(default=1.0, ge=0.0, le=1.0)
    reasoning_effort: Literal["low", "medium", "high"] | None = None
    extra_body: dict[str, Any] = Field(default_factory=dict)  # Ollama num_ctx/keep_alive 등


class LLMProviderConfig(BaseModel):
    id: str
    name: str
    provider_type: Literal["openai_compat", "ollama", "anthropic", "gemini"]
    base_url: str | None = None
    is_local: bool = False
    timeout_seconds: int = Field(default=240, ge=10, le=1800)
    extra_params: dict[str, Any] = Field(default_factory=dict)
    available_models: list[str] = Field(default_factory=list)
    is_default: bool = False
    is_enabled: bool = True


class MCPServerConfig(BaseModel):
    id: str
    display_name: str
    transport: TransportType
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    is_enabled: bool = True
    default_policy: PolicyAction = PolicyAction.REQUIRE_APPROVAL
    tool_policies: dict[str, PolicyAction] = Field(default_factory=dict)
    timeout_seconds: int = 30


class AgentEvent(BaseModel):
    """SSE 스트림으로 전송되는 표준 이벤트 엔벨로프"""
    event: Literal[
        "message_start",
        "thinking_delta",
        "text_delta",
        "tool_call_start",
        "approval_required",
        "approval_resolved",
        "tool_call_result",
        "usage",
        "error",
        "done",
    ]
    data: dict[str, Any]
    timestamp: datetime = Field(default_factory=datetime.utcnow)
```

---

## 7. REST API 및 SSE 스트리밍 프로토콜 명세

### 7.1 REST API 엔드포인트 일람 (`/api/v1`)

| 도메인 | Method & Path | 설명 |
|---|---|---|
| **Conversations** | `GET /api/v1/conversations?q=&archived=false` | 대화 목록 조회 (핀 우선, 최신순, 검색) |
| | `POST /api/v1/conversations` | 새 대화 생성 (`preset_id`, `provider_id`, `model_name`, `model_params`) |
| | `GET /api/v1/conversations/{id}` | 대화 메타데이터 + 전체 메시지 + Tool 실행 이력 조회 |
| | `PATCH /api/v1/conversations/{id}` | 제목, 고정(`is_pinned`), 모델/파라미터 변경 |
| | `DELETE /api/v1/conversations/{id}` | 대화 삭제 (Cascade) |
| | `GET /api/v1/conversations/{id}/export?format=md\|json` | 대화 내보내기 파일 다운로드 |
| **Chat & Turn** | `POST /api/v1/conversations/{id}/messages` | 사용자 메시지 전송 및 **SSE 스트리밍** 응답 시작 |
| | `POST /api/v1/conversations/{id}/stop` | 현재 실행 중인 에이전트 턴 즉시 중단 |
| | `POST /api/v1/conversations/{id}/regenerate` | 마지막 Assistant 턴 재실행 (SSE 스트리밍) |
| | `PATCH /api/v1/conversations/{id}/messages/{msg_id}` | 과거 사용자 메시지 수정 후 이후 분기 재실행 (SSE) |
| **HITL Approvals** | `GET /api/v1/approvals/pending` | 현재 대기 중인 승인 요청 목록 조회 |
| | `POST /api/v1/approvals/{approval_id}/decision` | 승인 결정(`approved_once`, `approved_session`, `edited`, `rejected`) 전달 |
| **LLM Providers** | `GET /api/v1/providers` | 등록된 LLM 프로바이더 목록 조회 (API 키 마스킹) |
| | `POST /api/v1/providers` | 새 LLM 프로바이더 등록 (키 Fernet 암호화, 로컬 무인증 지원) |
| | `PATCH /api/v1/providers/{id}` | 프로바이더 설정 수정 |
| | `DELETE /api/v1/providers/{id}` | 프로바이더 삭제 |
| | `POST /api/v1/providers/{id}/test` | 연결 테스트 및 모델 목록 동기화 |
| | `GET /api/v1/providers/local/discover` | 로컬 Ollama/LM Studio/vLLM/llama.cpp 포트 자동 탐지 및 모델 목록 조회 |
| | `GET /api/v1/providers/{id}/runtime-status` | 로컬 런타임 VRAM 적재 모델 상태 조회 (Ollama `/api/ps` 등) |
| | `POST /api/v1/providers/{id}/models/pull` | (Ollama 전용) 로컬 모델 다운로드 진행률 SSE 스트리밍 |
| **MCP Hub** | `GET /api/v1/mcp/servers` | 등록된 MCP 서버 목록, 상태, 노출 도구 수 조회 |
| | `POST /api/v1/mcp/servers` | 신규 MCP 서버 등록 및 즉시 연결 시도 |
| | `PATCH /api/v1/mcp/servers/{id}` | Enable/Disable 토글, 정책(`default_policy`, `tool_policies`) 수정 |
| | `POST /api/v1/mcp/servers/{id}/reconnect` | 강제 재연결 및 Tool/Resource/Prompt 재탐색 |
| | `GET /api/v1/mcp/servers/{id}/logs` | 내장 서브프로세스 stdout/stderr 최근 로그 조회 |
| | `GET /api/v1/mcp/tools` | 활성화된 전체 네임스페이스 도구(`server__tool`) 스키마 조회 |
| | `POST /api/v1/mcp/tools/execute` | Tool Playground 단건 직접 실행 (정책 검사 적용) |
| | `GET /api/v1/mcp/resources` & `POST /api/v1/mcp/resources/read` | MCP Resource 목록 및 내용 읽기 (`@멘션`용) |
| | `GET /api/v1/mcp/prompts` & `POST /api/v1/mcp/prompts/render` | MCP Prompt 목록 및 렌더링 (`/슬래시`용) |
| **Presets** | `GET /api/v1/presets` / `POST` / `PATCH` / `DELETE` | Agent 프리셋 관리 |
| **System** | `GET /api/v1/health` | 서버, DB, 활성 MCP 서버 상태 반환 |
| | `GET /api/v1/metrics?range=7d` | 토큰, 비용(USD), 도구 호출 통계 반환 |

### 7.2 주요 요청/응답 JSON 계약 예시

#### 1) 메시지 전송 및 SSE 시작 (`POST /api/v1/conversations/{id}/messages`)
**Request Body**:
```json
{
  "content": "logs/app.log에서 ERROR 라인을 찾아 요약하고 summary.md로 저장해줘.",
  "model_override": {
    "provider_id": "openai-main",
    "model_name": "gpt-4.1",
    "temperature": 0.3
  },
  "enabled_mcp_servers": ["workspace_fs", "local_sqlite_utils"],
  "attached_resources": [
    { "server_id": "workspace_fs", "uri": "file:///workspace/README.md" }
  ],
  "attachments": []
}
```
**Response Headers**:
- `Content-Type: text/event-stream; charset=utf-8`
- `Cache-Control: no-cache`
- `X-Trace-Id: tr_9f3c2a1b`

#### 2) HITL 승인 결정 (`POST /api/v1/approvals/{approval_id}/decision`)
**Request Body**:
```json
{
  "decision": "edited",
  "modified_arguments": {
    "path": "reports/summary.md",
    "content": "# Error Summary\n..."
  },
  "reason": "루트 대신 reports 폴더에 저장하도록 경로 변경"
}
```
**Response (`200 OK`)**:
```json
{
  "approval_id": "apr_01J...",
  "status": "edited",
  "resolved_at": "2026-12-08T14:35:12Z"
}
```

### 7.3 SSE 스트리밍 이벤트 프로토콜 상세 명세

프론트엔드는 `fetch()` + `ReadableStream`으로 아래 SSE 이벤트를 파싱한다(`EventSource`는 GET 전용이므로 POST 스트리밍에는 `fetch` 사용).

```text
event: message_start
data: {"message_id": "msg_101", "conversation_id": "conv_01", "trace_id": "tr_9f3c", "model": "gpt-4.1"}

event: thinking_delta
data: {"message_id": "msg_101", "delta": "먼저 logs/app.log 파일을 읽기 위해 workspace_fs__read_file을 호출해야 합니다."}

event: tool_call_start
data: {"tool_execution_id": "tex_01", "tool_call_id": "call_abc", "server_id": "workspace_fs", "tool_name": "read_file", "namespaced_tool": "workspace_fs__read_file", "arguments": {"path": "logs/app.log"}, "policy": "AUTO_ALLOW"}

event: tool_call_result
data: {"tool_execution_id": "tex_01", "tool_call_id": "call_abc", "status": "success", "is_error": false, "duration_ms": 18, "preview": "2026-12-08 ERROR DB timeout..."}

event: tool_call_start
data: {"tool_execution_id": "tex_02", "tool_call_id": "call_def", "server_id": "workspace_fs", "tool_name": "write_file", "namespaced_tool": "workspace_fs__write_file", "arguments": {"path": "summary.md", "content": "..."}, "policy": "REQUIRE_APPROVAL"}

event: approval_required
data: {"approval_id": "apr_01", "tool_execution_id": "tex_02", "namespaced_tool": "workspace_fs__write_file", "arguments": {"path": "summary.md", "content": "..."}, "expires_in_seconds": 300}

event: approval_resolved
data: {"approval_id": "apr_01", "decision": "approved_once", "resolved_arguments": {"path": "summary.md", "content": "..."}}

event: tool_call_result
data: {"tool_execution_id": "tex_02", "tool_call_id": "call_def", "status": "success", "is_error": false, "duration_ms": 12, "preview": "Successfully wrote 420 bytes to summary.md"}

event: text_delta
data: {"message_id": "msg_101", "delta": "`logs/app.log` 분석을 완료하여 `summary.md`에 저장했습니다.\n\n"}

event: usage
data: {"prompt_tokens": 1420, "completion_tokens": 215, "estimated_cost_usd": 0.0049, "latency_ms": 2340}

event: done
data: {"message_id": "msg_101", "finish_reason": "stop", "iterations": 3}
```

에러 발생 시:
```text
event: error
data: {"code": "LLM_RATE_LIMIT", "message": "OpenAI API 429 rate limit exceeded after 3 retries.", "recoverable": true}
```

---

## 8. 핵심 코드 아키텍처 및 확장성 설계 (구현 청사진)

이 섹션은 개발자가 핵심 모듈을 구현할 때 따라야 할 정확한 Python 인터페이스 시그니처와 구현 골격을 정의한다.

### 8.1 LLM 추상화 인터페이스 (`src/nexus_agent/domain/interfaces.py`)

```python
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from typing import Any
from pydantic import BaseModel
from nexus_agent.domain.schemas import ChatMessage, ModelParams, ToolCall


class LLMStreamChunk(BaseModel):
    type: str  # "thinking_delta" | "text_delta" | "tool_call" | "usage"
    delta: str = ""
    tool_call: ToolCall | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0


class BaseLLMProvider(ABC):
    """모든 LLM 어댑터가 구현해야 하는 표준 인터페이스"""

    @abstractmethod
    async def stream_chat(
        self,
        messages: list[ChatMessage],
        model: str,
        params: ModelParams,
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[LLMStreamChunk]:
        """표준화된 비동기 스트림 청크를 방출한다."""
        yield  # type: ignore[misc]

    @abstractmethod
    async def list_models(self) -> list[str]:
        """사용 가능한 모델 ID 목록을 조회한다."""

    @abstractmethod
    async def health_check(self) -> bool:
        """API 키 및 엔드포인트 유효성을 점검한다."""
```

#### 8.1.1 로컬 LLM 어댑터 및 `<think>` 스트림 파서 구현 패턴 (`src/nexus_agent/llm/local_utils.py` & `openai_compat.py`)

로컬 추론 모델(DeepSeek-R1, QwQ, Qwen3 등)이 본문 청크에 `<think>...</think>` 태그를 섞어 출력할 때, 태그가 청크 경계(예: `"<thi"` + `"nk>"`)에 걸리더라도 안전하게 분리해 `thinking_delta`와 `text_delta`로 라우팅하는 상태 머신 파서를 사용한다.

```python
import httpx
from openai import AsyncOpenAI


class ThinkTagStreamParser:
    """청크 경계 분할에 안전한 <think>...</think> 실시간 스트림 분리 파서"""

    OPEN_TAG = "<think>"
    CLOSE_TAG = "</think>"

    def __init__(self) -> None:
        self._buf = ""
        self._in_think = False

    def feed(self, chunk: str) -> list[tuple[str, str]]:
        """입력 청크를 받아 [('thinking_delta'|'text_delta', delta), ...] 리스트 반환"""
        self._buf += chunk
        events: list[tuple[str, str]] = []

        while self._buf:
            tag = self.CLOSE_TAG if self._in_think else self.OPEN_TAG
            idx = self._buf.find(tag)
            if idx != -1:
                if idx > 0:
                    ev_type = "thinking_delta" if self._in_think else "text_delta"
                    events.append((ev_type, self._buf[:idx]))
                self._buf = self._buf[idx + len(tag):]
                self._in_think = not self._in_think
                continue

            # 태그 일부가 버퍼 끝에 걸렸을 가능성을 대비해 (len(tag) - 1) 글자만 보류
            keep = len(tag) - 1
            if len(self._buf) > keep:
                emit = self._buf[:-keep]
                self._buf = self._buf[-keep:]
                ev_type = "thinking_delta" if self._in_think else "text_delta"
                events.append((ev_type, emit))
            break
        return events

    def flush(self) -> list[tuple[str, str]]:
        if not self._buf:
            return []
        ev_type = "thinking_delta" if self._in_think else "text_delta"
        out = [(ev_type, self._buf)]
        self._buf = ""
        return out


def build_openai_compat_client(
    base_url: str | None,
    api_key: str | None,
    timeout_seconds: int = 240,
) -> AsyncOpenAI:
    """로컬 LLM(무인증, 긴 Cold-start 타임아웃)과 클라우드 OpenAI를 단일 팩토리로 생성"""
    return AsyncOpenAI(
        base_url=base_url or "https://api.openai.com/v1",
        api_key=api_key or "local-no-key",
        timeout=httpx.Timeout(connect=10.0, read=float(timeout_seconds), write=30.0, pool=10.0),
    )
```

### 8.2 확장 슬롯: Plugin Hook, Memory, RAG 인터페이스

```python
class PluginHook(ABC):
    """오케스트레이터 생명주기 가로채기(Intercept) 훅"""

    async def before_llm_call(self, ctx: dict[str, Any], messages: list[ChatMessage]) -> list[ChatMessage]:
        return messages

    async def before_tool_call(self, ctx: dict[str, Any], tool_call: ToolCall) -> ToolCall:
        return tool_call

    async def after_tool_call(self, ctx: dict[str, Any], tool_call: ToolCall, result: str) -> str:
        return result

    async def on_error(self, ctx: dict[str, Any], error: Exception) -> None:
        return None


class BaseMemoryStore(ABC):
    """장기 메모리 확장 슬롯 (Phase 3에서 Vector/Graph 메모리로 교체 가능)"""

    @abstractmethod
    async def recall(self, conversation_id: str, query: str, limit: int = 5) -> list[str]: ...

    @abstractmethod
    async def memorize(self, conversation_id: str, facts: list[str]) -> None: ...


class BaseRetriever(ABC):
    """RAG 검색 확장 슬롯"""

    @abstractmethod
    async def retrieve(self, query: str, top_k: int = 4) -> list[dict[str, Any]]: ...
```

**외부 플러그인 자동 탐색 규약 (`plugin_loader.py`)**:
- `importlib.metadata.entry_points(group="nexus_agent.plugins")`를 스캔하여 서드파티 패키지가 `PluginHook` 또는 커스텀 `BaseLLMProvider`를 코드 수정 없이 등록할 수 있도록 한다.

### 8.3 FastMCP Hub Manager (`src/nexus_agent/mcp_hub/hub_manager.py`)

```python
import time
from typing import Any
from fastmcp import Client
from fastmcp.client.transports import StdioTransport, StreamableHttpTransport, SSETransport
from nexus_agent.domain.schemas import MCPServerConfig, ToolResult, TransportType


class MCPHubManager:
    """다중 FastMCP/MCP 서버 연결 풀 및 네임스페이스 라우터"""

    def __init__(self) -> None:
        self._configs: dict[str, MCPServerConfig] = {}
        self._clients: dict[str, Client] = {}
        self._tool_schemas: dict[str, dict[str, Any]] = {}  # key: "server__tool"

    def _build_transport(self, cfg: MCPServerConfig) -> Any:
        if cfg.transport == TransportType.STDIO:
            return StdioTransport(
                command=cfg.command or "python",
                args=cfg.args,
                env=cfg.env or None,
            )
        if cfg.transport == TransportType.STREAMABLE_HTTP:
            return StreamableHttpTransport(url=cfg.url or "", headers=cfg.headers or None)
        if cfg.transport == TransportType.SSE:
            return SSETransport(url=cfg.url or "", headers=cfg.headers or None)
        raise ValueError(f"Unsupported transport: {cfg.transport}")

    async def connect_server(self, cfg: MCPServerConfig) -> None:
        self._configs[cfg.id] = cfg
        if not cfg.is_enabled:
            await self.disconnect_server(cfg.id)
            return

        client = Client(self._build_transport(cfg))
        await client.__aenter__()
        self._clients[cfg.id] = client

        tools = await client.list_tools()
        # 기존 해당 서버 도구 스키마 제거 후 재등록
        prefix = f"{cfg.id}__"
        self._tool_schemas = {k: v for k, v in self._tool_schemas.items() if not k.startswith(prefix)}
        for t in tools:
            namespaced = f"{cfg.id}__{t.name}"
            self._tool_schemas[namespaced] = {
                "server_id": cfg.id,
                "original_name": t.name,
                "namespaced_name": namespaced,
                "description": f"[{cfg.display_name}] {t.description or ''}",
                "input_schema": t.inputSchema,
            }

    async def disconnect_server(self, server_id: str) -> None:
        client = self._clients.pop(server_id, None)
        if client is not None:
            await client.__aexit__(None, None, None)
        prefix = f"{server_id}__"
        self._tool_schemas = {k: v for k, v in self._tool_schemas.items() if not k.startswith(prefix)}

    def get_llm_tools(self, allowed_servers: list[str] | None = None) -> list[dict[str, Any]]:
        """OpenAI/표준 JSON Function Calling 형식으로 도구 목록 반환"""
        result = []
        for name, meta in self._tool_schemas.items():
            if allowed_servers is not None and meta["server_id"] not in allowed_servers:
                continue
            result.append({
                "type": "function",
                "function": {
                    "name": name,
                    "description": meta["description"],
                    "parameters": meta["input_schema"],
                },
            })
        return result

    async def call_tool(self, tool_call_id: str, namespaced_tool: str, arguments: dict[str, Any]) -> ToolResult:
        meta = self._tool_schemas.get(namespaced_tool)
        if not meta:
            return ToolResult(
                tool_call_id=tool_call_id,
                name=namespaced_tool,
                content=f"Error: Unknown MCP tool '{namespaced_tool}'",
                is_error=True,
            )
        client = self._clients[meta["server_id"]]
        started = time.perf_counter()
        try:
            res = await client.call_tool(meta["original_name"], arguments)
            duration_ms = int((time.perf_counter() - started) * 1000)
            # FastMCP CallToolResult 텍스트 블록 직렬화
            text_parts = [getattr(c, "text", str(c)) for c in (res.content or [])]
            return ToolResult(
                tool_call_id=tool_call_id,
                name=namespaced_tool,
                content="\n".join(text_parts) if text_parts else str(res.data or ""),
                is_error=bool(getattr(res, "isError", False)),
                duration_ms=duration_ms,
                raw_payload=getattr(res, "data", None),
            )
        except Exception as exc:
            duration_ms = int((time.perf_counter() - started) * 1000)
            return ToolResult(
                tool_call_id=tool_call_id,
                name=namespaced_tool,
                content=f"ToolExecutionError: {type(exc).__name__}: {exc}",
                is_error=True,
                duration_ms=duration_ms,
            )
```

### 8.4 Agent Orchestrator 핵심 ReAct + HITL 루프 (`src/nexus_agent/agent/orchestrator.py`)

```python
import asyncio
from collections.abc import AsyncIterator
from nexus_agent.domain.schemas import AgentEvent, ChatMessage, PolicyAction, Role, ToolCall, ToolResult


class AgentOrchestrator:
    def __init__(self, llm_registry, mcp_hub, policy_engine, hitl_manager, context_manager, hooks, max_iterations: int = 12):
        self.llm_registry = llm_registry
        self.mcp_hub = mcp_hub
        self.policy_engine = policy_engine
        self.hitl_manager = hitl_manager
        self.context_manager = context_manager
        self.hooks = hooks
        self.max_iterations = max_iterations

    async def run_turn(
        self,
        conversation_id: str,
        history: list[ChatMessage],
        provider_id: str,
        model: str,
        params,
        allowed_servers: list[str] | None = None,
    ) -> AsyncIterator[AgentEvent]:
        provider = self.llm_registry.get(provider_id)
        tools = self.mcp_hub.get_llm_tools(allowed_servers)
        messages = list(history)

        for iteration in range(1, self.max_iterations + 1):
            # 1. 컨텍스트 윈도우 압축 및 Hook 실행
            messages = await self.context_manager.fit_window(messages, model)
            for hook in self.hooks:
                messages = await hook.before_llm_call({"conversation_id": conversation_id}, messages)

            text_buf, thinking_buf = [], []
            tool_calls: list[ToolCall] = []

            # 2. LLM 스트리밍 호출
            async for chunk in provider.stream_chat(messages, model=model, params=params, tools=tools or None):
                if chunk.type == "thinking_delta":
                    thinking_buf.append(chunk.delta)
                    yield AgentEvent(event="thinking_delta", data={"delta": chunk.delta})
                elif chunk.type == "text_delta":
                    text_buf.append(chunk.delta)
                    yield AgentEvent(event="text_delta", data={"delta": chunk.delta})
                elif chunk.type == "tool_call" and chunk.tool_call:
                    tool_calls.append(chunk.tool_call)
                elif chunk.type == "usage":
                    yield AgentEvent(event="usage", data={
                        "prompt_tokens": chunk.prompt_tokens,
                        "completion_tokens": chunk.completion_tokens,
                    })

            assistant_msg = ChatMessage(
                role=Role.ASSISTANT,
                content="".join(text_buf),
                thinking_content="".join(thinking_buf) or None,
                tool_calls=tool_calls,
            )
            messages.append(assistant_msg)

            # 3. 도구 호출이 없으면 최종 응답 완료
            if not tool_calls:
                yield AgentEvent(event="done", data={"finish_reason": "stop", "iterations": iteration})
                return

            # 4. 정책 검사 & HITL 승인 & MCP 도구 실행
            async def _execute_single(tc: ToolCall) -> tuple[ToolCall, ToolResult]:
                policy = self.policy_engine.evaluate(conversation_id, tc.name, tc.arguments)
                if policy == PolicyAction.DENY:
                    return tc, ToolResult(
                        tool_call_id=tc.id, name=tc.name, is_error=True,
                        content="PolicyDeniedError: Security policy prohibits this tool call.",
                    )

                final_args = tc.arguments
                if policy == PolicyAction.REQUIRE_APPROVAL:
                    approval = await self.hitl_manager.create_request(conversation_id, tc)
                    # 호출부에서 approval_required 이벤트를 SSE로 즉시 내보낼 수 있도록 큐/콜백 연계
                    decision = await self.hitl_manager.wait_for_decision(approval.id)
                    if decision.status in ("rejected", "expired"):
                        return tc, ToolResult(
                            tool_call_id=tc.id, name=tc.name, is_error=True,
                            content=f"UserRejectedToolCall: {decision.reason or decision.status}",
                        )
                    final_args = decision.resolved_args or tc.arguments

                res = await self.mcp_hub.call_tool(tc.id, tc.name, final_args)
                return tc, res

            for tc in tool_calls:
                yield AgentEvent(event="tool_call_start", data=tc.model_dump())

            results = await asyncio.gather(*(_execute_single(tc) for tc in tool_calls))
            for tc, res in results:
                yield AgentEvent(event="tool_call_result", data=res.model_dump())
                messages.append(ChatMessage(role=Role.TOOL, tool_call_id=tc.id, content=res.content))

        yield AgentEvent(event="done", data={"finish_reason": "max_iterations", "iterations": self.max_iterations})
```
*(구현 시 참고: `approval_required` 이벤트를 `wait_for_decision` 대기 직전에 SSE 스트림으로 즉시 방출하려면 `hitl_manager`가 `asyncio.Queue` 이벤트 버스를 오케스트레이터와 공유하도록 연결한다.)*

### 8.5 내장 FastMCP 서버 작성 템플릿 (`mcp_servers/workspace_fs.py`)

```python
from pathlib import Path
import os
from fastmcp import FastMCP

mcp = FastMCP(
    name="workspace_fs",
    instructions="지정된 WORKSPACE_ROOT 내 파일을 안전하게 조회·검색·작성하는 도구 모음",
)

ROOT_DIR = Path(os.environ.get("WORKSPACE_ROOT", "./workspace")).resolve()


def _safe_resolve(rel_path: str) -> Path:
    target = (ROOT_DIR / rel_path).resolve()
    if not target.is_relative_to(ROOT_DIR):
        raise ValueError(f"Access denied: '{rel_path}' escapes WORKSPACE_ROOT.")
    return target


@mcp.tool()
def list_dir(rel_path: str = ".") -> list[dict]:
    """워크스페이스 내 디렉토리 항목을 조회한다."""
    target = _safe_resolve(rel_path)
    if not target.is_dir():
        raise ValueError(f"Not a directory: {rel_path}")
    return [
        {"name": p.name, "is_dir": p.is_dir(), "size": p.stat().st_size if p.is_file() else 0}
        for p in sorted(target.iterdir())
    ]


@mcp.tool()
def read_file(rel_path: str, max_chars: int = 12000) -> str:
    """텍스트 파일 내용을 읽는다."""
    target = _safe_resolve(rel_path)
    content = target.read_text(encoding="utf-8", errors="replace")
    if len(content) > max_chars:
        return content[:max_chars] + f"\n\n... [truncated: total {len(content)} chars]"
    return content


@mcp.tool()
def write_file(rel_path: str, content: str) -> str:
    """워크스페이스 내 파일을 생성하거나 덮어쓴다."""
    target = _safe_resolve(rel_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"Successfully wrote {len(content.encode('utf-8'))} bytes to {rel_path}"


if __name__ == "__main__":
    mcp.run()  # 기본 stdio 실행
```

### 8.6 Agent-as-MCP-Server 모드 (`src/nexus_agent/mcp_hub/agent_mcp_server.py`)

```python
from fastmcp import FastMCP

agent_mcp = FastMCP("NexusAgentServer")


@agent_mcp.tool()
async def ask_agent(prompt: str, preset_id: str = "general_assistant", conversation_id: str | None = None) -> dict:
    """NexusAgent의 LLM과 연결된 하위 MCP 도구들을 활용해 복합 작업을 수행한다."""
    # 내부 부트스트랩된 AgentOrchestrator.run_turn() 호출 후 최종 텍스트 및 tool_calls 요약 반환
    ...
    return {"conversation_id": conversation_id or "new", "answer": "...", "tools_used": []}


@agent_mcp.tool()
async def list_presets() -> list[dict]:
    """등록된 NexusAgent 페르소나 프리셋 목록을 반환한다."""
    ...


@agent_mcp.tool()
async def get_conversation_summary(conversation_id: str) -> dict:
    """특정 대화 ID의 메시지 수 및 최근 요약을 반환한다."""
    ...
```

### 8.7 MCP 서버 선언 파일 예시 (`configs/mcp_servers.json`)

```json
{
  "servers": [
    {
      "id": "workspace_fs",
      "display_name": "Workspace FileSystem",
      "transport": "stdio",
      "command": "python",
      "args": ["mcp_servers/workspace_fs.py"],
      "env": { "WORKSPACE_ROOT": "./workspace" },
      "is_enabled": true,
      "default_policy": "AUTO_ALLOW",
      "tool_policies": {
        "write_file": "REQUIRE_APPROVAL"
      }
    },
    {
      "id": "web_tools",
      "display_name": "Web Fetch Tools",
      "transport": "stdio",
      "command": "python",
      "args": ["mcp_servers/web_tools.py"],
      "is_enabled": true,
      "default_policy": "AUTO_ALLOW"
    },
    {
      "id": "external_analytics",
      "display_name": "Remote Analytics MCP",
      "transport": "streamable_http",
      "url": "http://localhost:9100/mcp",
      "headers": { "Authorization": "Bearer ${ANALYTICS_MCP_TOKEN}" },
      "is_enabled": false,
      "default_policy": "REQUIRE_APPROVAL"
    }
  ]
}
```

---

## 9. UI/UX 화면 설계 및 인터랙션 명세

### 9.1 3-패널 상용 채팅 화면 와이어프레임 (Desktop ≥ 1280px)

```text
+---------------------------------------------------------------------------------------------------+
| [N] NexusAgent   Preset: [Code MCP Engineer v]   Model: [OpenAI / gpt-4.1 v]   [$0.14 | ☀/🌙 | ⚙] |
+--------------------+-----------------------------------------------------+------------------------+
| + New Chat (Cmd+K) |  Session: logs/app.log 에러 분석           [Export] |  Inspector / MCP Hub   |
| [🔍 Search...]     |-----------------------------------------------------|------------------------|
|                    |  [User]                                             |  [Model Params]        |
| 📌 PINNED          |  logs/app.log에서 ERROR 라인을 요약하고 저장해줘.   |  Temp: [0.3] ───●────  |
|  • FastMCP 설계    |                                                     |  MaxTokens: [4096]     |
|                    |  [Assistant]                                        |  MCP Mode: [Auto v]    |
| TODAY              |  > 💭 Thought for 1.8s (펼치기/접기)                |                        |
| > logs/app.log...  |  ┌─ 🔧 workspace_fs__read_file [Success · 18ms] ──┐ |  [Active MCP Servers]  |
|   API 리팩토링     |  │ args: {"path": "logs/app.log"}                 │ |  ● workspace_fs (3)    |
|                    |  │ result: "2026-12-08 ERROR DB timeout..." (보기)│ |    [Toggle] [Logs]   |
| YESTERDAY          |  └────────────────────────────────────────────────┘ |  ● web_tools (2)       |
|   SQLite 쿼리      |                                                     |    [Toggle] [Logs]   |
|                    |  ┌─ ⚠ APPROVAL REQUIRED: workspace_fs__write_file ─┐ |  ○ external_db (off)   |
|                    |  │ args: {"path": "summary.md", "content": "..."} │ |                        |
|                    |  │ [1회 승인] [세션 허용] [인자 수정] [거부]       │ |  [Tool Playground]     |
|                    |  └────────────────────────────────────────────────┘ |  > read_file 실행...   |
|                    |                                                     |                        |
|                    |  `logs/app.log` 분석을 완료하여 저장했습니다...     |  [+ Add MCP Server]    |
|--------------------|-----------------------------------------------------|------------------------|
| Usage: 14.2k tok   |  [@ Resource] [/ Prompt] [📎 Attach]               |                        |
| DB: SQLite OK      |  메시지를 입력하세요... (Shift+Enter 줄바꿈)  [Send/■]|                        |
+--------------------+-----------------------------------------------------+------------------------+
```
*(반응형 규칙: 태블릿 `< 1280px`에서는 우측 인스펙터를 슬라이드오버 드로어로 전환하고, 모바일 `< 768px`에서는 좌측 사이드바와 우측 인스펙터를 모두 상단 햄버거/툴바 버튼 드로어로 접는다.)*

### 9.2 UI 상태별 동작 규칙
| 상태 | 화면 표시 및 인터랙션 규칙 |
|---|---|
| **Empty (초기 화면)** | 중앙에 Preset 카드 3~4개 + 추천 프롬프트 칩(예: `"워크스페이스 구조 분석"`, `"FastMCP 연결 상태 진단"`) 노출 |
| **Streaming** | 전송 버튼이 **Stop(■)** 버튼으로 전환, 마지막 메시지 하단에 커서 펄스 애니메이션, 토큰/비용 실시간 카운트 |
| **Tool Executing** | Tool 카드 테두리 활성 강조 + 스피너 + 경과 시간 타이머(`0.4s...`) |
| **Waiting Approval** | 경고 색상(`--accent-amber`) 승인 배너 고정 표시, 입력창은 비활성화하지 않되 승인 완료 시까지 해당 턴은 일시 대기 |
| **Error** | 복구 가능한 오류(네트워크/429)는 `[재시도]` 버튼 제공, 치명적 오류는 에러 코드 및 trace_id 복사 버튼 표시 |
| **Offline / Reconnecting** | 상단 배너에 `백엔드 연결 끊김 — 재연결 시도 중` 표시 |

### 9.3 디자인 토큰 가이드 (`static/css/tokens.css`)
- **다크 모드 기본 팔레트**: 배경 `#0B0F17`, 패널 `#111827`, 카드 `#1E293B`, 보더 `#293548`, 주 텍스트 `#F1F5F9`, 보조 텍스트 `#94A3B8`, Primary `#3B82F6`, Success `#10B981`, Warning `#F59E0B`, Danger `#EF4444`.
- **타이포그래피**: 본문 `Inter` / `Pretendard` (시스템 산세리프 폴백), 코드 블록 `JetBrains Mono` / `Consolas`.

---

## 10. 비기능 요구사항 (NFR) 및 보안 설계

### 10.1 성능 및 신뢰성 목표 (SLO)
| 항목 | 목표 수치 | 측정 조건 |
|---|---|---|
| 첫 토큰 전송 지연 (TTFT 오버헤드) | `≤ 80 ms` | FastAPI + Orchestrator 내부 오버헤드 (LLM API 자체 응답시간 제외) |
| 로컬 MCP (`stdio`) 도구 왕복 지연 | `≤ 50 ms` | 상주 연결 풀(`MCPHubManager`) 사용 시 단순 조회 기준 |
| 동시 스트리밍 세션 수 | `≥ 50` 동시 연결 | 단일 Uvicorn 워커 비동기 이벤트 루프 기준 |
| SQLite 대화 목록 조회 | `≤ 30 ms` | 메시지 10,000건, 대화 500건 기준 인덱스 적용 시 |
| Graceful Shutdown | `≤ 5 sec` | `SIGTERM` 수신 시 진행 중 SSE 종료 및 모든 `stdio` MCP 자식 프로세스 정상 정리 |

### 10.2 보안 설계 체크리스트 (필수 구현 사항)
1. **비밀키 암호화 저장**: `APP_SECRET_KEY` 기반 `Fernet`으로 DB에 저장되는 모든 LLM API 키와 원격 MCP 인증 헤더를 암호화한다. API 응답 및 로그에는 절대 평문 시크릿을 출력하지 않는다(structlog 레드액션 프로세서 적용).
2. **Path Traversal 차단 (`workspace_fs`)**: 모든 파일 경로는 `Path.resolve()` 후 `is_relative_to(WORKSPACE_ROOT)` 검증을 통과해야 하며, 심볼릭 링크 탈출 및 `.env` / `.git` 접근 차단 필터를 기본 내장한다.
3. **SSRF 방어 (`web_tools`)**: URL 페치 전 DNS를 해석해 루프백(`127.0.0.0/8`, `::1`), 사설망(`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`), 링크로컬/클라우드 메타데이터(`169.254.169.254`) 대역 IP 접속을 차단한다.
4. **Subprocess 환경변수 격리**: `stdio` MCP 서버 프로세스 실행 시 부모 프로세스의 `os.environ` 전체를 상속하지 않고, `PATH` + 명시적으로 설정된 `cfg.env` 화이트리스트만 전달한다(LLM API 키 유출 방지).
5. **프론트엔드 XSS 방어**: 마크다운 렌더링 결과 HTML은 DOM 삽입 전 반드시 `DOMPurify.sanitize()`(또는 화이트리스트 기반 sanitizer)를 통과시킨다.
6. **선택적 접근 제어**: 로컬 단일 사용자 모드에서는 인증 없이 바인딩(`127.0.0.1`)을 기본으로 하되, 외부 네트워크 바인딩(`0.0.0.0`) 시 `AUTH_ENABLED=true`와 Bearer/JWT 인증 미들웨어를 활성화할 수 있다.

---

## 11. 테스트 전략, 인수 조건(AC) 및 개발 실행 가이드

### 11.1 테스트 피라미드 및 검증 전략

| 레벨 | 대상 | 전략 및 도구 |
|---|---|---|
| **Unit Tests** | `AgentOrchestrator`, `PolicyEngine`, `HITLManager`, `ContextManager`, `MCPConverter` | `MockLLMProvider`(고정 청크/ToolCall 시퀀스 방출) + `fastmcp.Client(mcp_instance)` 인메모리 연결로 네트워크 없이 100ms 내 결정론적 검증 |
| **Integration Tests** | FastAPI REST + SSE 스트림 + SQLite DB + 실제 `workspace_fs.py` 서브프로세스 | `httpx.AsyncClient(app=app)`로 대화 생성 → SSE 스트림 수신 → HITL `approval_required` 수신 → `/decision` POST → 최종 `done` 수신까지 End-to-End 비동기 검증 |
| **Contract & Lint** | 코드 품질, 타입 정합성 | `ruff check .`, `mypy src/nexus_agent` 통과 |

### 11.2 인수 조건 (Acceptance Criteria)

| ID | 검증 시나리오 및 합격 기준 |
|---|---|
| **AC-01** | **스트리밍 채팅**: Web UI에서 메시지 전송 시 100ms 이내 SSE 스트림이 시작되고, 마크다운/코드블록/복사 버튼이 정상 렌더링된다. |
| **AC-02** | **생성 중단**: 스트리밍 도중 `Stop` 버튼 클릭 시 1초 이내에 스트림이 중단되고, 중단 시점까지 생성된 부분 텍스트가 DB에 `status='stopped'`로 저장된다. |
| **AC-03** | **멀티 LLM 전환**: OpenAI 호환 엔드포인트(예: Ollama)와 클라우드 LLM 프로바이더를 UI에서 추가·테스트하고 대화 중 모델을 전환해 응답을 받을 수 있다. |
| **AC-04** | **다중 턴 FastMCP 호출**: `"workspace 안의 파일 목록을 보고 README.md를 읽어 요약해줘"` 요청 시 에이전트가 `workspace_fs__list_dir` → `workspace_fs__read_file`을 자율 호출하고 결과를 반영해 답변한다. |
| **AC-05** | **HITL 승인 및 인자 수정**: `write_file` 등 `REQUIRE_APPROVAL` 도구 호출 시 실행이 정지되고 승인 카드가 뜬다. 사용자가 경로를 수정해 승인하면 수정된 경로로 실제 파일이 생성된다. |
| **AC-06** | **HITL 거부 피드백**: 사용자가 도구 실행을 거부하며 사유를 입력하면 에이전트가 종료되지 않고 거부 사유를 반영해 대안 답변을 생성한다. |
| **AC-07** | **MCP 서버 동적 토글/재연결**: UI에서 특정 MCP 서버를 끄면(Disable) 다음 턴의 LLM 도구 목록에서 즉시 제외되며, 다시 켜면 재연결된다. |
| **AC-08** | **드롭인 커스텀 FastMCP**: `mcp_servers/custom_demo.py`를 추가하고 설정에 등록하면 서버 목록에 나타나고 Tool Playground에서 직접 실행 가능하다. |
| **AC-09** | **Agent-as-MCP-Server**: `nexus-agent mcp-serve` 실행 후 `fastmcp.Client`로 접속해 `list_presets` 및 `ask_agent` 도구 호출이 성공한다. |
| **AC-10** | **영속성 및 비용 집계**: 서버 재기동 후 이전 대화와 Tool 실행 카드가 복원되며, `GET /api/v1/metrics`에서 토큰 및 예상 비용이 조회된다. |
| **AC-11** | **완전 오프라인 로컬 LLM + FastMCP 연동**: `OFFLINE_MODE=true` 및 외부 인터넷 차단 상태에서 `GET /api/v1/providers/local/discover`로 로컬 Ollama/LM Studio 모델을 탐지·연결하고, `<think>` 추론 접기 카드와 FastMCP 도구 호출(HITL 승인 포함)을 수행하며 `usage_logs` 비용이 `$0.00`으로 기록된다. |

### 11.3 로컬 개발 및 실행 가이드

#### 1) 환경변수 템플릿 (`.env.example`)
```dotenv
# 앱 서버
APP_HOST=127.0.0.1
APP_PORT=8000
LOG_LEVEL=INFO
OFFLINE_MODE=false

# 보안 (운영 시 반드시 python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())" 로 생성)
APP_SECRET_KEY=CHANGE_ME_GENERATE_32_BYTE_FERNET_KEY
WORKSPACE_ROOT=./workspace
AUTH_ENABLED=false

# 데이터베이스 (기본 SQLite, PostgreSQL 전환 시 postgresql+asyncpg://user:pass@host:5432/nexus)
DATABASE_URL=sqlite+aiosqlite:///./data/nexus_agent.db

# 클라우드 & 로컬 LLM 설정 (UI에서도 동적 추가/탐지 가능)
OPENAI_API_KEY=
OPENAI_BASE_URL=https://api.openai.com/v1
ANTHROPIC_API_KEY=
GEMINI_API_KEY=
OLLAMA_BASE_URL=http://localhost:11434/v1
LMSTUDIO_BASE_URL=http://localhost:1234/v1
VLLM_BASE_URL=http://localhost:8000/v1
LLAMACPP_BASE_URL=http://localhost:8080/v1
LOCAL_LLM_READ_TIMEOUT=240
```

#### 2) 설치 및 실행 명령어
```bash
# 1. 의존성 설치 (uv 권장)
uv sync --extra dev

# 2. 환경변수 및 작업 폴더 준비
cp .env.example .env
mkdir -p data workspace

# 3. DB 마이그레이션 적용
uv run nexus-agent db-migrate

# 4. 웹 채팅 + MCP 에이전트 서버 실행
uv run nexus-agent serve --host 127.0.0.1 --port 8000 --reload
# 브라우저에서 http://127.0.0.1:8000 접속

# 5. (선택) Agent-as-MCP-Server 모드로 실행
uv run nexus-agent mcp-serve --transport streamable-http --port 8090

# 6. 테스트 실행
uv run pytest -v
```

#### 3) 컨테이너 배포 (`Dockerfile` & `docker-compose.yml` 가이드)
- **Dockerfile**: `python:3.12-slim` 베이스 + `uv` 바이너리 복사 → `uv sync --frozen --no-dev` → non-root 유저(`nexus`)로 실행 → `EXPOSE 8000` → `CMD ["uv", "run", "nexus-agent", "serve", "--host", "0.0.0.0", "--port", "8000"]`.
- **docker-compose.yml**:
  - `nexus-agent` 서비스: 볼륨 마운트(`./data:/app/data`, `./workspace:/app/workspace`, `./configs:/app/configs`, `./mcp_servers:/app/mcp_servers`).
  - `postgres` 서비스 (선택 profile `postgres`): `pgvector/pgvector:pg16` 이미지로 Phase 3 RAG 확장까지 즉시 대응.
  - `ollama` 서비스 (선택 profile `local-llm`): 로컬 GPU/CPU LLM 연동.
