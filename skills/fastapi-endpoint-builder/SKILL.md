---
name: fastapi-endpoint-builder
description: NexusAgent에 새 FastAPI REST/SSE 엔드포인트와 Pydantic v2 스키마, 통합 테스트를 추가할 때 사용하는 표준 절차
tags:
- backend
- fastapi
- api
enabled: true
---

# FastAPI Endpoint Builder

NexusAgent 백엔드에 새 REST/SSE 엔드포인트를 추가할 때는 아래 순서와 규칙을 준수합니다.

## 1. 계층 경계 확인
- 의존 방향: `api/` → `agent/` → `domain/` / `db/` / `llm/` / `mcp_hub/`
- 하위 계층(`agent/`, `domain/`, `db/`)에서 `api/` 모듈을 import하지 않습니다.

## 2. 요청/응답 스키마 정의 (`src/nexus_agent/domain/schemas.py`)
- 모듈 상단에 `from __future__ import annotations`를 유지합니다.
- Pydantic v2 `BaseModel`로 입력/출력 DTO를 정의하고 `Field(...)` 제약을 명시합니다.
- 경로/식별자 파라미터는 정규식 또는 `ValueError` 검증을 포함합니다.

## 3. 서비스/매니저 로직 구현 (`src/nexus_agent/agent/` 또는 `db/`)
- 파일 I/O는 항상 `encoding="utf-8", errors="replace"`를 지정합니다.
- 모든 파일 경로는 `resolve().is_relative_to(root)` 경계 검증을 통과해야 합니다.
- DB 스키마 변경 시 `src/nexus_agent/db/session.py`의 SQLite 자동 컬럼 마이그레이션에 반영합니다.

## 4. FastAPI 라우터 추가 (`src/nexus_agent/api/*.py` → `api/router.py`)
- 의존성은 `AppContainer` (`Depends(get_container)`)와 `AsyncSession` (`Depends(get_db_session)`)으로 주입합니다.
- 인증이 필요한 라우터에는 `dependencies=[Depends(require_auth)]`를 적용합니다.
- 입력 오류는 `HTTPException(status_code=400)`, 미존재는 `404`로 명확히 매핑합니다.
- 새 라우터 파일이면 `src/nexus_agent/api/router.py`에 `include_router`로 등록합니다.

## 5. 테스트 및 검증
- `tests/integration/`에 `tmp_settings`로 격리된 `httpx.AsyncClient(ASGITransport)` 통합 테스트를 추가합니다.
- 정상 경로(200/201), 잘못된 입력(400), 미존재(404)를 모두 검증합니다.
- 아래 명령을 실행해 모두 통과시킵니다:
  1. `.venv\Scripts\ruff.exe check --no-cache --select E9,F src mcp_servers tests`
  2. `.venv\Scripts\pytest.exe -p no:cacheprovider -v`
