# NexusAgent v2.0 — 상용 Codex급 자율 코딩 AI Agent 고도화 PRD

> **문서 버전**: `v2.0.0`  
> **작성일**: `2026-12-24`  
> **제품명**: **NexusAgent v2.0 (Codex-Grade Autonomous Coding Agent Platform)**  
> **기반 문서**: [Agent기능PRD.md](file:///D:/python_dev/Agent_test/Agent기능PRD.md) (`v1.0.0`)  
> **대상 독자**: 백엔드/프론트엔드 엔지니어, AI/FastMCP 시스템 개발자, 자동화 코딩 에이전트  
> **문서 목적**: 기존 NexusAgent v1.0(LLM 채팅 + FastMCP 호스트/서버 플랫폼)을 **OpenAI Codex CLI / Claude Code 수준의 자율 소프트웨어 엔지니어링 에이전트**로 고도화하기 위한 갭 분석, 아키텍처, 기능 요구사항(`FR-101`~`FR-110`), DB/API/SSE v2 계약, 보안/샌드박스 정책, 모듈별 청사진 및 인수 기준(`AC-101`~`AC-110`)을 정의한다.

---

## 목차

1. [문서 개요 및 상용 Codex 대비 갭 분석](#1-문서-개요-및-상용-codex-대비-갭-분석)
2. [고도화 범위 및 단계별 로드맵 (MoSCoW)](#2-고도화-범위-및-단계별-로드맵-moscow)
3. [고도화 시스템 아키텍처](#3-고도화-시스템-아키텍처)
4. [상세 기능 요구사항 (FR-101 ~ FR-110)](#4-상세-기능-요구사항-fr-101--fr-110)
5. [데이터 모델 및 DB 스키마 확장](#5-데이터-모델-및-db-스키마-확장)
6. [REST API 및 SSE v2 프로토콜 명세](#6-rest-api-및-sse-v2-프로토콜-명세)
7. [보안·샌드박스 설계 및 자율성 권한 매트릭스](#7-보안샌드박스-설계-및-자율성-권한-매트릭스)
8. [모듈별 구현 청사진](#8-모듈별-구현-청사진)
9. [테스트 전략 및 인수 조건 (AC-101 ~ AC-110)](#9-테스트-전략-및-인수-조건-ac-101--ac-110)

---

## 1. 문서 개요 및 상용 Codex 대비 갭 분석

### 1.1 배경 및 목표
NexusAgent `v1.0.0`은 멀티 LLM 추상화(`OpenAI`, `Anthropic`, `Gemini`, `Ollama`/로컬), FastMCP 양방향 통합(`MCPHubManager`, `Agent-as-MCP-Server`), HITL 승인 큐, SSE 스트리밍 웹 UI라는 탄탄한 기반을 이미 갖추고 있다.  
그러나 **상용 코딩 에이전트(OpenAI Codex, Claude Code, Cursor Agent 등)** 와 비교하면 실제 코드베이스를 탐색 → 계획 → 정밀 수정 → 테스트/린트 실행 → 자가 수정 → Diff 검토/롤백 → Git 커밋까지 자율적으로 수행하는 핵심 루프가 비어 있다.

본 PRD는 기존 v1.0 아키텍처와 하위 호환성을 100% 유지하면서(`approval_mode="suggest"` 기본값 유지), NexusAgent를 **상용 Codex급 자율 코딩 에이전트**로 격상시키는 상세 설계와 구현 기준을 제시한다.

### 1.2 v1.0 대비 상용 Codex 8대 역량 갭 분석

| # | 핵심 역량 | NexusAgent v1.0 현황 | 상용 Codex / Claude Code 수준 | v2.0 고도화 방향 |
|---|---|---|---|---|
| 1 | **정밀 코드 패치 & 탐색** | `write_file`(전체 덮어쓰기)과 단순 문자열 `search_text`만 존재 | 줄 범위 읽기, 정확한 부분 치환(`edit_file`), Unified Diff 패치(`apply_patch`), Glob/Regex Grep, AST Repo Map | `mcp_servers/workspace_fs.py`에 `read_file_range`, `edit_file`, `apply_patch`, `delete_file`, `move_file`, `glob_files`, `grep_code`, `repo_map` 추가 |
| 2 | **샌드박스 커맨드 실행 & 자율 검증** | 터미널 명령 실행 도구 없음. 코드 수정 후 테스트/린트 검증 불가 | 격리된 작업 디렉토리 내 셸 실행, 타임아웃, `pytest`/`unittest`/`npm test`/`ruff` 자동 실행 및 오류 기반 자가 수정 | 신규 `mcp_servers/code_exec.py` (`run_command`, `run_tests`, `run_linter`) + 위험 명령 차단 및 Head+Tail 출력 절삭 |
| 3 | **Git 인식 개발 워크플로우** | Git 연동 도구 없음 | 상태/Diff/로그 조회, 브랜치 생성, 안전한 스테이징/커밋(`.env`·키 파일 자동 차단) | 신규 `mcp_servers/git_tools.py` (`git_status`, `git_diff`, `git_log`, `git_branch_list`, `git_create_branch`, `git_stage_and_commit`) |
| 4 | **3단계 자율성 모드** | 정적 `AUTO_ALLOW` / `REQUIRE_APPROVAL` / `DENY`만 지원 | `suggest`(매번 승인) / `auto_edit`(파일 자동 수정 + 안전 명령 자동 실행) / `full_auto`(완전 자율) 실시간 전환 | `ApprovalMode` Enum + `PolicyEngine` 모드별 평가 엔진 + 대화/턴 단위 즉시 오버라이드 |
| 5 | **태스크 플랜 추적** | 텍스트 응답으로만 계획 언급, 구조화된 상태 없음 | `update_plan` 도구로 단계별 상태(`pending` / `in_progress` / `completed` / `failed` / `skipped`) 실시간 UI 표시 | 가상 내장 도구 `agent__update_plan` + `task_plans` DB 테이블 + `plan_update` SSE + Live Plan 패널 |
| 6 | **파일 스냅샷 & 1-Click 롤백** | 파일 쓰기 전 백업/Diff 기록 없음 | 모든 파일 변경 전후 스냅샷, Unified Diff(`+N / -M`), 원클릭 되돌리기 | `SnapshotManager` + `file_snapshots` DB 테이블 + `file_diff` SSE + 승인 카드 Diff 미리보기 + 롤백 API/UI |
| 7 | **서브에이전트 위임 & 루프 가드** | 단일 루프(기본 12회), 장문 출력 단순 앞부분 절삭 | 읽기 전용 탐색 서브에이전트 위임, 반복 실패 루프 감지 및 자가 수정 유도, 코드/에러 보존 컨텍스트 압축 | `agent__delegate_subtask` + `LoopGuard`(연속 3회 동일 실패 지침 주입) + Head/Tail & `pinned_summary` 압축 |
| 8 | **프로젝트 컨텍스트 & Codex CLI** | 프리셋 프롬프트 고정, 웹 UI 전용 | `AGENTS.md`/`NEXUS.md` 자동 로드, Repo Map/Git 요약 주입, `nexus-agent exec` 헤드리스 및 `chat` REPL | `WorkspaceContextBuilder` + `codex_engineer` 프리셋 + `GET /api/v1/workspace/context` + CLI `exec`/`chat` |

---

## 2. 고도화 범위 및 단계별 로드맵 (MoSCoW)

| Phase | 목표 | 포함 요구사항 (MoSCoW) | 완료 기준 |
|---|---|---|---|
| **Phase 2.1 (Core Codex Engine)** | 정밀 패치, 샌드박스 실행, Git, 3단계 자율성, 스냅샷/롤백 | - **[Must]** `FR-101` 정밀 코드 탐색 및 서지컬 패치<br>- **[Must]** `FR-102` 샌드박스 터미널 & 자율 테스트/린트<br>- **[Must]** `FR-103` Git 워크플로우 도구<br>- **[Must]** `FR-104` 3단계 자율성 모드(`suggest`/`auto_edit`/`full_auto`)<br>- **[Must]** `FR-105` 스냅샷, Unified Diff & 1-Click Rollback | 파일 수정 → 테스트 실행 → 실패 시 자가 수정 → Diff 확인 → 롤백이 단위/E2E 테스트로 검증됨 |
| **Phase 2.2 (Planning, Context & IDE UX)** | 구조화 계획, 프로젝트 컨텍스트, 서브에이전트, 웹 IDE UI | - **[Must]** `FR-106` `agent__update_plan` & Live Plan 패널<br>- **[Must]** `FR-107` `AGENTS.md`/Repo Map/Git 요약 자동 주입<br>- **[Should]** `FR-108` `agent__delegate_subtask`, 코드 인식 압축, LoopGuard<br>- **[Must]** `FR-109` Web UI 고도화 (모드 선택, Plan, Diff Viewer, Workspace 모달) | `codex_engineer` 프리셋에서 SSE `plan_update`, `file_diff`, `subagent_*`가 실시간 렌더링됨 |
| **Phase 2.3 (Codex CLI & CI 연동)** | 터미널 및 헤드리스 자동화 워크플로우 | - **[Should]** `FR-110` `nexus-agent exec` / `nexus-agent chat` REPL<br>- **[Could]** 향후 확장: 컨테이너/Docker 샌드박스 실행 백엔드, LSP 심볼 네비게이션, PR 자동 생성 워크플로우 | `nexus-agent exec` 헤드리스 실행이 JSON/텍스트 스트림과 exit code 0/1로 동작함 |

### 2.1 비범위 (Out of Scope for v2.0)
- OS 커널 수준(Docker/Firecracker/seccomp) 완전 격리 런타임 기본 내장 (v2.0은 작업 디렉토리 경계 + 명령어 허용/차단 정책 기반 로컬 샌드박스 제공, 컨테이너 실행기는 확장 슬롯으로 유지).
- 원격 GitHub PR 생성/리뷰 봇 OAuth 자동화.
- 멀티 유저 동시 파일 잠금(CRDT/OT).

---

## 3. 고도화 시스템 아키텍처

### 3.1 전체 계층 다이어그램

```mermaid
flowchart TB
    subgraph Clients["Clients (Web IDE / Codex CLI / MCP)"]
        WebUI["Web Chat & Codex IDE UI<br/>(ApprovalMode / Live Plan / Diff & Rollback)"]
        CLI["Codex CLI<br/>(nexus-agent exec | chat)"]
        ExtMCP["External MCP Clients<br/>(Agent-as-MCP-Server)"]
    end

    subgraph API["FastAPI REST & SSE v2 Gateway"]
        ChatAPI["POST /conversations/{id}/messages<br/>(approval_mode override + context injection)"]
        CodexAPI["Codex API (/plan, /changes,<br/>/changes/{id}/rollback, /workspace/context)"]
        ConvAPI["Conversations / Approvals / MCP / Providers"]
    end

    subgraph AgentCore["Codex Agent Core (src/nexus_agent/agent/)"]
        Orch["AgentOrchestrator<br/>(Explore→Plan→Patch→Verify + LoopGuard)"]
        Policy["PolicyEngine v2<br/>(suggest / auto_edit / full_auto + safe cmds)"]
        Snap["SnapshotManager<br/>(Diff Preview / Before-After / Rollback)"]
        Ctx["WorkspaceContextBuilder<br/>(AGENTS.md + Repo Tree + Git Summary)"]
        Comp["ContextManager v2<br/>(Head+Tail Truncation + Pinned Plan)"]
        HITL["HITLManager (Async Future Queue)"]
    end

    subgraph Tools["FastMCP Tool Ecosystem (mcp_servers/)"]
        FS["workspace_fs<br/>(read_range, edit_file, apply_patch, glob, grep, repo_map)"]
        EXEC["code_exec<br/>(run_command, run_tests, run_linter)"]
        GIT["git_tools<br/>(status, diff, log, branch, stage_and_commit)"]
        Other["web_tools / local_sqlite_utils / playwright / custom"]
    end

    subgraph Storage["Persistence (SQLAlchemy Async + SQLite/PG)"]
        DB[("conversations (+approval_mode, +workspace_path)<br/>task_plans · file_snapshots<br/>messages · tool_executions · approval_requests")]
    end

    WebUI -->|REST + SSE v2| ChatAPI
    WebUI -->|REST| CodexAPI
    CLI -->|in-process / orchestrator| Orch
    ExtMCP -->|FastMCP| Orch

    ChatAPI --> Ctx
    ChatAPI --> Orch
    CodexAPI --> Snap
    CodexAPI --> DB

    Orch --> Comp
    Orch --> Policy
    Orch --> HITL
    Orch --> Snap
    Orch -->|FastMCP Hub| FS
    Orch -->|FastMCP Hub| EXEC
    Orch -->|FastMCP Hub| GIT
    Orch -->|FastMCP Hub| Other
    Orch -->|callbacks| DB
```

### 3.2 Codex 자율 개발 시퀀스 (`Explore → Plan → Patch → Verify → Rollback`)

```mermaid
sequenceDiagram
    actor User
    participant UI as Web UI / CLI
    participant API as chat.py
    participant Ctx as WorkspaceContextBuilder
    participant Orch as AgentOrchestrator
    participant Snap as SnapshotManager
    participant Pol as PolicyEngine v2
    participant MCP as FastMCP (fs/exec/git)
    participant DB as SQLite/PG

    User->>UI: "버그 수정하고 테스트 통과시켜줘" (mode: auto_edit)
    UI->>API: POST /conversations/{id}/messages
    API->>Ctx: build_context(workspace_root)
    Ctx-->>API: AGENTS.md + Tree + Git Status 블록
    API->>Orch: run_turn(history, approval_mode="auto_edit")

    Orch->>MCP: workspace_fs__repo_map / grep_code / read_file_range
    MCP-->>Orch: 코드 구조 및 대상 라인 반환

    Orch->>Orch: agent__update_plan(steps=[Explore✓, Patch…, Verify])
    Orch->>DB: upsert task_plans
    Orch-->>UI: SSE event: plan_update

    Orch->>Pol: evaluate("workspace_fs__edit_file", mode="auto_edit")
    Pol-->>Orch: AUTO_ALLOW (suggest 모드면 REQUIRE_APPROVAL + diff_preview)
    Orch->>Snap: capture_before(rel_path)
    Orch->>MCP: workspace_fs__edit_file(target, replacement)
    MCP-->>Orch: patch result
    Orch->>Snap: build_snapshot_record(...)
    Orch->>DB: insert file_snapshots
    Orch-->>UI: SSE event: file_diff (+N / -M, unified_diff)

    Orch->>Pol: evaluate("code_exec__run_tests", mode="auto_edit")
    Pol-->>Orch: AUTO_ALLOW
    Orch->>MCP: code_exec__run_tests(runner="auto")
    MCP-->>Orch: exit_code=0, passed

    Orch-->>UI: SSE event: text_delta / usage / done
    opt 사용자가 롤백 요청
        User->>UI: Rollback 버튼 클릭
        UI->>API: POST /conversations/{id}/changes/{snapshot_id}/rollback
        API->>Snap: restore_snapshot(...)
        API->>DB: is_rolled_back = true
    end
```

---

## 4. 상세 기능 요구사항 (FR-101 ~ FR-110)

### FR-101: 정밀 코드 탐색 및 서지컬 패치 (`workspace_fs` 고도화)
기존 `get_workspace_info`, `list_dir`, `read_file`, `write_file`, `search_text`의 시그니처와 동작을 **100% 하위 호환** 유지하면서, Codex급 파일 조작 도구를 추가한다.
- **`read_file_range(rel_path, start_line=1, end_line=200)`**: 1-based 줄 번호(`"{i:4d} | {line}"`) 포맷, `total_lines`, `truncated` 메타데이터 반환.
- **`edit_file(rel_path, target, replacement, replace_all=False)`**: 정확한 문자열 치환 패치. `target` 미발견 또는 `count > 1 and not replace_all` 시 명확한 `ValueError`를 발생시켜 에이전트의 오작동 방지. 반환값에 `replacements`, `additions`, `deletions`, `unified_diff` 포함.
- **`apply_patch(rel_path, unified_diff)`**: Unified Diff hunk(`@@ -a,b +c,d @@`)를 파싱하고 ±3줄 오프셋 보정을 포함해 검증 후 원자적으로 적용. 실패 시 파일을 수정하지 않고 오류를 반환.
- **`delete_file(rel_path)` / `move_file(src_path, dst_path)`**: 보호 경로(`.git`, `.env`, `.env.*`) 및 워크스페이스 탈출 차단 후 삭제/이동 수행.
- **`glob_files(pattern="**/*", rel_path=".", max_results=200)`**: `_IGNORED_DIRS`(`.git`, `.venv`, `venv`, `node_modules`, `__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `dist`, `build`) 및 민감 파일 자동 제외.
- **`grep_code(pattern, rel_path=".", file_glob="*", regex=True, context_lines=1, max_matches=80)`**: 정규식/리터럴 코드 검색 및 전후 문맥 라인 제공.
- **`repo_map(rel_path=".", max_depth=3, include_symbols=True, max_files=120)`**: 디렉토리 트리와 Python `ast` 기반 최상위 클래스/함수 심볼 요약 제공.

### FR-102: 샌드박스 터미널 실행 및 자율 테스트/린트 검증 (`code_exec`)
신규 FastMCP 서버 `mcp_servers/code_exec.py`를 제공한다.
- **`run_command(command, rel_cwd=".", timeout_seconds=60)`**: `WORKSPACE_ROOT` 하위의 `rel_cwd`에서만 비동기 셸 실행. UTF-8(`errors="replace"`) 디코딩, 타임아웃 시 프로세스 강제 종료(`timed_out=True`), Head+Tail 출력 절삭(기본 12,000자)으로 에러 하단 트레이스백 보존.
- **`run_tests(runner="auto", target=".", extra_args="", timeout_seconds=120)`**: `pytest`(`sys.executable -m pytest -p no:cacheprovider -q`), `unittest`, `npm test` 자동 감지 실행.
- **`run_linter(tool="auto", target=".", timeout_seconds=60)`**: `ruff check` 가능 시 실행, 미설치 시 `py_compile` 기반 구문 검사 폴백.
- 위험 명령 사전 차단(`_validate_command`): `rm -rf /`, `del /f /s /q`, `format `, `shutdown`, `reboot`, `mkfs`, `dd if=`, 포크 폭탄, 원격 파이프 실행(`curl ... | sh`, `iex (irm`), `.env` 직접 읽기 등 즉시 차단.

### FR-103: Git 인식 개발 워크플로우 (`git_tools`)
신규 FastMCP 서버 `mcp_servers/git_tools.py`를 제공한다. 모든 Git 호출은 `asyncio.create_subprocess_exec("git", *args)`를 사용해 셸 인젝션을 원천 차단한다.
- **`git_status()`**: 현재 브랜치 및 변경/추적 안 된 파일 목록 반환.
- **`git_diff(staged=False, rel_path="", max_chars=15000)`**: 작업 트리 또는 staged Unified Diff 반환.
- **`git_log(limit=10)`**: 최근 커밋 히스토리 요약 반환.
- **`git_branch_list()`**: 로컬 브랜치 및 현재 브랜치 조회.
- **`git_create_branch(branch_name, checkout=True)`**: 정규식 검증된 안전한 브랜치명만 허용.
- **`git_stage_and_commit(message, paths=None)`**: `.env`, `.env.*`, `*.key`, `*.pem` 파일이 포함된 스테이징 요청은 자동 거부.

### FR-104: 3단계 자율성 모드 & 안전 명령 정책 엔진
- `ApprovalMode`: `suggest` (기본값, v1.0 호환), `auto_edit`, `full_auto`.
- `PolicyEngine.evaluate(conversation_id, namespaced_tool, arguments, approval_mode=ApprovalMode.SUGGEST)`:
  - 가상 에이전트 도구(`agent__update_plan`, `agent__delegate_subtask`)는 항상 `AUTO_ALLOW`.
  - 금지 인자 패턴(`deny_argument_patterns`)은 **모든 모드에서 항상 `DENY`**.
  - 세션 허용 캐시는 `AUTO_ALLOW`.
  - `full_auto`: 파일 변경 도구, `code_exec__*`, `git_tools__git_create_branch` 자동 허용 (`git_stage_and_commit`은 승인 유지).
  - `auto_edit`: 파일 변경 도구 자동 허용, `code_exec__run_command`는 체이닝 메타문자(`;`, `&&`, `||`, `|`, `>`) 없이 `safe_command_prefixes`로 시작할 때만 자동 허용.
  - `suggest`: v1.0 우선순위(도구 정책 → 서버 기본 정책 → 읽기 힌트 → 전역 기본 정책) 그대로 적용.

### FR-105: 실시간 파일 스냅샷, Unified Diff & 1-Click 롤백
- `SnapshotManager(workspace_root)`가 변경 대상 도구(`write_file`, `edit_file`, `apply_patch`, `delete_file`)를 감싼다.
- **승인 미리보기**: `approval_required` SSE 이벤트에 비파괴적 `diff_preview`를 첨부하여 사용자가 적용 전 변경점을 즉시 확인한다.
- **전후 스냅샷**: 도구 실행 전 원본 상태(`existed_before`, `before_content`)를 캡처하고, 실행 성공 후 실제 디스크 상태와 비교해 Unified Diff 및 `additions`/`deletions`를 산출한다.
- **영속화 및 롤백**: `file_snapshots` 테이블 저장 + `file_diff` SSE 이벤트 발행 + `POST /api/v1/conversations/{id}/changes/{snapshot_id}/rollback` 호출 시 파일 복원(신규 생성 파일은 삭제) 및 `is_rolled_back=True` 마킹.

### FR-106: 구조화 태스크 플랜 (`agent__update_plan`)
- 오케스트레이터 내장 가상 도구 `agent__update_plan(goal, steps)` 제공.
- 각 step은 `{id, title, status}` 구조이며 `status`는 `pending | in_progress | completed | failed | skipped`.
- 호출 시 `task_plans` 테이블 upsert, SSE `plan_update` 이벤트 발행, `ContextManager`의 `pinned_summary`에 활성 계획을 고정 주입하여 장기 대화 압축 시에도 계획 유실을 방지한다.

### FR-107: 프로젝트 컨텍스트 자동 주입 (`WorkspaceContextBuilder`)
- `WORKSPACE_ROOT` 내 `AGENTS.md`(폴백: `NEXUS.md`, `CLAUDE.md`)를 최대 6,000자까지 로드.
- 최대 깊이 2 / 최대 60개 항목의 경량 디렉토리 트리 및 `git status --short --branch` 요약(타임아웃 3초, 비-Git 디렉토리에서도 안전 무시) 생성.
- 프리셋이 `codex_engineer`이거나 워크스페이스에 `AGENTS.md`가 존재할 때 시스템 프롬프트 블록으로 자동 주입.
- `GET /api/v1/workspace/context` 엔드포인트로 Web UI 모달 및 CLI에서 확인 가능.

### FR-108: 서브에이전트 위임, 코드 인식 컨텍스트 압축 & LoopGuard
- **`agent__delegate_subtask(task, focus="explore")`**: `subagent_depth < 1`일 때만 노출되는 읽기 전용 탐색 서브에이전트 도구. 최대 6턴, 허용 서버를 `["workspace_fs", "git_tools", "local_sqlite_utils"]`로 제한해 안전하게 실행하고 `subagent_start` / `subagent_result` SSE 이벤트를 발행.
- **코드 인식 컨텍스트 압축(`ContextManager`)**: 오래된 장문 Tool 출력 축약 시 앞부분만 남기던 방식에서 **Head+Tail 절삭**으로 개선하여 하단의 에러 요약/스택 트레이스를 보존. 또한 `pinned_summary`(활성 계획 + 수정 파일 목록)를 유지.
- **LoopGuard**: 동일한 `(tool_name, arguments)` 조합이 연속 실패하는 횟수를 추적하고, 3회 연속 실패 시 도구 결과에 자가 수정 유도 지침(`[LoopGuard Warning] ...`)을 자동 부착.

### FR-109: 상용 Codex급 Web IDE/Chat UI
- **Topbar**: `#approvalModeSelect`(`suggest` / `auto_edit` / `full_auto`), `#openWorkspaceBtn`(Workspace/AGENTS.md/Git/Repo Map 모달).
- **Live Plan 패널**: 채팅 헤더 아래 접이식 `#planPanel` — SSE `plan_update` 실시간 갱신.
- **Changed Files & Diff Inspector**: 우측 인스펙터 상단 `#changesCard` — 파일별 `+N / -M`, 확장형 컬러 Unified Diff, 1-Click Rollback 버튼.
- **승인 카드 고도화**: `diff_preview` 컬러 렌더링 및 셸 명령 하이라이트.
- **서브에이전트 타임라인 카드**: `subagent_start` / `subagent_result` 시각화.

### FR-110: 상용 Codex급 CLI (`nexus-agent exec`, `nexus-agent chat`)
- **`nexus-agent exec "<prompt>" [--mode] [--workspace] [--preset] [--provider] [--model] [--json]`**: 헤드리스 자율 코딩 실행. 계획/도구/Diff/최종 답변을 스트리밍 출력(또는 `--json` JSONL 이벤트 출력)하고 성공/실패에 따라 exit code `0`/`1` 반환.
- **`nexus-agent chat [--mode] [--workspace] [--preset] [--provider] [--model]`**: 터미널 대화형 Codex REPL. 내장 슬래시 명령 `/mode`, `/plan`, `/diff`, `/rollback <id>`, `/exit` 지원.

---

## 5. 데이터 모델 및 DB 스키마 확장

```mermaid
erDiagram
    conversations ||--o{ messages : has
    conversations ||--o{ tool_executions : logs
    conversations ||--o| task_plans : tracks
    conversations ||--o{ file_snapshots : checkpoints

    conversations {
        string id PK
        string title
        string preset_id FK
        string provider_id FK
        string model_name
        json model_params
        string approval_mode "NEW: suggest|auto_edit|full_auto"
        string workspace_path "NEW: nullable"
        bool is_pinned
        bool is_archived
        datetime created_at
        datetime updated_at
    }

    task_plans {
        string conversation_id PK,FK
        text goal
        json steps "list[{id,title,status}]"
        datetime updated_at
    }

    file_snapshots {
        string id PK
        string conversation_id FK
        string tool_execution_id
        string rel_path
        string operation "write_file|edit_file|apply_patch|delete_file"
        bool existed_before
        text before_content
        text after_content
        text unified_diff
        int additions
        int deletions
        bool is_rolled_back
        datetime created_at
    }
```

### 5.1 기존 SQLite DB 안전 자동 마이그레이션
`src/nexus_agent/db/session.py`의 `init_db(engine)`에서 `Base.metadata.create_all` 이후 SQLite 방언에 한해 `PRAGMA table_info(conversations)`를 조회하고, 누락된 `approval_mode`(`VARCHAR(30) DEFAULT 'suggest'`)와 `workspace_path`(`VARCHAR(500)`) 컬럼을 `ALTER TABLE`로 안전하게 추가한다.

---

## 6. REST API 및 SSE v2 프로토콜 명세

### 6.1 신규 REST 엔드포인트 (`src/nexus_agent/api/codex.py`)

| Method | Path | 설명 |
|---|---|---|
| `GET` | `/api/v1/conversations/{conversation_id}/plan` | 대화의 최신 `task_plans` 레코드 반환 (`null` 가능) |
| `GET` | `/api/v1/conversations/{conversation_id}/changes` | 대화에서 생성된 `file_snapshots` 목록 및 통계(`additions`, `deletions`, `is_rolled_back`) 반환 |
| `POST` | `/api/v1/conversations/{conversation_id}/changes/{snapshot_id}/rollback` | 지정 스냅샷 시점으로 파일 복원(신규 생성 파일 삭제) 후 `is_rolled_back=true` 갱신 |
| `GET` | `/api/v1/workspace/context` | 현재 `WORKSPACE_ROOT`, `AGENTS.md`, Git 상태 요약, 디렉토리 트리 반환 |

### 6.2 기존 엔드포인트 확장
- `POST /api/v1/conversations`, `PATCH /api/v1/conversations/{id}`: `approval_mode`, `workspace_path` 필드 수용 및 직렬화.
- `GET /api/v1/conversations/{id}`: 응답에 `plan`, `file_snapshots` 포함.
- `POST /api/v1/conversations/{id}/messages`, `PATCH /api/v1/conversations/{id}/messages/{message_id}`: 선택적 `approval_mode` 오버라이드 지원.

### 6.3 SSE v2 신규 이벤트

| Event Name | Payload 주요 필드 | 설명 |
|---|---|---|
| `plan_update` | `goal`, `steps: [{id, title, status}]`, `updated_at` | 태스크 플랜 갱신 |
| `file_diff` | `snapshot_id`, `rel_path`, `operation`, `unified_diff`, `additions`, `deletions`, `is_rolled_back` | 파일 변경 스냅샷 및 Diff 생성 |
| `subagent_start` | `subagent_id`, `task`, `focus`, `depth` | 읽기 전용 서브에이전트 시작 |
| `subagent_result` | `subagent_id`, `summary`, `is_error`, `iterations` | 서브에이전트 완료 요약 |
| `approval_required` *(확장)* | 기존 필드 + `diff_preview?: string` | 파일 변경 승인 전 Diff 미리보기 |

---

## 7. 보안·샌드박스 설계 및 자율성 권한 매트릭스

### 7.1 모드별 도구 실행 권한 매트릭스

| 도구 범주 | `suggest` (기본) | `auto_edit` | `full_auto` |
|---|---|---|---|
| 읽기/탐색 (`read_*`, `list_*`, `glob_*`, `grep_*`, `repo_map`, `git_status`, `git_diff`, `git_log`, `git_branch_list`) | `AUTO_ALLOW` | `AUTO_ALLOW` | `AUTO_ALLOW` |
| 가상 도구 (`agent__update_plan`, `agent__delegate_subtask`) | `AUTO_ALLOW` | `AUTO_ALLOW` | `AUTO_ALLOW` |
| 워크스페이스 수정 (`write_file`, `edit_file`, `apply_patch`, `delete_file`, `move_file`) | `REQUIRE_APPROVAL` | `AUTO_ALLOW` | `AUTO_ALLOW` |
| 안전 셸 명령 (`safe_command_prefixes`, 체이닝 없음) | `REQUIRE_APPROVAL` | `AUTO_ALLOW` | `AUTO_ALLOW` |
| 테스트/린트 (`run_tests`, `run_linter`) | `AUTO_ALLOW` (정책 오버라이드 가능) | `AUTO_ALLOW` | `AUTO_ALLOW` |
| 일반 셸 명령 (`code_exec__run_command`) | `REQUIRE_APPROVAL` | `REQUIRE_APPROVAL` | `AUTO_ALLOW` |
| Git 브랜치 생성 (`git_create_branch`) | `REQUIRE_APPROVAL` | `REQUIRE_APPROVAL` | `AUTO_ALLOW` |
| Git 커밋 (`git_stage_and_commit`) | `REQUIRE_APPROVAL` | `REQUIRE_APPROVAL` | `REQUIRE_APPROVAL` |
| 금지 패턴 (`.env`, `..`, `.git` 직접 접근, 파괴적 명령) | **`DENY`** | **`DENY`** | **`DENY`** |

### 7.2 보호 경계
1. **Path Traversal 차단**: 모든 파일/명령 `cwd`는 `WORKSPACE_ROOT.resolve().is_relative_to(root)`를 통과해야 한다.
2. **시크릿 파일 보호**: `.env`, `.env.*`, `*.key`, `*.pem`, `.git`은 읽기·쓰기·검색·스테이징 모두 차단.
3. **명령어 인젝션/파괴 차단**: `code_exec`는 파괴적 패턴 차단 + 타임아웃 강제 종료, `git_tools`는 `exec` 인자 배열 호출 사용.

---

## 8. 모듈별 구현 청사진

| 계층 | 파일 경로 | 핵심 역할 |
|---|---|---|
| **Domain** | `src/nexus_agent/domain/enums.py` | `ApprovalMode`, `PlanStepStatus` 추가 |
| **Domain** | `src/nexus_agent/domain/schemas.py` | `PlanStep`, `TaskPlanSchema`, `FileSnapshotSchema`, `RollbackResponse`, SSE v2 이벤트 확장 |
| **DB** | `src/nexus_agent/db/models.py` | `ConversationORM` 확장, `TaskPlanORM`, `FileSnapshotORM` |
| **DB** | `src/nexus_agent/db/session.py` | `_ensure_sqlite_columns` 안전 자동 마이그레이션 |
| **MCP** | `mcp_servers/workspace_fs.py` | `read_file_range`, `edit_file`, `apply_patch`, `delete_file`, `move_file`, `glob_files`, `grep_code`, `repo_map` |
| **MCP** | `mcp_servers/code_exec.py` | `run_command`, `run_tests`, `run_linter` (샌드박스 + 위험 명령 차단 + Head+Tail) |
| **MCP** | `mcp_servers/git_tools.py` | `git_status`, `git_diff`, `git_log`, `git_branch_list`, `git_create_branch`, `git_stage_and_commit` |
| **Config** | `configs/mcp_servers.json` | `code_exec`, `git_tools` 등록 및 `workspace_fs` 신규 쓰기 도구 정책 |
| **Config** | `configs/security_policy.yaml` | `safe_command_prefixes`, 위험 패턴, 읽기 힌트 확장 |
| **Config** | `configs/presets/codex_engineer.yaml` | Codex 자율 엔지니어 프리셋 |
| **Agent** | `src/nexus_agent/agent/workspace_context.py` | `WorkspaceContextBuilder` (`AGENTS.md` + Tree + Git 요약) |
| **Agent** | `src/nexus_agent/agent/snapshot_manager.py` | `SnapshotManager` (Diff Preview, 스냅샷 캡처, 롤백 복원) |
| **Agent** | `src/nexus_agent/agent/policy_engine.py` | 3단계 `ApprovalMode` 평가 엔진 |
| **Agent** | `src/nexus_agent/agent/context_manager.py` | Head+Tail 절삭 & `pinned_summary` 보존 |
| **Agent** | `src/nexus_agent/agent/orchestrator.py` | 가상 도구(`update_plan`, `delegate_subtask`), 스냅샷 훅, LoopGuard |
| **API** | `src/nexus_agent/api/codex.py` | `/plan`, `/changes`, `/rollback`, `/workspace/context` |
| **API** | `src/nexus_agent/api/chat.py` | 모드 해석, 컨텍스트 주입, `codex_engineer` 반복 한도, 콜백 영속화 |
| **API** | `src/nexus_agent/api/conversations.py` | `approval_mode`, `workspace_path`, `plan`, `file_snapshots` 포함 |
| **API** | `src/nexus_agent/api/deps.py`, `main.py`, `router.py` | DI 컨테이너 및 라우터 연결 |
| **CLI** | `src/nexus_agent/cli.py` | `exec`, `chat` 서브커맨드 추가 |
| **UI** | `static/index.html`, `css/app.css`, `js/chat_view.js`, `js/main.js` | 모드 선택, Live Plan, Diff Viewer, Rollback, Workspace 모달 |

---

## 9. 테스트 전략 및 인수 조건 (AC-101 ~ AC-110)

| AC ID | 검증 항목 | 테스트 파일 | 통과 기준 |
|---|---|---|---|
| **AC-101** | `workspace_fs` 신규 도구(`read_file_range`, `edit_file`, `apply_patch`, `delete_file`, `move_file`, `glob_files`, `grep_code`, `repo_map`) | `tests/unit/test_codex_tools.py` | 정밀 치환, 중복 타깃 오류, hunk 패치, AST 심볼 추출, 보호 경로 차단 통과 |
| **AC-102** | `code_exec` 명령 실행, 테스트/린트, 위험 명령 차단, 타임아웃 | `tests/unit/test_codex_tools.py` | 정상 명령/pytest 성공, `rm -rf /` 등 차단, 타임아웃 시 `timed_out=True` |
| **AC-103** | `git_tools` 임시 Git 저장소 연동 및 시크릿 차단 | `tests/unit/test_codex_tools.py` | `status`/`diff`/`log`/`branch`/`commit` 성공, `.env` 스테이징 거부 |
| **AC-104** | `PolicyEngine` 3단계 모드(`suggest`/`auto_edit`/`full_auto`) | `tests/unit/test_codex_engine.py` | 모드별 허용/승인 분기 정확, `DENY` 패턴은 모든 모드에서 차단 |
| **AC-105** | `SnapshotManager` Diff 미리보기, 스냅샷 계산 및 롤백 복원 | `tests/unit/test_codex_engine.py` | 수정 파일 원복 및 신규 생성 파일 삭제 검증 |
| **AC-106** | `WorkspaceContextBuilder` & `ContextManager` 코드 인식 압축 | `tests/unit/test_codex_engine.py` | `AGENTS.md` 로드, Head+Tail 오류 보존, `pinned_summary` 유지 |
| **AC-107** | `AgentOrchestrator` 가상 도구(`update_plan`, `delegate_subtask`), `file_diff`, LoopGuard | `tests/unit/test_codex_engine.py` | SSE `plan_update`, `subagent_start`/`result`, `file_diff`, 3회 실패 경고 확인 |
| **AC-108** | E2E FastAPI SSE (`codex_engineer` + `auto_edit` + `/plan` + `/changes` + `/rollback` + `/workspace/context`) | `tests/integration/test_codex_e2e.py` | 전체 플로우 HTTP 200 & 실제 워크스페이스 롤백 복원 확인 |
| **AC-109** | 기존 v1.0 테스트 14건 회귀 무결성 | 기존 전체 `tests/` | 14/14 PASS (기존 `suggest` 기본 동작 유지) |
| **AC-110** | CLI 등록 및 구문/린트 검증 | `nexus_agent.cli --help`, `ruff` / `py_compile` | `serve`, `mcp-serve`, `db-init`, `doctor`, `exec`, `chat` 등록 및 에러 0 |
