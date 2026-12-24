from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from fastmcp import FastMCP

mcp = FastMCP(
    name="web_qa_playwright",
    instructions=(
        "개발 중인 웹 사이트를 실제 Chrome 브라우저의 마우스·키보드 동작으로 자동 테스트(QA)하고, "
        "현재 Windows PC 전체 화면을 직접 캡쳐하는 FastMCP 서버. "
        "일반적인 '화면 캡쳐/스크린샷' 요청에는 capture_desktop_screen 도구를 먼저 호출하고, "
        "반환된 markdown_image(예: ![...](/api/v1/workspace/screenshots/...))를 최종 답변에 그대로 포함하세요."
    ),
)

ROOT_DIR = Path(os.environ.get("WORKSPACE_ROOT", "./workspace")).resolve()
SCREENSHOT_DIR = (ROOT_DIR / "qa_screenshots").resolve()


def _get_screenshot_dir() -> Path:
    root = Path(os.environ.get("WORKSPACE_ROOT", str(ROOT_DIR))).resolve()
    sdir = (root / "qa_screenshots").resolve()
    sdir.mkdir(parents=True, exist_ok=True)
    return sdir


class _BrowserSession:
    """단일 QA 테스트 세션을 유지하는 Playwright Chrome/Edge 매니저."""

    def __init__(self) -> None:
        self.pw: Any = None
        self.browser: Any = None
        self.context: Any = None
        self.page: Any = None
        self.headless: bool = False
        self.channel: str = "chrome"
        self.console_errors: list[str] = []
        self.page_errors: list[str] = []

    def clear_errors(self) -> None:
        self.console_errors.clear()
        self.page_errors.clear()

    def _attach_listeners(self, page: Any) -> None:
        def _on_console(msg: Any) -> None:
            if getattr(msg, "type", "") == "error":
                self.console_errors.append(str(getattr(msg, "text", ""))[:300])

        def _on_pageerror(err: Any) -> None:
            self.page_errors.append(str(err)[:300])

        page.on("console", _on_console)
        page.on("pageerror", _on_pageerror)

    async def ensure_page(self, headless: bool = False) -> Any:
        if self.page is not None and not self.page.is_closed() and self.headless == headless:
            return self.page

        await self.close()
        from playwright.async_api import async_playwright

        self.pw = await async_playwright().start()
        last_exc: Exception | None = None
        modes = [headless] if headless else [False, True]
        chosen_headless = headless
        for try_headless in modes:
            for ch in ("chrome", "msedge", None):
                try:
                    launch_kwargs: dict[str, Any] = {
                        "headless": try_headless,
                        "args": ["--start-maximized"] if not try_headless else [],
                    }
                    if ch is not None:
                        launch_kwargs["channel"] = ch
                    self.browser = await self.pw.chromium.launch(**launch_kwargs)
                    self.channel = ch or "chromium"
                    chosen_headless = try_headless
                    break
                except Exception as exc:
                    last_exc = exc
            if self.browser is not None:
                break
        if self.browser is None:
            await self.close()
            raise RuntimeError(f"설치된 Chrome/Edge/Chromium 브라우저 실행 실패: {last_exc}")

        self.context = await self.browser.new_context(
            viewport={"width": 1280, "height": 800} if chosen_headless else None
        )
        self.page = await self.context.new_page()
        self.headless = chosen_headless
        self.clear_errors()
        self._attach_listeners(self.page)
        return self.page

    async def close(self) -> None:
        for attr in ("page", "context", "browser"):
            obj = getattr(self, attr, None)
            if obj is not None:
                try:
                    await obj.close()
                except Exception:
                    pass
                setattr(self, attr, None)
        if self.pw is not None:
            try:
                await self.pw.stop()
            except Exception:
                pass
            self.pw = None


_SESSION = _BrowserSession()


def _safe_screenshot_path(filename: str) -> Path:
    sdir = _get_screenshot_dir()
    raw = (filename or "qa_capture.png").strip()
    if "/" in raw or "\\" in raw or ".." in raw:
        raise ValueError(f"허용되지 않는 스크린샷 파일명입니다: '{filename}'")
    if not raw.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
        raw += ".png"
    target = (sdir / raw).resolve()
    if not target.is_relative_to(sdir):
        raise ValueError(f"스크린샷 경로가 허용 범위를 벗어났습니다: '{filename}'")
    return target


