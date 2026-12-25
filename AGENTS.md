# AGENTS.md — NexusAgent 엔지니어링 가이드

이 파일은 NexusAgent 저장소에서 작업하는 모든 AI 코딩 에이전트(Codex, Claude Code, Antigravity, NexusAgent 자체 에이전트)에게 **항상 주입되는 프로젝트 공통 규칙**입니다.

> **참고**: 이 파일은 매 턴 자동으로 컨텍스트에 포함되므로 **간결한 규칙·아키텍처·검증 기준**만 유지합니다. 특정 작업의 상세 매뉴얼/자동화 절차(예: DB 마이그레이션 런북, 배포 체크리스트)는 별도의 **Skill(`SKILL.md`)** 문서로 분리하세요.

---

## 1. 핵심 개발 루프 (반드시 준수)
1. **Explore (추측 금지)**: 수정 전에 `workspace_fs__repo_map`, `grep_code`, `read_file_range`, `git_tools__git_status`로 실제 코드와 호출부를 먼저 읽으세요.
2. **Plan (계획 추적)**: 3단계 이상 작업은 `agent__update_plan`으로 `pending` / `in_progress` / `completed` 상태를 갱신하세요. 복잡한 읽기 전용 조사는 `agent__delegate_subtask`로 위임합니다.
3. **Surgical Patch (최소 변경)**: 전체 덮어쓰기(`write_file`) 대신 `edit_file` 또는 `apply_patch`로 필요한 줄만 정밀 수정하세요. 요청 범위 밖의 리팩토링·주석 정리·포맷 변경을 하지 마세요.
4. **Verify (실제 검증)**: 코드 수정 후 반드시 테스트·린트·구문 검사를 실행하세요. 실패하면 원인을 근본적으로 고친 뒤 다시 검증합니다. (동일 접근 3회 연속 실패 시 방법을 전환하거나 사용자에게 보고하세요.)
5. **Report (간결 보고)**: 변경 파일, 실행한 검증 명령과 결과(PASS/FAIL), 남은 리스크만 명확히 보고하세요.

---

## 2. 아키텍처 및 계층 경계
- `src/nexus_agent/core/`: 설정(`config.py`), 보안/암호화(`security.py`), 로깅, 예외
- `src/nexus_agent/domain/`: `enums.py`, Pydantic v2 DTO(`schemas.py`), 추상 인터페이스(`interfaces.py`)
- `src/nexus_agent/db/`: Async SQLAlchemy 2.0 모델(`models.py`), 세션·SQLite 자동 마이그레이션(`session.py`), 리포지토리(`repositories.py`)
- `src/nexus_agent/llm/`: 멀티 LLM 어댑터 (`openai_compat`, `ollama_provider`, `anthropic_provider`, `gemini_provider`)
- `src/nexus_agent/mcp_hub/`: FastMCP 클라이언트 풀, 네임스페이스 라우터(`{server}__{tool}`), Agent-as-MCP-Server
- `src/nexus_agent/agent/`: `orchestrator`, `policy_engine`, `hitl_manager`, `snapshot_manager`, `workspace_context`, `workspace_manager`, `context_manager`
- `src/nexus_agent/api/`: FastAPI REST/SSE 라우터 (`chat`, `conversations`, `codex`, `mcp`, `providers`, `approvals`, `presets`, `system`)
- `mcp_servers/`: 독립 FastMCP 서버 (`workspace_fs`, `code_exec`, `git_tools`, `web_tools`, `local_sqlite_utils`, `weather_tools`, `web_qa_playwright`)
- `configs/`: `config.yaml`, `mcp_servers.json`, `security_policy.yaml`, `presets/*.yaml`
- `static/`: Zero-build HTML/CSS/ES Modules SPA (번들러 없음)
- `tests/`: `unit/`, `integration/` (`pytest-asyncio`, `MockLLMProvider`)

**의존 방향 원칙**: `api/` → `agent/` → `domain/` / `db/` / `llm/` / `mcp_hub/`. 하위 계층이 상위 API 계층을 import하지 않도록 유지하세요.

---

## 3. 코딩 규칙
- **Python (3.11+)**:
  - 모든 모듈 상단에 `from __future__ import annotations`, 함수에 명확한 타입 힌트 작성
  - DTO는 Pydantic v2, DB 접근은 Async SQLAlchemy 2.0, 의존성 주입은 `AppContainer` 패턴 사용
  - Windows 환경 호환을 위해 파일/서브프로세스 I/O에 항상 `encoding="utf-8", errors="replace"` 명시
  - 하위 호환성 유지: 기본 `approval_mode`는 `"suggest"`, DB 스키마 변경 시 `db/session.py`에 기존 SQLite 자동 컬럼 마이그레이션 포함
- **Frontend (`static/`)**:
  - 빌드 도구 없이 동작하는 순수 ES Modules 유지
  - DOM 삽입 시 사용자/LLM/파일 출력은 반드시 `escapeHtml()` 또는 `renderMarkdownSafe()`로 XSS 이스케이프
  - JS 수정 후 항상 `node --check`로 구문 검증
- **FastMCP 서버 (`mcp_servers/`)**:
  - `WORKSPACE_ROOT`는 모듈 임포트 시점 고정이 아닌 동적 조회로 처리하고, 모든 파일/실행 경로에 `resolve().is_relative_to(root)` 검증 적용

---

## 4. 검증 명령
```powershell
# 전체 단위/E2E 테스트
.venv\Scripts\pytest.exe -p no:cacheprovider -v

# 핵심 정적 검사 (문법/미정의 심볼/미사용 import)
.venv\Scripts\ruff.exe check --no-cache --select E9,F src mcp_servers tests

# 프론트엔드 JS 구문 검사
node --check static/js/main.js
```

---

## 5. 절대 금지 사항 (Hard Rules)
- `.env`, `.env.*`, `*.key`, `*.pem`, API 키를 읽거나 로그·커밋·응답에 노출하지 마세요.
- `WORKSPACE_ROOT` 경계 탈출(`..`), OS 시스템 디렉토리 지정, 파괴적 셸 명령(`rm -rf /`, `format`, `shutdown` 등)을 실행하지 마세요.
- 테스트를 실행하지 않고 "통과했다"고 보고하거나, 실패하는 테스트를 근거 없이 삭제·우회(`skip`)하지 마세요.
- 사용자 요청 없이 `git push --force`를 하거나 기존 커밋 히스토리를 덮어쓰지 마세요.
- 테스트 작성 시 `tmp_path` / `tmp_settings`로 격리하여 실제 `data/nexus_agent.db`나 `data/workspace_state.json`을 오염시키지 마세요.
