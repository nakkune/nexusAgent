from __future__ import annotations

import re
from html import unescape
from typing import Any
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

import httpx
from fastmcp import FastMCP

mcp = FastMCP(
    name="weather_tools",
    instructions=(
        "대한민국 전국 주요 도시(서울·부산·대구·인천·광주·대전·울산·세종·오산·수원·제주 등 95곳) 및 "
        "해외 도시의 오늘 날씨·주간 예보·날씨 사이트를 조회하는 도구 모음 (Open-Meteo, API 키 불필요). "
        "사용자에게 답변할 때는 반환된 markdown_table을 그대로 활용해 반드시 마크다운 표 형태로 보여주세요."
    ),
)

# 대한민국 주요 도시 좌표 테이블: key -> (공식 지명, 권역, 위도, 경도)
_KOREA_CITIES: dict[str, tuple[str, str, float, float]] = {
    # 특별시 · 광역시 · 특별자치시
    "서울": ("대한민국 서울특별시", "수도권", 37.5665, 126.9780),
    "부산": ("대한민국 부산광역시", "경남", 35.1796, 129.0756),
    "대구": ("대한민국 대구광역시", "경북", 35.8714, 128.6014),
    "인천": ("대한민국 인천광역시", "수도권", 37.4563, 126.7052),
    "광주": ("대한민국 광주광역시", "전남", 35.1595, 126.8526),
    "대전": ("대한민국 대전광역시", "충남", 36.3504, 127.3845),
    "울산": ("대한민국 울산광역시", "경남", 35.5384, 129.3114),
    "세종": ("대한민국 세종특별자치시", "충남", 36.4800, 127.2890),
    # 경기도 (주요 시·군 및 대표 생활권)
    "수원": ("대한민국 경기도 수원시", "경기", 37.2636, 127.0286),
    "성남": ("대한민국 경기도 성남시", "경기", 37.4201, 127.1262),
    "분당": ("대한민국 경기도 성남시 분당구", "경기", 37.3827, 127.1189),
    "용인": ("대한민국 경기도 용인시", "경기", 37.2411, 127.1776),
    "고양": ("대한민국 경기도 고양시", "경기", 37.6584, 126.8320),
    "일산": ("대한민국 경기도 고양시 일산", "경기", 37.6580, 126.7700),
    "화성": ("대한민국 경기도 화성시", "경기", 37.1995, 126.8312),
    "동탄": ("대한민국 경기도 화성시 동탄", "경기", 37.2007, 127.0749),
    "부천": ("대한민국 경기도 부천시", "경기", 37.5034, 126.7660),
    "남양주": ("대한민국 경기도 남양주시", "경기", 37.6360, 127.2165),
    "안산": ("대한민국 경기도 안산시", "경기", 37.3219, 126.8309),
    "평택": ("대한민국 경기도 평택시", "경기", 36.9921, 127.1129),
    "안양": ("대한민국 경기도 안양시", "경기", 37.3943, 126.9568),
    "시흥": ("대한민국 경기도 시흥시", "경기", 37.3800, 126.8029),
    "파주": ("대한민국 경기도 파주시", "경기", 37.7599, 126.7802),
    "김포": ("대한민국 경기도 김포시", "경기", 37.6152, 126.7156),
    "의정부": ("대한민국 경기도 의정부시", "경기", 37.7381, 127.0337),
    "경기광주": ("대한민국 경기도 광주시", "경기", 37.4294, 127.2551),
    "하남": ("대한민국 경기도 하남시", "경기", 37.5393, 127.2149),
    "광명": ("대한민국 경기도 광명시", "경기", 37.4786, 126.8644),
    "군포": ("대한민국 경기도 군포시", "경기", 37.3617, 126.9352),
    "오산": ("대한민국 경기도 오산시", "경기", 37.1498, 127.0772),
    "이천": ("대한민국 경기도 이천시", "경기", 37.2720, 127.4350),
    "안성": ("대한민국 경기도 안성시", "경기", 37.0079, 127.2797),
    "구리": ("대한민국 경기도 구리시", "경기", 37.5943, 127.1296),
    "의왕": ("대한민국 경기도 의왕시", "경기", 37.3449, 126.9683),
    "포천": ("대한민국 경기도 포천시", "경기", 37.8949, 127.2003),
    "양주": ("대한민국 경기도 양주시", "경기", 37.7853, 127.0458),
    "여주": ("대한민국 경기도 여주시", "경기", 37.2983, 127.6373),
    "과천": ("대한민국 경기도 과천시", "경기", 37.4292, 126.9877),
    "가평": ("대한민국 경기도 가평군", "경기", 37.8315, 127.5095),
    "양평": ("대한민국 경기도 양평군", "경기", 37.4917, 127.4876),
    # 강원특별자치도
    "춘천": ("대한민국 강원특별자치도 춘천시", "강원", 37.8813, 127.7298),
    "원주": ("대한민국 강원특별자치도 원주시", "강원", 37.3422, 127.9202),
    "강릉": ("대한민국 강원특별자치도 강릉시", "강원", 37.7519, 128.8761),
    "동해": ("대한민국 강원특별자치도 동해시", "강원", 37.5247, 129.1143),
    "속초": ("대한민국 강원특별자치도 속초시", "강원", 38.2070, 128.5918),
    "삼척": ("대한민국 강원특별자치도 삼척시", "강원", 37.4499, 129.1653),
    "태백": ("대한민국 강원특별자치도 태백시", "강원", 37.1641, 128.9856),
    "평창": ("대한민국 강원특별자치도 평창군", "강원", 37.3708, 128.3900),
    # 충청북도
    "청주": ("대한민국 충청북도 청주시", "충북", 36.6424, 127.4890),
    "충주": ("대한민국 충청북도 충주시", "충북", 36.9910, 127.9259),
    "제천": ("대한민국 충청북도 제천시", "충북", 37.1326, 128.1910),
    "음성": ("대한민국 충청북도 음성군", "충북", 36.9403, 127.6905),
    "진천": ("대한민국 충청북도 진천군", "충북", 36.8554, 127.4355),
    # 충청남도
    "천안": ("대한민국 충청남도 천안시", "충남", 36.8151, 127.1139),
    "아산": ("대한민국 충청남도 아산시", "충남", 36.7898, 127.0018),
    "서산": ("대한민국 충청남도 서산시", "충남", 36.7845, 126.4503),
    "당진": ("대한민국 충청남도 당진시", "충남", 36.8899, 126.6459),
    "공주": ("대한민국 충청남도 공주시", "충남", 36.4465, 127.1190),
    "보령": ("대한민국 충청남도 보령시", "충남", 36.3335, 126.6129),
    "논산": ("대한민국 충청남도 논산시", "충남", 36.1872, 127.0987),
    "홍성": ("대한민국 충청남도 홍성군", "충남", 36.6013, 126.6608),
    # 전북특별자치도
    "전주": ("대한민국 전북특별자치도 전주시", "전북", 35.8242, 127.1480),
    "익산": ("대한민국 전북특별자치도 익산시", "전북", 35.9483, 126.9576),
    "군산": ("대한민국 전북특별자치도 군산시", "전북", 35.9677, 126.7366),
    "정읍": ("대한민국 전북특별자치도 정읍시", "전북", 35.5699, 126.8560),
    "남원": ("대한민국 전북특별자치도 남원시", "전북", 35.4164, 127.3904),
    "김제": ("대한민국 전북특별자치도 김제시", "전북", 35.8036, 126.8807),
    # 전라남도
    "목포": ("대한민국 전라남도 목포시", "전남", 34.8118, 126.3922),
    "여수": ("대한민국 전라남도 여수시", "전남", 34.7604, 127.6622),
    "순천": ("대한민국 전라남도 순천시", "전남", 34.9507, 127.4872),
    "광양": ("대한민국 전라남도 광양시", "전남", 34.9407, 127.6959),
    "나주": ("대한민국 전라남도 나주시", "전남", 35.0158, 126.7108),
    "담양": ("대한민국 전라남도 담양군", "전남", 35.3212, 126.9882),
    "해남": ("대한민국 전라남도 해남군", "전남", 34.5735, 126.5993),
    # 경상북도
    "포항": ("대한민국 경상북도 포항시", "경북", 36.0190, 129.3435),
    "구미": ("대한민국 경상북도 구미시", "경북", 36.1195, 128.3446),
    "경산": ("대한민국 경상북도 경산시", "경북", 35.8251, 128.7413),
    "경주": ("대한민국 경상북도 경주시", "경북", 35.8562, 129.2247),
    "안동": ("대한민국 경상북도 안동시", "경북", 36.5684, 128.7294),
    "김천": ("대한민국 경상북도 김천시", "경북", 36.1398, 128.1136),
    "영주": ("대한민국 경상북도 영주시", "경북", 36.8057, 128.6242),
    "상주": ("대한민국 경상북도 상주시", "경북", 36.4109, 128.1591),
    "문경": ("대한민국 경상북도 문경시", "경북", 36.5865, 128.1868),
    "울릉도": ("대한민국 경상북도 울릉군", "경북", 37.4844, 130.9057),
    # 경상남도
    "창원": ("대한민국 경상남도 창원시", "경남", 35.2279, 128.6811),
    "김해": ("대한민국 경상남도 김해시", "경남", 35.2285, 128.8894),
    "양산": ("대한민국 경상남도 양산시", "경남", 35.3350, 129.0372),
    "진주": ("대한민국 경상남도 진주시", "경남", 35.1800, 128.1076),
    "거제": ("대한민국 경상남도 거제시", "경남", 34.8806, 128.6211),
    "통영": ("대한민국 경상남도 통영시", "경남", 34.8544, 128.4332),
    "사천": ("대한민국 경상남도 사천시", "경남", 35.0038, 128.0642),
    "밀양": ("대한민국 경상남도 밀양시", "경남", 35.5038, 128.7466),
    "남해": ("대한민국 경상남도 남해군", "경남", 34.8377, 127.8924),
    # 제주특별자치도
    "제주": ("대한민국 제주특별자치도 제주시", "제주", 33.4996, 126.5312),
    "서귀포": ("대한민국 제주특별자치도 서귀포시", "제주", 33.2541, 126.5601),
}

