# NexusAgent 구현 및 검증 체크리스트 (`Agent기능PRD.md` 기반)

> 각 작업 및 테스트 검증이 완료될 때마다 `[x]`로 표시합니다.

## Step 1. 프로젝트 스캐폴딩 & 설정
- [x] `pyproject.toml` (의존성, `hatchling` 빌드 설정, `nexus-agent` CLI 엔트리포인트)
- [x] `.env.example`, `.gitignore`, `Dockerfile`, `docker-compose.yml`
- [x] `configs/config.yaml`, `configs/mcp_servers.json`, `configs/security_policy.yaml`
- [x] `configs/presets/general_assistant.yaml`, `configs/presets/code_mcp_engineer.yaml`
- [x] `workspace/README.md` (내장 FastMCP 테스트용 샘플 파일)

## Step 2. Core, Domain 및 Async SQLAlchemy DB 계층
- [x] `core/config.py`, `core/security.py` (Fernet 암복호화, Path Traversal & SSRF 방어), `core/logging.py`, `core/exceptions.py`
- [x] `domain/enums.py`, `domain/schemas.py` (Pydantic v2 DTO), `domain/interfaces.py` (`BaseLLMProvider`, `PluginHook`, `BaseMemoryStore`, `BaseRetriever`)
- [x] `db/session.py`, `db/models.py` (ERD 8개 테이블), `db/repositories.py` (CRUD & 초기 시딩)

## Step 3. 멀티 LLM & 로컬 LLM 어댑터 계층
- [x] `llm/pricing.py` (클라우드 단가표 + 로컬 모델 `$0.00` 처리)
- [x] `llm/local_utils.py` (`ThinkTagStreamParser`, `PromptToolCallFallback`, `discover_local_runtimes`)
- [x] `llm/openai_compat.py` (OpenAI, Ollama, vLLM, LM Studio, llama.cpp 통합 + 재시도 + `extra_body`)
- [x] `llm/ollama_provider.py` (`/api/tags`, `/api/ps`, `/api/pull` 지원)
- [x] `llm/anthropic_provider.py`, `llm/gemini_provider.py`, `llm/registry.py`

## Step 4. 내장 FastMCP 서버 3종, MCP Hub 및 Agent-as-MCP-Server
- [x] `mcp_servers/workspace_fs.py` (`list_dir`, `read_file`, `write_file`, `search_text` + 샌드박스 보안)
- [x] `mcp_servers/web_tools.py` (`fetch_url_markdown`, `fetch_json` + SSRF 차단)
- [x] `mcp_servers/local_sqlite_utils.py` (`current_time`, `format_json`, `compute_hash`, `query_sqlite_readonly`)
- [x] `mcp_hub/converter.py`, `mcp_hub/process_runner.py` (500줄 로그 링버퍼)
- [x] `mcp_hub/hub_manager.py` (`stdio`/`streamable_http`/`sse`, 네임스페이스 `{server}__{tool}`, Health Check)
- [x] `mcp_hub/agent_mcp_server.py` (`ask_agent`, `list_presets`, `get_conversation_summary`)

## Step 5. Agent 오케스트레이터, 정책/HITL 엔진 및 플러그인
- [x] `agent/context_manager.py` (토큰 추정 및 컨텍스트 윈도우 압축)
- [x] `agent/policy_engine.py` (3단계 정책 + 인자 패턴 차단 + 세션 허용 캐시)
- [x] `agent/hitl_manager.py` (`asyncio.Future` 승인/수정/거부/타임아웃 + DB 영속화)
- [x] `agent/plugin_loader.py` (`entry_points` 플러그인 탐색 & Hook 파이프라인)
- [x] `agent/orchestrator.py` (ReAct 루프, 병렬 Tool Call, 오류 자가복구, Stop 취소)

## Step 6. FastAPI REST/SSE API 게이트웨이 & CLI
- [x] `api/conversations.py`, `api/chat.py` (SSE 스트리밍, Stop, Regenerate, Edit Branch)
- [x] `api/approvals.py`, `api/providers.py` (로컬 탐지, Ollama status/pull 포함)
- [x] `api/mcp.py` (CRUD, Reconnect, Logs, Tool Playground, Resource/Prompt), `api/presets.py`, `api/system.py`
- [x] `main.py` (Lifespan, 정적 UI 서빙) & `cli.py` (`serve`, `mcp-serve`, `doctor`, `db-init`)

## Step 7. 상용급 Zero-build 채팅 Web UI (`static/`)
- [x] `static/index.html`, `static/css/tokens.css`, `static/css/app.css` (다크/라이트 3-패널 레이아웃)
- [x] `static/js/api_client.js`, `static/js/markdown_renderer.js` (마크다운/코드복사/KaTeX/Mermaid/XSS sanitize)
- [x] `static/js/chat_view.js`, `static/js/sidebar.js`, `static/js/inspector.js`, `static/js/main.js`

## Step 8. 테스트, 환경 구성 및 실전 검증
- [x] Python / `uv` 환경 구성 및 `uv sync --extra dev` 성공 (`uv 0.13.13`, `Python 3.12.16`, `103개 패키지`)
- [x] 단위 테스트 작성 및 통과 (`test_local_utils.py`, `test_policy_hitl.py`, `test_orchestrator.py`, `test_mcp_servers.py` — 9개 PASS)
- [x] 통합 E2E 테스트 작성 및 통과 (`test_api_e2e.py`: SSE + HITL + FastMCP + Metrics + Agent-as-MCP-Server — 2개 PASS, 총 11/11 PASS)
- [x] 실서버 기동 후 HTTP 엔드포인트(`/api/v1/health`, `/`, `/api/v1/presets`, `/api/v1/mcp/servers`, `/api/v1/providers/local/discover`) 검증 완료 (`mcp_tools_loaded=10`, 서버 3종 `connected`)
