import os
import re
import json
import time
import hashlib
from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse
import requests
from datetime import datetime, timedelta, timezone
from google import genai
from supabase import create_client, Client

SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_SERVICE_ROLE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
NCP_CLIENT_ID = os.environ.get("NCP_CLIENT_ID")
NCP_CLIENT_SECRET = os.environ.get("NCP_CLIENT_SECRET")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)
client = genai.Client(api_key=GEMINI_API_KEY)

KST = timezone(timedelta(hours=9))

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "fbclid",
    "gclid",
    "igshid",
    "ref",
    "from",
    "si",
    "srsltid",
}

GENERIC_STOPWORDS = {
    "추천인",
    "코드",
    "초대코드",
    "신규가입",
    "신규",
    "가입",
    "계좌개설",
    "계좌",
    "개설",
    "이벤트",
    "혜택",
    "지급",
    "증정",
    "리워드",
    "포인트",
    "적립",
    "참여",
    "방법",
    "후기",
    "안내",
    "당첨",
    "모음",
    "정리",
}


def now_kst() -> datetime:
    return datetime.now(KST)


def make_source_id(channel: str, link: str) -> str:
    norm_link = normalize_url(link)
    digest = hashlib.md5(norm_link.encode("utf-8")).hexdigest()[:16]
    return f"{channel}_{digest}"


def normalize_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw)
        scheme = (parsed.scheme or "https").lower()
        netloc = (parsed.netloc or "").lower()
        if netloc.startswith("www."):
            netloc = netloc[4:]
        path = re.sub(r"/+$", "", parsed.path or "")
        filtered_q = [
            (k, v)
            for k, v in parse_qsl(parsed.query, keep_blank_values=False)
            if k.lower() not in TRACKING_PARAMS and not k.lower().startswith("utm_")
        ]
        query = urlencode(filtered_q)
        return urlunparse((scheme, netloc, path, "", query, ""))
    except Exception:
        return re.sub(r"/+$", "", raw.lower())


def strip_brackets(text: str) -> str:
    s = text or ""
    s = re.sub(r"\[[^\]]*\]", " ", s)
    s = re.sub(r"\([^\)]*\)", " ", s)
    s = re.sub(r"【[^】]*】", " ", s)
    s = re.sub(r"〈[^〉]*〉", " ", s)
    s = re.sub(r"<[^>]*>", " ", s)
    return s


def normalize_title(title: str) -> str:
    s = strip_brackets((title or "").lower())
    s = re.sub(r"[^0-9a-z가-힣]", "", s)
    return s.strip()


def extract_title_tokens(title: str) -> set[str]:
    """유사 제목 판별용 핵심 키워드 토큰 추출"""
    s = strip_brackets((title or "").lower())
    tokens = re.findall(r"[0-9a-z가-힣]{2,}", s)
    meaningful = {tok for tok in tokens if tok not in GENERIC_STOPWORDS}
    return meaningful if meaningful else set(tokens)


def is_similar_title(title: str, existing_token_sets: list[set[str]]) -> bool:
    """기존 제목들과 핵심 키워드 겹침(Jaccard 유사도 및 교집합 수)으로 중복 여부 판별"""
    cur_tokens = extract_title_tokens(title)
    if len(cur_tokens) < 2:
        return False

    for prev_tokens in existing_token_sets:
        if len(prev_tokens) < 2:
            continue
        inter = cur_tokens & prev_tokens
        if len(inter) < 2:
            continue
        union = cur_tokens | prev_tokens
        jaccard = len(inter) / len(union)
        min_side_ratio = len(inter) / min(len(cur_tokens), len(prev_tokens))
        if jaccard >= 0.65 or min_side_ratio >= 0.8:
            return True

    return False


def is_non_benefit_noise(title: str, content: str) -> bool:
    combined = f"{title} {content}".strip()
    noise_patterns = [
        r"카페\s*개설",
        r"블로그\s*개설",
        r"사용\s*가이드",
        r"이용\s*방법\s*안내",
        r"설정\s*방법",
        r"회원가입\s*방법\s*안내",
        r"초보\s*가이드",
    ]
    has_reward_hint = bool(
        re.search(r"(\d[\d,]*\s*(원|p|포인트|캐시|머니|상품권)|지급|증정|리워드|혜택)", combined, re.IGNORECASE)
    )
    if not has_reward_hint:
        return True
    for pat in noise_patterns:
        if re.search(pat, combined, re.IGNORECASE) and not re.search(r"(지급|증정|리워드|캐시백|환급)", combined, re.IGNORECASE):
            return True
    return False


def cleanup_expired_events():
    """크롤링 실행 전 마감일(end_date)이 지난 이벤트 자동 청소"""
    current_kst = now_kst()
    today_str = current_kst.strftime("%Y-%m-%d")

    try:
        supabase.table("events").update({"status": "expired"}).lt("end_date", today_str).eq("status", "active").execute()
        print("🧹 [통합] 기간 만료 이벤트 자동 정화 완료")
    except Exception as e:
        print(f"Cleanup error: {e}")