_ENGLISH_ALIASES: dict[str, str] = {
    "seoul": "서울",
    "busan": "부산",
    "pusan": "부산",
    "daegu": "대구",
    "incheon": "인천",
    "gwangju": "광주",
    "daejeon": "대전",
    "ulsan": "울산",
    "sejong": "세종",
    "suwon": "수원",
    "seongnam": "성남",
    "bundang": "분당",
    "yongin": "용인",
    "goyang": "고양",
    "ilsan": "일산",
    "hwaseong": "화성",
    "dongtan": "동탄",
    "bucheon": "부천",
    "namyangju": "남양주",
    "ansan": "안산",
    "pyeongtaek": "평택",
    "anyang": "안양",
    "siheung": "시흥",
    "paju": "파주",
    "gimpo": "김포",
    "uijeongbu": "의정부",
    "hanam": "하남",
    "gwangmyeong": "광명",
    "gunpo": "군포",
    "osan": "오산",
    "icheon": "이천",
    "anseong": "안성",
    "guri": "구리",
    "uiwang": "의왕",
    "pocheon": "포천",
    "yangju": "양주",
    "yeoju": "여주",
    "gwacheon": "과천",
    "gapyeong": "가평",
    "yangpyeong": "양평",
    "chuncheon": "춘천",
    "wonju": "원주",
    "gangneung": "강릉",
    "donghae": "동해",
    "sokcho": "속초",
    "samcheok": "삼척",
    "taebaek": "태백",
    "pyeongchang": "평창",
    "cheongju": "청주",
    "chungju": "충주",
    "jecheon": "제천",
    "cheonan": "천안",
    "asan": "아산",
    "seosan": "서산",
    "dangjin": "당진",
    "gongju": "공주",
    "boryeong": "보령",
    "nonsan": "논산",
    "hongseong": "홍성",
    "jeonju": "전주",
    "iksan": "익산",
    "gunsan": "군산",
    "jeongeup": "정읍",
    "namwon": "남원",
    "gimje": "김제",
    "mokpo": "목포",
    "yeosu": "여수",
    "suncheon": "순천",
    "gwangyang": "광양",
    "naju": "나주",
    "damyang": "담양",
    "haenam": "해남",
    "pohang": "포항",
    "gumi": "구미",
    "gyeongsan": "경산",
    "gyeongju": "경주",
    "andong": "안동",
    "gimcheon": "김천",
    "yeongju": "영주",
    "sangju": "상주",
    "mungyeong": "문경",
    "ulleungdo": "울릉도",
    "ulleung": "울릉도",
    "changwon": "창원",
    "gimhae": "김해",
    "yangsan": "양산",
    "jinju": "진주",
    "geoje": "거제",
    "tongyeong": "통영",
    "sacheon": "사천",
    "miryang": "밀양",
    "namhae": "남해",
    "jeju": "제주",
    "seogwipo": "서귀포",
}