def _capture_desktop_screen_sync(target: Path, monitor_index: int = 0) -> tuple[int, int]:
    """현재 데스크톱 화면을 PNG로 캡쳐한다(Windows: .NET Graphics.CopyFromScreen)."""
    if sys.platform == "win32":
        ps_script = (
            "$ErrorActionPreference = 'Stop'; "
            "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
            "try { "
            "  Add-Type -Namespace Win32 -Name Native -MemberDefinition '[System.Runtime.InteropServices.DllImport(\"user32.dll\")] public static extern bool SetProcessDPIAware();' -ErrorAction SilentlyContinue; "
            "  [Win32.Native]::SetProcessDPIAware() | Out-Null; "
            "} catch {} "
            "$idx = [int]$env:NEXUS_MONITOR_IDX; "
            "if ($idx -lt 0) { $b = [System.Windows.Forms.SystemInformation]::VirtualScreen; } "
            "else { "
            "  $screens = [System.Windows.Forms.Screen]::AllScreens; "
            "  if ($idx -ge $screens.Length) { $idx = 0; } "
            "  $b = $screens[$idx].Bounds; "
            "} "
            "$bmp = New-Object System.Drawing.Bitmap($b.Width, $b.Height); "
            "$g = [System.Drawing.Graphics]::FromImage($bmp); "
            "$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size); "
            "$bmp.Save($env:NEXUS_CAPTURE_PATH, [System.Drawing.Imaging.ImageFormat]::Png); "
            "$g.Dispose(); $bmp.Dispose(); "
            "Write-Output ($b.Width.ToString() + 'x' + $b.Height.ToString());"
        )
        env = dict(os.environ)
        env["NEXUS_CAPTURE_PATH"] = str(target)
        env["NEXUS_MONITOR_IDX"] = str(int(monitor_index))
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            env=env,
            check=False,
        )
        if proc.returncode != 0 or not target.exists():
            err_msg = (proc.stderr or proc.stdout or "unknown error").strip()
            raise RuntimeError(f"Windows 데스크톱 화면 캡쳐 실패: {err_msg}")
        dims = (proc.stdout or "").strip().splitlines()
        last = dims[-1].strip() if dims else ""
        if "x" in last:
            w_str, h_str = last.split("x", 1)
            if w_str.isdigit() and h_str.isdigit():
                return int(w_str), int(h_str)
        return 0, 0

    try:
        from PIL import ImageGrab

        img = ImageGrab.grab(all_screens=(monitor_index < 0))
        img.save(target, format="PNG")
        return int(img.width), int(img.height)
    except Exception as exc:
        raise RuntimeError(f"현재 OS({sys.platform})에서는 데스크톱 캡쳐가 지원되지 않거나 실패했습니다: {exc}") from exc


def _build_screenshot_payload(target: Path, capture_mode: str, width: int = 0, height: int = 0) -> dict[str, Any]:
    image_url = f"/api/v1/workspace/screenshots/{target.name}"
    return {
        "ok": True,
        "capture_mode": capture_mode,
        "filename": target.name,
        "saved_path": str(target),
        "image_url": image_url,
        "markdown_image": f"![{target.name}]({image_url})",
        "width": width,
        "height": height,
        "size_bytes": target.stat().st_size if target.exists() else 0,
    }


async def _collect_interactive_elements(page: Any, limit: int = 30) -> list[dict[str, str]]:
    js = """(maxItems) => {
      const nodes = Array.from(document.querySelectorAll('a, button, input, textarea, select, [role="button"]'));
      const out = [];
      for (const el of nodes) {
        if (out.length >= maxItems) break;
        const rect = el.getBoundingClientRect();
        if (rect.width === 0 || rect.height === 0) continue;
        const tag = el.tagName.toLowerCase();
        const id = el.id ? '#' + el.id : '';
        const text = (el.innerText || el.value || el.getAttribute('placeholder') || el.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ').slice(0, 50);
        out.push({ tag, selector: id || (el.name ? `${tag}[name="${el.name}"]` : tag), text });
      }
      return out;
    }"""
    try:
        return await page.evaluate(js, limit)
    except Exception:
        return []


