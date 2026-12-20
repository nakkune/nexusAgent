from __future__ import annotations

import importlib
import sqlite3
from pathlib import Path

import pytest
from fastmcp import Client


async def test_workspace_fs_and_traversal_block(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path))
    import mcp_servers.workspace_fs as ws_mod
    importlib.reload(ws_mod)

    async with Client(ws_mod.mcp) as client:
        info_res = await client.call_tool("get_workspace_info", {})
        assert info_res.data["exists"] is True
        assert info_res.data["workspace_root"] == str(tmp_path.resolve())
        res = await client.call_tool("write_file", {"rel_path": "sub/note.txt", "content": "hello mcp"})
        assert "Successfully wrote" in str(res.data)
        read_res = await client.call_tool("read_file", {"rel_path": "sub/note.txt"})
        assert "hello mcp" in str(read_res.data)
        search_res = await client.call_tool("search_text", {"query": "hello"})
        assert len(search_res.data) == 1

        with pytest.raises(Exception):
            await client.call_tool("read_file", {"rel_path": "../../etc/passwd"})


async def test_web_tools_ssrf_block():
    import mcp_servers.web_tools as web_mod

    with pytest.raises(ValueError, match="SSRF"):
        web_mod.validate_public_url("http://127.0.0.1:8000/secret")
    with pytest.raises(ValueError, match="SSRF"):
        web_mod.validate_public_url("http://169.254.169.254/latest/meta-data/")


async def test_local_sqlite_utils(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path))
    db_file = tmp_path / "sample.db"
    with sqlite3.connect(db_file) as conn:
        conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute("INSERT INTO items (name) VALUES ('alpha'), ('beta')")
        conn.commit()

    import mcp_servers.local_sqlite_utils as sql_mod
    importlib.reload(sql_mod)

    async with Client(sql_mod.mcp) as client:
        q = await client.call_tool("query_sqlite_readonly", {"db_rel_path": "sample.db", "sql": "SELECT * FROM items"})
        assert q.data["row_count"] == 2
        h = await client.call_tool("compute_hash", {"text": "abc", "algorithm": "sha256"})
        assert len(h.data["digest"]) == 64


async def test_weather_tools_osan(monkeypatch):
    import httpx
    import mcp_servers.weather_tools as weather_mod

    sample_payload = {
        "timezone": "Asia/Seoul",
        "current": {
            "time": "2026-12-20T14:00",
            "temperature_2m": 3.5,
            "apparent_temperature": 0.8,
            "relative_humidity_2m": 45,
            "precipitation": 0.0,
            "weather_code": 1,
            "wind_speed_10m": 8.2,
        },
        "hourly": {
            "time": ["2026-12-20T09:00", "2026-12-20T12:00", "2026-12-20T15:00"],
            "temperature_2m": [0.1, 2.8, 3.9],
            "precipitation_probability": [0, 10, 5],
            "weather_code": [0, 1, 2],
        },
        "daily": {
            "time": ["2026-12-20"],
            "weather_code": [1],
            "temperature_2m_min": [-3.0],
            "temperature_2m_max": [4.5],
            "precipitation_probability_max": [10],
            "precipitation_sum": [0.0],
        },
    }

    class _FakeResp:
        def __init__(self, payload=None, text=""):
            self._payload = payload
            self.text = text

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    fake_ddg_html = (
        '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.weather.go.kr%2Fw%2Findex.do">'
        '기상청 날씨누리 - 오산시 예보</a>'
        '<a class="result__snippet">오늘 오산시 기온과 강수확률 정보</a>'
    )

    async def _fake_get(self, url, params=None, **kwargs):
        if "duckduckgo.com" in str(url):
            return _FakeResp(text=fake_ddg_html)
        return _FakeResp(payload=sample_payload)

    monkeypatch.setattr(httpx.AsyncClient, "get", _fake_get)

    async with Client(weather_mod.mcp) as client:
        res = await client.call_tool("get_today_weather", {"city": "오산시"})
        assert res.data["location"] == "대한민국 경기도 오산시"
        assert res.data["current"]["condition"] == "대체로 맑음"
        assert res.data["current"]["temperature_c"] == 3.5
        assert res.data["today"]["temp_max_c"] == 4.5
        assert len(res.data["hourly_summary"]) == 3
        assert len(res.data["weather_sites"]) >= 3
        assert "| 현재 날씨 |" in res.data["markdown_table"]
        assert "| 시간 | 날씨 | 기온 | 강수확률 |" in res.data["markdown_table"]

        sites = await client.call_tool("search_weather_sites", {"city": "오산시", "max_results": 5})
        assert sites.data["query"] == "오산시 오늘 날씨"
        assert sites.data["web_search_results"][0]["url"] == "https://www.weather.go.kr/w/index.do"
        assert len(sites.data["recommended_sites"]) >= 3
        assert "| 구분 | 사이트 | 링크 | 설명 |" in sites.data["markdown_table"]

        cities = await client.call_tool("list_korean_cities", {})
        assert cities.data["total_cities"] >= 80
        assert "부산" in cities.data["regions"]["경남"]
        assert "오산" in cities.data["regions"]["경기"]

        busan = await client.call_tool("get_today_weather", {"city": "부산광역시"})
        assert busan.data["location"] == "대한민국 부산광역시"

        gg_gwangju = await client.call_tool("get_today_weather", {"city": "경기도 광주"})
        assert gg_gwangju.data["location"] == "대한민국 경기도 광주시"

        seogwipo = await client.call_tool("get_today_weather", {"city": "서귀포시"})
        assert seogwipo.data["location"] == "대한민국 제주특별자치도 서귀포시"

        gangneung = await client.call_tool("get_today_weather", {"city": "강원특별자치도 강릉시"})
        assert gangneung.data["location"] == "대한민국 강원특별자치도 강릉시"


async def test_web_qa_playwright_tools_listed():
    import mcp_servers.web_qa_playwright as qa_mod

    with pytest.raises(ValueError, match="허용되지 않는"):
        qa_mod._safe_screenshot_path("../escape.png")

    async with Client(qa_mod.mcp) as client:
        tool_names = {t.name for t in await client.list_tools()}
        expected = {
            "qa_open_page",
            "qa_click",
            "qa_type_and_keys",
            "qa_mouse_action",
            "qa_take_screenshot",
            "qa_run_scenario",
            "qa_close_browser",
        }
        assert expected.issubset(tool_names)