_PROVINCE_PREFIX_RE = re.compile(
    r"^(대한민국|한국|서울특별시|부산광역시|대구광역시|인천광역시|광주광역시|대전광역시|울산광역시|"
    r"세종특별자치시|경기도|경기|강원특별자치도|강원도|강원|충청북도|충북|충청남도|충남|"
    r"전북특별자치도|전라북도|전북|전라남도|전남|경상북도|경북|경상남도|경남|"
    r"제주특별자치도|제주도)\s+"
)
_ADMIN_SUFFIX_RE = re.compile(r"(특별자치시|특별자치도|특별시|광역시|시|군|도)$")

_WMO_CODE_KR: dict[int, str] = {
    0: "맑음",
    1: "대체로 맑음",
    2: "구름 조금",
    3: "흐림",
    45: "안개",
    48: "짙은 안개(서리 안개)",
    51: "약한 이슬비",
    53: "이슬비",
    55: "강한 이슬비",
    56: "약한 어는 이슬비",
    57: "강한 어는 이슬비",
    61: "약한 비",
    63: "비",
    65: "강한 비",
    66: "약한 어는 비",
    67: "강한 어는 비",
    71: "약한 눈",
    73: "눈",
    75: "강한 눈",
    77: "싸락눈",
    80: "약한 소나기",
    81: "소나기",
    82: "강한 소나기",
    85: "약한 눈보라",
    86: "강한 눈보라",
    95: "뇌우",
    96: "약한 우박 동반 뇌우",
    99: "강한 우박 동반 뇌우",
}