def _elements_to_markdown(url: str, title: str, elements: list[dict[str, str]], errors: list[str]) -> str:
    lines = [
        f"### QA 페이지 오픈 결과: {title or '(제목 없음)'}",
        "",
        "| 항목 | 내용 |",
        "|---|---|",
        f"| 최종 URL | `{url}` |",
        f"| 브라우저 | Chrome/Edge ({'Headless' if _SESSION.headless else 'Headed 화면 표시'}) |",
        f"| 콘솔/페이지 에러 수 | {len(errors)}건 |",
    ]
    if elements:
        lines.extend(
            [
                "",
                "| 태그 | 셀렉터 | 텍스트/라벨 |",
                "|---|---|---|",
                *[
                    f"| `{e['tag']}` | `{e['selector']}` | {e['text'] or '-'} |"
                    for e in elements[:20]
                ],
            ]
        )
    if errors:
        lines.extend(["", "**감지된 에러:**", *[f"- `{err}`" for err in errors[:10]]])
    return "\n".join(lines)


@mcp.tool()
async def qa_open_page(url: str, headless: bool = False) -> dict[str, Any]:
    """지정한 URL을 Chrome 브라우저로 열고 제목, 주요 버튼/입력 요소, 콘솔 에러 및 markdown_table을 반환한다."""
    if not url.startswith(("http://", "https://")):
        raise ValueError("URL은 http:// 또는 https:// 로 시작해야 합니다.")
    page = await _SESSION.ensure_page(headless=headless)
    _SESSION.clear_errors()
    resp = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
    await page.wait_for_timeout(400)
    title = await page.title()
    final_url = page.url
    status = resp.status if resp is not None else None
    elements = await _collect_interactive_elements(page, limit=30)
    errors = [*_SESSION.console_errors, *_SESSION.page_errors]
    return {
        "status_code": status,
        "title": title,
        "url": final_url,
        "browser_channel": _SESSION.channel,
        "headless": _SESSION.headless,
        "elements": elements,
        "console_errors": list(_SESSION.console_errors),
        "page_errors": list(_SESSION.page_errors),
        "markdown_table": _elements_to_markdown(final_url, title, elements, errors),
    }


@mcp.tool()
async def qa_click(
    selector: str = "",
    text: str = "",
    x: int | None = None,
    y: int | None = None,
) -> dict[str, Any]:
    """CSS 셀렉터, 화면 텍스트(버튼/링크), 또는 마우스 좌표(x, y)로 클릭 동작을 수행한다."""
    if _SESSION.page is None or _SESSION.page.is_closed():
        raise RuntimeError("먼저 qa_open_page 도구로 테스트할 페이지를 열어주세요.")
    page = _SESSION.page
    if selector:
        await page.locator(selector).first.click(timeout=10000)
        target = f"selector:{selector}"
    elif text:
        await page.get_by_text(text, exact=False).first.click(timeout=10000)
        target = f"text:{text}"
    elif x is not None and y is not None:
        await page.mouse.click(x, y)
        target = f"mouse:({x}, {y})"
    else:
        raise ValueError("selector, text, 또는 (x, y) 좌표 중 하나를 지정해야 합니다.")

    await page.wait_for_timeout(300)
    return {
        "ok": True,
        "clicked": target,
        "url": page.url,
        "console_errors": list(_SESSION.console_errors),
    }


@mcp.tool()
async def qa_type_and_keys(
    text: str = "",
    selector: str = "",
    key: str = "",
    clear_first: bool = True,
) -> dict[str, Any]:
    """입력창에 텍스트를 타이핑하거나 Enter/Tab/Escape/Control+A 같은 키보드 키를 입력한다."""
    if _SESSION.page is None or _SESSION.page.is_closed():
        raise RuntimeError("먼저 qa_open_page 도구로 테스트할 페이지를 열어주세요.")
    page = _SESSION.page
    if selector:
        loc = page.locator(selector).first
        await loc.click(timeout=10000)
        if clear_first and text:
            await loc.fill(text, timeout=10000)
        elif text:
            await loc.type(text, delay=25)
    elif text:
        await page.keyboard.type(text, delay=25)

    if key:
        await page.keyboard.press(key)

    await page.wait_for_timeout(200)
    return {
        "ok": True,
        "selector": selector or "(focused)",
        "typed_length": len(text),
        "key_pressed": key or None,
    }


