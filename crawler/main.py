import os
import requests
from datetime import datetime
from google import genai
from supabase import create_client, Client

# 환경 변수 설정 (SUPABASE_KEY 또는 SUPABASE_ANON_KEY 중 무엇이든 자동 인식)
SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY") or os.environ.get("SUPABASE_ANON_KEY")
NAVER_CLIENT_ID = os.environ.get("NAVER_CLIENT_ID")
NAVER_CLIENT_SECRET = os.environ.get("NAVER_CLIENT_SECRET")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)
client = genai.Client(api_key=GEMINI_API_KEY)

def fetch_naver_blogs(query):
    url = f"https://openapi.naver.com/v1/search/blog.json?query={query}&display=10&sort=date"
    headers = {
        "X-Naver-Client-Id": NAVER_CLIENT_ID,
        "X-Naver-Client-Secret": NAVER_CLIENT_SECRET
    }
    response = requests.get(url, headers=headers)
    if response.status_code == 200:
        return response.json().get("items", [])
    return []

def parse_with_gemini(title, description, link):
    prompt = f"""
    다음 블로그 포스트를 분석하여 앱테크/이벤트 정보로 정제해주세요.
    제목: {title}
    내용: {description}
    링크: {link}

    카테고리는 반드시 다음 4가지 중 하나로만 분류해주세요:
    1. "100%즉시지급" (신규가입, 출석체크, 간단 참여 등 무조건 100% 돈이나 포인트를 주는 것)
    2. "퀴즈·미션정답" (캐시워크 돈버는퀴즈 등 반드시 정답을 맞혀야 하는 퀴즈류. 퀴즈가 아닐 경우 이 카테고리로 선정하지 마세요.)
    3. "추첨이벤트" (응모 후 추첨을 통해 당첨자만 지급하는 경품/이벤트)
    4. "특가핫딜" (쿠팡 파트너스 및 특가 할인 쇼핑 정보)

    규칙:
    - 퀴즈·미션정답 카테고리의 경우, 요약(summary)에 [정답]과 [참여 경로/방법]을 반드시 핵심만 요약해 주세요.
    - 유효하지 않거나 광고 스팸인 경우 category를 'skip'으로 지정하세요.

    JSON 형식으로 응답해주세요:
    {{
      "category": "100%즉시지급 또는 퀴즈·미션정답 또는 추첨이벤트 또는 특가핫딜 또는 skip",
      "title": "깔끔하게 다듬은 제목",
      "reward": "강조 혜택",
      "summary": "참여 방법 요약 (퀴즈인 경우 [정답]과 [참여 경로] 포함)",
      "url": "{link}"
    }}
    """
    try:
        response = client.models.generate_content(
            model="gemini-2.5-flash-lite",
            contents=prompt,
        )
        import json
        text = response.text.strip()
        if text.startswith("```json"):
            text = text[7:-3].strip()
        return json.loads(text)
    except Exception as e:
        print(f"Gemini parsing error: {e}")
        return None

def run_crawler():
    queries = ["캐시워크 돈버는퀴즈 정답", "앱테크 이벤트 추천", "앱테크 100% 지급", "특가 핫딜"]
    for q in queries:
        items = fetch_naver_blogs(q)
        for item in items:
            title = item.get("title", "").replace("<b>", "").replace("</b>", "")
            desc = item.get("description", "").replace("<b>", "").replace("</b>", "")
            link = item.get("link", "")

            if not link:
                continue

            # 중복 링크 체크
            existing = supabase.table("events").select("id").eq("url", link).execute()
            if existing.data:
                continue

            parsed = parse_with_gemini(title, desc, link)
            if not parsed or parsed.get("category") == "skip":
                continue

            # DB에 pending 상태로 저장
            supabase.table("events").insert({
                "category": parsed["category"],
                "title": parsed["title"],
                "reward": parsed["reward"],
                "summary": parsed["summary"],
                "url": parsed["url"],
                "status": "pending"
            }).execute()

def cleanup_expired_events():
    today = datetime.now().strftime("%Y-%m-%d")
    supabase.table("events").update({"status": "expired"}).eq("status", "active").lt("end_date", today).execute()

if __name__ == "__main__":
    run_crawler()
    cleanup_expired_events()