def _describe_wmo(code: int | None) -> str:
    if code is None:
        return "알 수 없음"
    return _WMO_CODE_KR.get(int(code), f"날씨 코드 {code}")


def _lookup_korea_city(city: str) -> tuple[str, float, float] | None:
    raw = (city or "오산시").strip()
    compact = re.sub(r"\s+", " ", raw)
    lowered = compact.lower()

    # 특수 구분: "경기도 광주" / "경기 광주시" -> 광주광역시가 아닌 경기도 광주시
    if ("경기" in compact and "광주" in compact) or lowered.replace(" ", "") == "경기광주":
        name, _, lat, lon = _KOREA_CITIES["경기광주"]
        return name, lat, lon

    # 영문 별칭 우선 검사
    eng_key = re.sub(r"\s*(city|si|gun|do)$", "", lowered).strip()
    if eng_key in _ENGLISH_ALIASES:
        k = _ENGLISH_ALIASES[eng_key]
        name, _, lat, lon = _KOREA_CITIES[k]
        return name, lat, lon

    # 도/광역시 접두어 제거 반복 (예: "대한민국 경기도 오산시" -> "오산시")
    stripped = compact
    for _ in range(3):
        updated = _PROVINCE_PREFIX_RE.sub("", stripped).strip()
        if updated == stripped:
            break
        stripped = updated

    candidates = [
        compact,
        stripped,
        _ADMIN_SUFFIX_RE.sub("", stripped).strip(),
        compact.replace(" ", ""),
        stripped.replace(" ", ""),
        _ADMIN_SUFFIX_RE.sub("", compact).strip(),
    ]
    for cand in candidates:
        if cand in _KOREA_CITIES:
            name, _, lat, lon = _KOREA_CITIES[cand]
            return name, lat, lon
    return None


async def _resolve_city(client: httpx.AsyncClient, city: str) -> tuple[str, float, float]:
    matched = _lookup_korea_city(city)
    if matched is not None:
        return matched

    key = (city or "오산시").strip()
    resp = await client.get(
        "https://geocoding-api.open-meteo.com/v1/search",
        params={"name": key, "count": 1, "language": "ko", "format": "json"},
    )
    resp.raise_for_status()
    results = resp.json().get("results") or []
    if not results:
        raise ValueError(f"도시 '{city}'의 좌표를 찾을 수 없습니다. list_korean_cities 도구로 지원 도시를 확인해 보세요.")
    item = results[0]
    label = " ".join(p for p in [item.get("country"), item.get("admin1"), item.get("name")] if p)
    return label or key, float(item["latitude"]), float(item["longitude"])