@mcp.tool()
async def qa_mouse_action(
    action: str = "move",
    x: int = 0,
    y: int = 0,
    delta_y: int = 300,
) -> dict[str, Any]:
    """마우스 이동(move), 클릭(click), 더블클릭(dblclick), 우클릭(right_click), 휠 스크롤(wheel)을 수행한다."""
    if _SESSION.page is None or _SESSION.page.is_closed():
        raise RuntimeError("먼저 qa_open_page 도구로 테스트할 페이지를 열어주세요.")
    page = _SESSION.page
    act = action.lower().strip()
    if act == "move":
        await page.mouse.move(x, y)
    elif act == "click":
        await page.mouse.click(x, y)
    elif act == "dblclick":
        await page.mouse.dblclick(x, y)
    elif act == "right_click":
        await page.mouse.click(x, y, button="right")
    elif act == "wheel":
        await page.mouse.wheel(0, delta_y)
    else:
        raise ValueError("action은 move, click, dblclick, right_click, wheel 중 하나여야 합니다.")

    await page.wait_for_timeout(150)
    return {"ok": True, "action": act, "x": x, "y": y, "delta_y": delta_y}


async def _detect_local_app_url() -> str:
    env_url = (os.environ.get("NEXUS_APP_URL") or "").strip()
    if env_url.startswith(("http://", "https://")):
        return env_url
    try:
        import httpx

        async with httpx.AsyncClient(timeout=1.0) as client:
            for candidate in ("http://127.0.0.1:8001", "http://127.0.0.1:8000"):
                try:
                    resp = await client.get(candidate)
                    if resp.status_code < 500:
                        return candidate
                except Exception:
                    continue
    except Exception:
        pass
    return "about:blank"


@mcp.tool()
async def capture_desktop_screen(filename: str = "", monitor_index: int = 0, fallback_url: str = "") -> dict[str, Any]:
    """현재 Windows/데스크톱 전체 화면을 캡쳐해 WORKSPACE_ROOT/qa_screenshots/ 폴더에 PNG로 저장하고 image_url과 markdown_image를 반환한다.

    monitor_index: 0=주 모니터(기본), 1 이상=보조 모니터 인덱스, -1=전체 가상 화면(멀티 모니터 통합)
    비대화형/백그라운드 세션에서 OS 화면 핸들 접근이 거부되면 자동으로 활성 브라우저 화면(fallback_url 또는 로컬 앱)을 캡쳐한다.
    """
    fname = filename.strip() or f"screen_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
    target = _safe_screenshot_path(fname)
    try:
        width, height = await asyncio.to_thread(_capture_desktop_screen_sync, target, monitor_index)
        return _build_screenshot_payload(target, capture_mode="desktop_screen", width=width, height=height)
    except Exception as desktop_exc:
        note = (
            "백그라운드(비대화형) 세션에서는 OS 데스크톱 핸들에 접근할 수 없어 활성 웹 화면을 자동 캡쳐했습니다. "
            "전체 PC 모니터 캡쳐가 필요하면 사용자 터미널에서 직접 서버를 실행하세요."
        )
        if _SESSION.page is not None and not _SESSION.page.is_closed():
            await _SESSION.page.screenshot(path=str(target), full_page=False)
            payload = _build_screenshot_payload(target, capture_mode="browser_page")
            payload["captured_url"] = getattr(_SESSION.page, "url", "")
            payload["desktop_error"] = str(desktop_exc)[:240]
            payload["note"] = note
            return payload

        url = fallback_url.strip() or await _detect_local_app_url()
        page = await _SESSION.ensure_page(headless=True)
        if url.startswith(("http://", "https://")):
            await page.goto(url, wait_until="domcontentloaded", timeout=20000)
            await page.wait_for_timeout(500)
        await page.screenshot(path=str(target), full_page=False)
        payload = _build_screenshot_payload(target, capture_mode="browser_fallback", width=1280, height=800)
        payload["captured_url"] = url
        payload["desktop_error"] = str(desktop_exc)[:240]
        payload["note"] = note
        return payload


@mcp.tool()
async def qa_take_screenshot(filename: str = "qa_capture.png", full_page: bool = False, url: str = "") -> dict[str, Any]:
    """현재 브라우저 화면 스크린샷을 저장한다. url 지정 시 해당 URL을 먼저 열고, 열린 브라우저가 없으면 자동으로 현재 데스크톱 화면을 캡쳐한다."""
    if url and url.startswith(("http://", "https://")):
        page = await _SESSION.ensure_page(headless=False)
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(400)
    if _SESSION.page is None or _SESSION.page.is_closed():
        return await capture_desktop_screen(filename=filename, monitor_index=0)
    target = _safe_screenshot_path(filename)
    await _SESSION.page.screenshot(path=str(target), full_page=full_page)
    return _build_screenshot_payload(target, capture_mode="browser_page")


