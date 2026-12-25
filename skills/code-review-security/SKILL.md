---
name: code-review-security
description: 코드 리뷰 및 보안 점검(경로 탈출, XSS, 비동기 안전성, 비밀키 노출, 테스트 격리)을 체계적으로 수행할 때 사용
tags:
- review
- security
- quality
enabled: true
---

# Code Review & Security Checklist

변경 사항을 리뷰하거나 보안 감사를 수행할 때 아래 체크리스트 순서대로 점검하고 근거(파일 경로·라인·재현 조건)와 함께 보고합니다.

## 1. 경로 탈출 및 입력 검증 (Critical)
- 모든 파일 읽기/쓰기/삭제 로직이 `resolve().is_relative_to(base_dir)` 검증을 통과하는가?
- 사용자 입력 파일명/스킬명/ID에서 `/`, `\`, `..` 및 널 바이트가 차단되는가?
- 셸 명령 실행 시 체이닝/인젝션 가능성과 `PolicyEngine` 우회 여부는 없는가?

## 2. 비밀키 및 민감 정보 보호 (Critical)
- `.env`, `*.key`, `*.pem`, API 키, Bearer 토큰이 로그·응답·에러 메시지·커밋에 노출되지 않는가?
- 테스트 코드에 실제 키나 개인 경로가 하드코딩되어 있지 않은가?

## 3. 프론트엔드 XSS 방지 (High)
- `static/js/`에서 `innerHTML`로 삽입하는 모든 사용자/LLM/파일/메타데이터 문자열이 `escapeHtml()` 또는 `renderMarkdownSafe()`로 이스케이프되는가?
- 동적 `data-*` 속성이나 URL에도 이스케이프 및 스킴 검증이 적용되는가?

## 4. 비동기 안전성 및 Windows 호환성 (Medium)
- `async def` 함수 내부에 장시간 블로킹 I/O가 이벤트 루프를 막지 않는가?
- 파일/서브프로세스 I/O에 `encoding="utf-8", errors="replace"`가 명시되었는가?
- 예외를 무음으로 삼키는 `except Exception: pass`로 인해 디버깅 단서가 사라지지 않는가?

## 5. 테스트 격리 및 검증 (Medium)
- 새 테스트가 `tmp_path` / `tmp_settings`로 격리되어 실제 `data/nexus_agent.db`나 `data/workspace_state.json`을 오염시키지 않는가?
- 기본 `approval_mode="suggest"` 하위 호환성이 유지되는가?

## 보고 형식
- 심각도(`Critical` / `High` / `Medium` / `Low`) 순으로 정렬하고, **파일명:라인**, **위험 내용**, **구체적 수정안**을 간결하게 제시합니다.