def fetch_channel_items(channel_key: str, endpoint: str, queries: list[str], display: int = 1) -> list[dict]:
    """네이버 API HUB 특정 채널(blog, cafearticle, webkr) 수집"""
    items = []
    headers = {
        "X-NCP-APIGW-API-KEY-ID": NCP_CLIENT_ID,
        "X-NCP-APIGW-API-KEY": NCP_CLIENT_SECRET,
    }

    for query in queries:
        url = (
            f"https://naverapihub.apigw.ntruss.com{endpoint}"
            f"?query={requests.utils.quote(query)}&display={display}&sort=date"
        )
        try:
            res = requests.get(url, headers=headers, timeout=10)
            if res.status_code == 200:
                data = res.json()
                for post in data.get("items", []):
                    title = (
                        post.get("title", "")
                        .replace("<b>", "")
                        .replace("</b>", "")
                        .replace("&quot;", '"')
                        .replace("&amp;", "&")
                    )
                    description = (
                        post.get("description", "")
                        .replace("<b>", "")
                        .replace("</b>", "")
                        .replace("&quot;", '"')
                        .replace("&amp;", "&")
                    )
                    link = post.get("link", "")
                    if not link:
                        continue
                    items.append({
                        "channel": channel_key,
                        "raw_title": title,
                        "raw_content": description,
                        "post_url": link,
                        "source_id": make_source_id(channel_key, link),
                    })
            else:
                print(f"[{channel_key}] API 응답 코드 {res.status_code} (query={query})")
            time.sleep(0.8)
        except Exception as e:
            print(f"[{channel_key}] 수집 오류 ({query}): {e}")

    return items


def fetch_all_events_via_api() -> list[dict]:
    """블로그·카페·웹문서에서 추천인 코드, 계좌 개설, 신규 가입 중심 글 수집"""
    channel_configs = [
        {
            "key": "blog",
            "endpoint": "/search/v1/blog",
            "display": 1,
            "queries": [
                "추천인 코드 신규가입 이벤트",
                "계좌 개설 추천인 혜택",
                "초대코드 입력 포인트 지급",
            ],
        },
        {
            "key": "cafe",
            "endpoint": "/search/v1/cafearticle",
            "display": 1,
            "queries": [
                "앱테크 추천인 초대코드",
                "신규가입 계좌 개설 혜택",
            ],
        },
        {
            "key": "web",
            "endpoint": "/search/v1/webkr",
            "display": 1,
            "queries": [
                "추천인 코드 신규가입 이벤트",
                "계좌 개설 이벤트 혜택",
            ],
        },
    ]

    all_items = []
    for cfg in channel_configs:
        found = fetch_channel_items(
            channel_key=cfg["key"],
            endpoint=cfg["endpoint"],
            queries=cfg["queries"],
            display=cfg["display"],
        )
        print(f"📌 [{cfg['key']}] 수집 후보: {len(found)}건")
        all_items.extend(found)

    return all_items


def analyze_post(title: str, content: str, post_url: str, channel: str):
    """추천인·신규가입·계좌개설 수익 기회 중심 판별 및 요약"""
    prompt = f"""
    다음 글({channel})을 분석해 실제 추천인 코드, 초대코드, 신규가입, 계좌 개설 등 가입/추천 수익 기회가 있는 앱테크·이벤트 글인지 판별하고 JSON으로만 응답하세요.
    제목: {title}
    요약내용: {content}
    원본링크: {post_url}

    규칙:
    - is_valid: 실질적인 금전·포인트·상품권·리워드 등 이벤트 혜택이 명시된 경우에만 true. 카페 개설 홍보, 단순 사용 가이드/이용 안내, 잡담, 단순 퀴즈, 무관한 글은 반드시 false.
    - title: [추천인], [계좌개설], [신규가입], [초대코드] 등의 핵심 키워드를 살린 깔끔한 제목 (25자 이내)
    - summary: 1~3줄(1~2문장)로 작성하세요. 한국어 띄어쓰기·맞춤법·단위(예: 원, P, %, 일)를 표준어로 교정하세요. 원문에 명시된 경우에만 참여 대상(신규/기존)·핵심 행동·지급 시점을 담고, 원문에 없는 조건이나 혜택·시점은 절대 추측하거나 생성하지 마세요.
    - category: 반드시 다음 4가지 중 하나로만 분류할 것:
        1. "100%즉시지급" (원문에 확정 지급 혜택이 명시된 경우에만 부여. 조건부·추첨·미확정 혜택이면 다른 카테고리 선택)
        2. "퀴즈·미션정답" (정답 입력이 핵심인 퀴즈/미션류)
        3. "추첨이벤트" (응모 후 추첨 당첨 지급 이벤트)
        4. "특가핫딜" (할인/특가 쇼핑 정보)
    - reward: 원문에 명시된 혜택만 간결히 기재 (예: '추천인 혜택 5,000원', '신규가입 포인트')
    - end_date: 마감일이 명시되어 있다면 "YYYY-MM-DD", 없으면 null
    - target_url: 원본링크({post_url})
    """

    max_retries = 3
    for attempt in range(max_retries):
        try:
            response = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt,
            )
            text = (response.text or "").strip()
            if text.startswith("```"):
                text = text.split("```")[1]
                if text.startswith("json"):
                    text = text[4:]
                text = text.strip()
            return json.loads(text)
        except Exception as e:
            print(f"Gemini 파싱 시도 {attempt + 1} 실패: {e}")
            if attempt < max_retries - 1:
                print("⏳ 30초 대기 후 재시도합니다...")
                time.sleep(30)
            else:
                return {"is_valid": False}