@mcp.tool()
async def qa_run_scenario(url: str, steps: list[dict[str, Any]], headless: bool = False) -> dict[str, Any]:
    """지정 URL에서 마우스·키보드·검증 스텝 리스트를 순차 실행하고 PASS/FAIL QA 결과 표(markdown_table)를 반환한다.

    지원 step.action: click, fill, press, wait, assert_text, screenshot
    예: [{"action": "fill", "selector": "#chatInput", "text": "안녕"}, {"action": "press", "key": "Enter"}, {"action": "assert_text", "text": "NexusAgent"}]
    """
    if not url.startswith(("http://", "https://")):
        raise ValueError("URL은 http:// 또는 https:// 로 시작해야 합니다.")
    page = await _SESSION.ensure_page(headless=headless)
    _SESSION.clear_errors()
    await page.goto(url, wait_until="domcontentloaded", timeout=30000)
    await page.wait_for_timeout(300)

    results: list[dict[str, Any]] = []
    passed = 0
    for idx, step in enumerate(steps, start=1):
        act = str(step.get("action", "")).lower().strip()
        try:
            if act == "click":
                if step.get("selector"):
                    await page.locator(str(step["selector"])).first.click(timeout=10000)
                    detail = str(step["selector"])
                else:
                    await page.get_by_text(str(step.get("text", "")), exact=False).first.click(timeout=10000)
                    detail = str(step.get("text", ""))
            elif act == "fill":
                await page.locator(str(step["selector"])).first.fill(str(step.get("text", "")), timeout=10000)
                detail = f"{step['selector']} <- {str(step.get('text', ''))[:30]}"
            elif act == "press":
                await page.keyboard.press(str(step.get("key", "Enter")))
                detail = f"key:{step.get('key', 'Enter')}"
            elif act == "wait":
                ms = int(step.get("ms", 1000))
                await page.wait_for_timeout(ms)
                detail = f"{ms}ms 대기"
            elif act == "assert_text":
                expected = str(step.get("text", ""))
                body_text = await page.inner_text("body")
                if expected not in body_text:
                    raise AssertionError(f"화면에 '{expected}' 텍스트가 없습니다.")
                detail = f"'{expected}' 확인"
            elif act == "screenshot":
                fname = str(step.get("filename", f"step_{idx}.png"))
                target = _safe_screenshot_path(fname)
                await page.screenshot(path=str(target), full_page=bool(step.get("full_page", False)))
                detail = target.name
            else:
                raise ValueError(f"지원하지 않는 action: {act}")
            passed += 1
            results.append({"step": idx, "action": act, "status": "PASS", "detail": detail})
        except Exception as exc:
            results.append({"step": idx, "action": act, "status": "FAIL", "detail": str(exc)[:160]})

    total = len(results)
    errors = [*_SESSION.console_errors, *_SESSION.page_errors]
    md = [
        f"### 웹 QA 자동 테스트 결과 ({passed}/{total} PASS)",
        "",
        "| # | 동작 | 결과 | 상세 |",
        "|---|---|---|---|",
        *[f"| {r['step']} | `{r['action']}` | **{r['status']}** | {r['detail']} |" for r in results],
    ]
    if errors:
        md.extend(["", "**감지된 콘솔/페이지 에러:**", *[f"- `{e}`" for e in errors[:10]]])

    return {
        "url": page.url,
        "passed": passed,
        "total": total,
        "results": results,
        "console_errors": list(_SESSION.console_errors),
        "page_errors": list(_SESSION.page_errors),
        "markdown_table": "\n".join(md),
    }


@mcp.tool()
async def qa_close_browser() -> dict[str, Any]:
    """열려 있는 QA 테스트용 브라우저 창을 종료한다."""
    await _SESSION.close()
    return {"ok": True, "message": "QA 브라우저를 종료했습니다."}


@mcp.prompt()
def qa_test_site(url: str = "http://127.0.0.1:8000") -> str:
    """개발 중인 웹 사이트를 Chrome 화면으로 열어 QA 테스트하는 프롬프트."""
    return (
        f"web_qa_playwright__qa_open_page 도구로 '{url}' 페이지를 열고(headless=False), "
        "화면 요소와 콘솔 에러를 점검한 뒤 주요 버튼/입력창을 테스트하고 결과를 마크다운 표로 보고해 주세요."
    )


if __name__ == "__main__":
    mcp.run()