def _build_recommended_weather_sites(city: str = "오산시") -> list[dict[str, str]]:
    """도시명이 반영된 주요 날씨 사이트 바로가기 URL 목록을 생성한다."""
    encoded = quote_plus(f"{city} 날씨")
    return [
        {
            "name": "기상청 날씨누리",
            "url": "https://www.weather.go.kr/w/index.do",
            "description": "대한민국 기상청 공식 동네예보 및 기상특보",
        },
        {
            "name": f"네이버 날씨 ({city})",
            "url": f"https://search.naver.com/search.naver?query={encoded}",
            "description": f"{city} 시간별/주간 예보 및 미세먼지 정보",
        },
        {
            "name": f"다음 날씨 ({city})",
            "url": f"https://search.daum.net/search?q={encoded}",
            "description": f"{city} 실시간 기온 및 강수 예보",
        },
        {
            "name": "Windy (바람·강수 레이더)",
            "url": "https://www.windy.com/",
            "description": "실시간 위성·강수·바람 지도",
        },
    ]


def _extract_actual_url(raw_href: str) -> str:
    href = unescape(raw_href.strip())
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
        qs = parse_qs(parsed.query)
        uddg = qs.get("uddg")
        if uddg:
            return unquote(uddg[0])
    return href


def _parse_ddg_html(html: str, max_results: int = 5) -> list[dict[str, str]]:
    """DuckDuckGo HTML 검색 결과에서 제목, 실제 URL, 요약을 추출한다."""
    link_matches = list(
        re.finditer(
            r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
            html,
            flags=re.DOTALL | re.IGNORECASE,
        )
    )
    snippet_matches = list(
        re.finditer(
            r'<(?:a|div)[^>]*class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</(?:a|div)>',
            html,
            flags=re.DOTALL | re.IGNORECASE,
        )
    )

    results: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for i, m in enumerate(link_matches):
        url = _extract_actual_url(m.group(1))
        if not url.startswith(("http://", "https://")) or url in seen_urls:
            continue
        seen_urls.add(url)
        title = unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
        snippet = ""
        if i < len(snippet_matches):
            snippet = unescape(re.sub(r"<[^>]+>", "", snippet_matches[i].group(1))).strip()
        results.append(
            {
                "title": re.sub(r"\s+", " ", title),
                "url": url,
                "snippet": re.sub(r"\s+", " ", snippet)[:220],
            }
        )
        if len(results) >= max_results:
            break
    return results


@mcp.tool()
def list_korean_cities(region: str = "") -> dict[str, Any]:
    """내장 지원되는 대한민국 주요 도시 목록을 권역별로 반환한다 (region 예: 수도권, 경기, 강원, 충북, 충남, 전북, 전남, 경북, 경남, 제주)."""
    filter_region = region.strip()
    by_region: dict[str, list[str]] = {}
    for city_key, (_, reg, _, _) in _KOREA_CITIES.items():
        if filter_region and filter_region not in reg:
            continue
        by_region.setdefault(reg, []).append(city_key)

    total = sum(len(v) for v in by_region.values())
    return {
        "region_filter": filter_region or "전체",
        "total_cities": total,
        "regions": by_region,
        "note": "목록 외 소도시나 해외 도시도 Open-Meteo 지오코딩을 통해 조회할 수 있습니다.",
    }


