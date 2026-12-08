import os
import json
import time
import hashlib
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


def now_kst() -> datetime:
    return datetime.now(KST)


def make_source_id(channel: str, link: str) -> str:
    digest = hashlib.md5(link.encode("utf-8")).hexdigest()[:16]
    return f"{channel}_{digest}"


def cleanup_expired_events():
    """크롤링 실행 전 기간 만료된 이벤트 및 24시간 지난 퀴즈 자동 청소"""
    current_kst = now_kst()
    today_str = current_kst.strftime("%Y-%m-%d")
    yesterday_str = (current_kst - timedelta(days=1)).isoformat()

    try:
        supabase.table("events").update({"status": "expired"}).lt("end_date", today_str).eq("status", "active").execute()
        supabase.table("events").update({"status": "expired"}).in_("category", ["quiz", "퀴즈·미션정답"]).lt("created_at", yesterday_str).eq("status", "active").execute()
        print("🧹 [통합] 기간 만료 이벤트 및 지난 퀴즈 자동 정화 완료")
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
    - is_valid: 추천인 코드, 초대코드, 신규가입 혜택, 계좌 개설 혜택, 앱테크 가입 리워드 등 실질적인 가입·추천 수익 정보가 있으면 true, 단순 잡담·단순 퀴즈·무관한 글은 false.
    - title: [추천인], [계좌개설], [신규가입], [초대코드] 등의 핵심 키워드를 살린 깔끔한 제목 (25자 이내)
    - summary: 추천인/가입 조건, 참여 방법, 예상 혜택을 요약 (초대코드/추천인 관련 안내가 있으면 핵심 조건 포함)
    - category: 반드시 다음 4가지 중 하나로만 분류할 것:
        1. "100%즉시지급" (추천인 입력, 신규가입, 계좌개설, 출석체크 등 조건 충족 시 지급되는 리워드·혜택)
        2. "퀴즈·미션정답" (정답 입력이 핵심인 퀴즈/미션류)
        3. "추첨이벤트" (응모 후 추첨 당첨 지급 이벤트)
        4. "특가핫딜" (할인/특가 쇼핑 정보)
    - reward: 예상 혜택 (예: '추천인 혜택 5,000원', '계좌개설 리워드', '신규가입 포인트')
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


def main():
    print("🚀 [통합 줍줍타임 크롤러 - 추천인/가입/계좌개설 특화] 시작...")

    cleanup_expired_events()
    posts = fetch_all_events_via_api()
    print(f"총 수집된 원본 후보 글: {len(posts)}개")
    new_count = 0

    for item in posts:
        existing = supabase.table("events").select("id").eq("source_id", item["source_id"]).execute()
        if existing.data:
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

        clean_title = parsed.get("title") or item["raw_title"]

        title_check = supabase.table("events").select("id").eq("title", clean_title).execute()
        if title_check.data:
            continue

        row_data = {
            "title": clean_title,
            "summary": parsed.get("summary", ""),
            "category": parsed.get("category", "100%즉시지급"),
            "reward": parsed.get("reward", "추천인/가입 혜택"),
            "is_referral": True,
            "referral_code": None,  # 본인 추천인 코드 발급 후 관리자 페이지에서 직접 입력
            "status": "pending",
            "source_id": item["source_id"],
            "url": parsed.get("target_url") or item["post_url"],
            "end_date": parsed.get("end_date") or None,
        }

        supabase.table("events").insert(row_data).execute()
        print(f"⏳ [승인 대기 적재 - {item['channel']}] {clean_title}")
        new_count += 1

        time.sleep(5)

    print(f"🎉 [통합 크롤러 완료] {new_count}개의 이벤트가 관리자 대기실에 쌓였습니다.")


if __name__ == "__main__":
    main()