def load_existing_dedup_sets() -> tuple[set[str], set[str], set[str], list[set[str]]]:
    """기존 전체 데이터(pending, active, published, expired)의 source_id, 정규화 URL, 정규화 제목, 키워드 토큰 로드"""
    source_ids: set[str] = set()
    norm_urls: set[str] = set()
    norm_titles: set[str] = set()
    title_token_sets: list[set[str]] = []

    try:
        resp = supabase.table("events").select("source_id,title,url").execute()
        for row in (resp.data or []):
            sid = (row.get("source_id") or "").strip()
            if sid:
                source_ids.add(sid)
            u = normalize_url(row.get("url") or "")
            if u:
                norm_urls.add(u)
            raw_t = row.get("title") or ""
            t = normalize_title(raw_t)
            if t:
                norm_titles.add(t)
            tokens = extract_title_tokens(raw_t)
            if len(tokens) >= 2:
                title_token_sets.append(tokens)
    except Exception as e:
        print(f"기존 중복 데이터 조회 오류: {e}")

    return source_ids, norm_urls, norm_titles, title_token_sets


def main():
    print("🚀 [통합 줍줍타임 크롤러 - 추천인/가입/계좌개설 특화] 시작...")

    cleanup_expired_events()
    existing_ids, existing_urls, existing_titles, existing_token_sets = load_existing_dedup_sets()

    posts = fetch_all_events_via_api()
    print(f"총 수집된 원본 후보 글: {len(posts)}개")
    new_count = 0

    for item in posts:
        norm_post_url = normalize_url(item["post_url"])
        norm_raw_title = normalize_title(item["raw_title"])

        # 1차 중복 검사: source_id, 정규화 URL, 원본 제목 완전일치, 유사 제목
        if item["source_id"] in existing_ids or (norm_post_url and norm_post_url in existing_urls):
            print(f"⏭️ [중복 스킵-URL/ID] {item['raw_title']}")
            continue

        if norm_raw_title and norm_raw_title in existing_titles:
            print(f"⏭️ [중복 스킵-원문제목] {item['raw_title']}")
            continue

        if is_similar_title(item["raw_title"], existing_token_sets):
            print(f"⏭️ [중복 스킵-유사제목] {item['raw_title']}")
            continue

        if is_non_benefit_noise(item["raw_title"], item["raw_content"]):
            continue

        parsed = analyze_post(
            item["raw_title"],
            item["raw_content"],
            item["post_url"],
            item["channel"],
        )
        if not parsed.get("is_valid", False):
            time.sleep(4)
            continue

        clean_title = (parsed.get("title") or item["raw_title"] or "").strip()
        target_url = (parsed.get("target_url") or item["post_url"] or "").strip()
        norm_target_url = normalize_url(target_url)
        norm_clean_title = normalize_title(clean_title)

        # 2차 중복 검사: Gemini 요약 제목·타겟 URL 기준
        if (
            (norm_target_url and norm_target_url in existing_urls)
            or (norm_clean_title and norm_clean_title in existing_titles)
            or is_similar_title(clean_title, existing_token_sets)
        ):
            print(f"⏭️ [중복 스킵-요약제목/URL] {clean_title}")
            continue

        row_data = {
            "title": clean_title,
            "summary": (parsed.get("summary") or "").strip(),
            "category": (parsed.get("category") or "추첨이벤트").strip(),
            "reward": (parsed.get("reward") or "").strip(),
            "is_referral": True,
            "referral_code": None,
            "status": "pending",
            "source_id": item["source_id"],
            "url": target_url,
            "end_date": parsed.get("end_date") or None,
        }

        supabase.table("events").insert(row_data).execute()
        existing_ids.add(item["source_id"])
        if norm_post_url:
            existing_urls.add(norm_post_url)
        if norm_target_url:
            existing_urls.add(norm_target_url)
        if norm_raw_title:
            existing_titles.add(norm_raw_title)
        if norm_clean_title:
            existing_titles.add(norm_clean_title)

        raw_tokens = extract_title_tokens(item["raw_title"])
        clean_tokens = extract_title_tokens(clean_title)
        if len(raw_tokens) >= 2:
            existing_token_sets.append(raw_tokens)
        if len(clean_tokens) >= 2:
            existing_token_sets.append(clean_tokens)

        print(f"⏳ [승인 대기 적재 - {item['channel']}] {clean_title}")
        new_count += 1

        time.sleep(5)

    print(f"🎉 [통합 크롤러 완료] {new_count}개의 이벤트가 관리자 대기실에 쌓였습니다.")


if __name__ == "__main__":
    main()