@mcp.tool()
async def get_today_weather(city: str = "오산시") -> dict[str, Any]:
    """대한민국 주요 도시(95곳) 또는 해외 도시의 오늘 날씨를 조회하고 markdown_table을 함께 반환한다. 답변 시 표 형태로 표시하세요."""
    async with httpx.AsyncClient(timeout=httpx.Timeout(12.0)) as client:
        location_name, lat, lon = await _resolve_city(client, city)
        resp = await client.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lat,
                "longitude": lon,
                "current": "temperature_2m,relative_humidity_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m",
                "hourly": "temperature_2m,precipitation_probability,weather_code",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum",
                "timezone": "Asia/Seoul",
                "forecast_days": 1,
            },
        )
        resp.raise_for_status()
        data = resp.json()

    current = data.get("current") or {}
    daily = data.get("daily") or {}
    hourly = data.get("hourly") or {}

    target_hours = {"09:00", "12:00", "15:00", "18:00", "21:00"}
    hourly_summary: list[dict[str, Any]] = []
    times = hourly.get("time") or []
    temps = hourly.get("temperature_2m") or []
    probs = hourly.get("precipitation_probability") or []
    codes = hourly.get("weather_code") or []
    for i, t_str in enumerate(times):
        hhmm = t_str.split("T")[-1][:5]
        if hhmm in target_hours:
            hourly_summary.append(
                {
                    "time": hhmm,
                    "temperature_c": temps[i] if i < len(temps) else None,
                    "precipitation_probability_pct": probs[i] if i < len(probs) else None,
                    "condition": _describe_wmo(codes[i] if i < len(codes) else None),
                }
            )

    sites = _build_recommended_weather_sites(city)
    cur_data = {
        "condition": _describe_wmo(current.get("weather_code")),
        "temperature_c": current.get("temperature_2m"),
        "apparent_temperature_c": current.get("apparent_temperature"),
        "humidity_pct": current.get("relative_humidity_2m"),
        "precipitation_mm": current.get("precipitation"),
        "wind_speed_kmh": current.get("wind_speed_10m"),
    }
    today_data = {
        "date": (daily.get("time") or [None])[0],
        "condition": _describe_wmo((daily.get("weather_code") or [None])[0]),
        "temp_min_c": (daily.get("temperature_2m_min") or [None])[0],
        "temp_max_c": (daily.get("temperature_2m_max") or [None])[0],
        "max_precipitation_probability_pct": (daily.get("precipitation_probability_max") or [None])[0],
        "precipitation_sum_mm": (daily.get("precipitation_sum") or [None])[0],
    }

    md_lines = [
        f"### {location_name} 오늘 날씨 ({today_data['date']})",
        "",
        "| 항목 | 내용 |",
        "|---|---|",
        f"| 현재 날씨 | {cur_data['condition']} |",
        f"| 현재 기온 (체감) | {cur_data['temperature_c']}°C ({cur_data['apparent_temperature_c']}°C) |",
        f"| 오늘 최저 / 최고 | {today_data['temp_min_c']}°C / {today_data['temp_max_c']}°C |",
        f"| 습도 | {cur_data['humidity_pct']}% |",
        f"| 풍속 | {cur_data['wind_speed_kmh']} km/h |",
        f"| 최대 강수확률 | {today_data['max_precipitation_probability_pct']}% |",
        f"| 예상 강수량 | {today_data['precipitation_sum_mm']} mm |",
    ]
    if hourly_summary:
        md_lines.extend(
            [
                "",
                "### 시간대별 예보",
                "",
                "| 시간 | 날씨 | 기온 | 강수확률 |",
                "|---|---|---|---|",
                *[
                    f"| {h['time']} | {h['condition']} | {h['temperature_c']}°C | {h['precipitation_probability_pct']}% |"
                    for h in hourly_summary
                ],
            ]
        )
    md_lines.extend(
        [
            "",
            "### 날씨 확인 사이트",
            "",
            "| 사이트 | 링크 | 설명 |",
            "|---|---|---|",
            *[f"| {s['name']} | [{s['name']}]({s['url']}) | {s['description']} |" for s in sites],
        ]
    )

    return {
        "location": location_name,
        "latitude": lat,
        "longitude": lon,
        "timezone": data.get("timezone", "Asia/Seoul"),
        "observed_at": current.get("time"),
        "current": cur_data,
        "today": today_data,
        "hourly_summary": hourly_summary,
        "weather_sites": sites,
        "markdown_table": "\n".join(md_lines),
        "source": "Open-Meteo",
    }


@mcp.tool()
async def search_weather_sites(city: str = "오산시", max_results: int = 5) -> dict[str, Any]:
    """웹에서 해당 도시(한국 주요 도시 및 해외 도시)의 날씨 사이트 URL을 검색하여 반환한다."""
    query = f"{city} 오늘 날씨"
    limit = max(1, min(10, int(max_results)))
    web_results: list[dict[str, str]] = []
    search_error: str | None = None

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(12.0),
            follow_redirects=True,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
                )
            },
        ) as client:
            resp = await client.get(
                "https://html.duckduckgo.com/html/",
                params={"q": query, "kl": "kr-kr"},
            )
            resp.raise_for_status()
            web_results = _parse_ddg_html(resp.text, max_results=limit)
    except Exception as exc:
        search_error = f"{type(exc).__name__}: {exc}"

    rec_sites = _build_recommended_weather_sites(city)
    site_lines = [
        f"### {city} 날씨 사이트 목록",
        "",
        "| 구분 | 사이트 | 링크 | 설명 |",
        "|---|---|---|---|",
    ]
    for r in web_results:
        site_lines.append(f"| 웹 검색 | {r['title']} | [바로가기]({r['url']}) | {r['snippet']} |")
    for s in rec_sites:
        site_lines.append(f"| 추천 | {s['name']} | [바로가기]({s['url']}) | {s['description']} |")

    return {
        "city": city,
        "query": query,
        "web_search_results": web_results,
        "recommended_sites": rec_sites,
        "markdown_table": "\n".join(site_lines),
        "search_error": search_error,
    }


@mcp.tool()
async def get_weekly_weather(city: str = "오산시", days: int = 5) -> dict[str, Any]:
    """대한민국 주요 도시 또는 해외 도시의 향후 1~7일 일별 날씨 예보를 조회한다."""
    forecast_days = max(1, min(7, int(days)))
    async with httpx.AsyncClient(timeout=httpx.Timeout(12.0)) as client:
        location_name, lat, lon = await _resolve_city(client, city)
        resp = await client.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lat,
                "longitude": lon,
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum",
                "timezone": "Asia/Seoul",
                "forecast_days": forecast_days,
            },
        )
        resp.raise_for_status()
        data = resp.json()

    daily = data.get("daily") or {}
    dates = daily.get("time") or []
    codes = daily.get("weather_code") or []
    t_min = daily.get("temperature_2m_min") or []
    t_max = daily.get("temperature_2m_max") or []
    p_prob = daily.get("precipitation_probability_max") or []
    p_sum = daily.get("precipitation_sum") or []

    forecast = []
    for i, d_str in enumerate(dates):
        forecast.append(
            {
                "date": d_str,
                "condition": _describe_wmo(codes[i] if i < len(codes) else None),
                "temp_min_c": t_min[i] if i < len(t_min) else None,
                "temp_max_c": t_max[i] if i < len(t_max) else None,
                "max_precipitation_probability_pct": p_prob[i] if i < len(p_prob) else None,
                "precipitation_sum_mm": p_sum[i] if i < len(p_sum) else None,
            }
        )
    weekly_lines = [
        f"### {location_name} 향후 {forecast_days}일 날씨 예보",
        "",
        "| 날짜 | 날씨 | 최저 기온 | 최고 기온 | 강수확률 | 예상 강수량 |",
        "|---|---|---|---|---|---|",
        *[
            f"| {f['date']} | {f['condition']} | {f['temp_min_c']}°C | {f['temp_max_c']}°C | {f['max_precipitation_probability_pct']}% | {f['precipitation_sum_mm']} mm |"
            for f in forecast
        ],
    ]
    return {
        "location": location_name,
        "days": forecast_days,
        "forecast": forecast,
        "markdown_table": "\n".join(weekly_lines),
        "source": "Open-Meteo",
    }


@mcp.resource("weather://osan/today")
async def get_osan_today_resource() -> str:
    """오산시 오늘 날씨 요약 리소스."""
    return await get_korea_city_today_resource("오산시")


@mcp.resource("weather://korea/{city}/today")
async def get_korea_city_today_resource(city: str) -> str:
    """한국 주요 도시 오늘 날씨 동적 요약 리소스."""
    info = await get_today_weather(city)
    cur = info["current"]
    today = info["today"]
    return (
        f"[{info['location']} — {today['date']}]\n"
        f"현재 날씨: {cur['condition']} / 기온 {cur['temperature_c']}°C (체감 {cur['apparent_temperature_c']}°C)\n"
        f"습도: {cur['humidity_pct']}% / 풍속: {cur['wind_speed_kmh']} km/h / 강수량: {cur['precipitation_mm']} mm\n"
        f"오늘 기온 범위: {today['temp_min_c']}°C ~ {today['temp_max_c']}°C / 최대 강수확률: {today['max_precipitation_probability_pct']}%"
    )


@mcp.prompt()
def osan_weather_briefing() -> str:
    """오산시 오늘 날씨와 옷차림 추천 프롬프트 템플릿."""
    return korea_weather_briefing("오산시")


@mcp.prompt()
def korea_weather_briefing(city: str = "오산시") -> str:
    """한국 주요 도시 오늘 날씨와 옷차림 추천 프롬프트 템플릿."""
    return (
        f"weather_tools__get_today_weather 도구를 city='{city}'로 호출해서 오늘의 현재 기온, "
        "체감온도, 최고/최저 기온, 강수확률, 시간대별 날씨와 날씨 사이트 URL을 표로 정리하고 어울리는 옷차림을 추천해 주세요."
    )


if __name__ == "__main__":
    mcp.run()
