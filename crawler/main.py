import os
import json
import time
import requests
from datetime import datetime, timedelta, timezone
from google import genai
from google.genai import types
from supabase import create_client, Client

SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_SERVICE_ROLE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
NCP_CLIENT_ID = os.environ.get("NCP_CLIENT_ID")
NCP_CLIENT_SECRET = os.environ.get("NCP_CLIENT_SECRET")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)

# 최신 google-genai 클라이언트 초기화
client = genai.Client(api_key=GEMINI_API_KEY)

def cleanup_old_events():
    """24시간 지난 오래된 게시물 정리"""
    try:
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
        supabase.table("events").delete().lt("created_at", cutoff).execute()
        print("🧹 24시간 지난 오래된 게시물 정리 완료")
    except Exception as e:
        print(f"오래된 글 정리 중 오류: {e}")

def get_official_url(title: str, fallback_url: str) -> str:
    if "토스" in title:
        return "https://toss.im"
    elif "캐시워크" in title:
        return "https://www.cashwalk.com"
    elif "비트버니" in title:
        return "https://bitbunny.io"
    return fallback_url

def fetch_naver_api_hub():
    items = []
    queries = ["토스 행운퀴즈 정답", "캐시워크 돈버는퀴즈 정답", "비트버니 오늘의 퀴즈"]
    
    headers = {
        "X-Ncp-Apigw-Api-Key-Id": NCP_CLIENT_ID,
        "X-Ncp-Apigw-Api-Key": NCP_CLIENT_SECRET
    }
    
    for query in queries:
        url = f"https://naverapihub.apigw.ntruss.com/search/v1/blog?query={requests.utils.quote(query)}&display=5&sort=date"
        try:
            res = requests.get(url, headers=headers, timeout=10)
            if res.status_code == 200:
                for post in res.json().get("items", []):
                    title = post["title"].replace("<b>", "").replace("</b>", "").replace("&quot;", "\"")
                    description = post["description"].replace("<b>", "").replace("</b>", "").replace("&quot;", "\"")
                    link = post["link"]
                    items.append({
                        "raw_title": title,
                        "raw_content": description,
                        "source_id": f"naver_hub_{hash(link)}",
                        "url": link
                    })
        except Exception as e:
            print(f"수집 중 오류 발생: {e}")
            
    return items

def clean_and_summarize(title: str, content: str):
    prompt = f"""
    다음 글을 분석해 실제 사용자가 참여할 수 있는 '앱테크 퀴즈 정답'이나 '선착순 이벤트'인지 판별하고 JSON으로만 응답하세요.
    제목: {title}
    내용: {content}
    
    규칙:
    - is_valid: 실제 앱테크 퀴즈 정답이나 포인트 이벤트면 true. 일반 뉴스, 시황, 단순 추천인 도배글이면 false.
    - title: 핵심 제목 (25자 이내)
    - summary: 퀴즈 정답과 참여 방법 요약 (2줄 이내)
    - category: '오늘의퀴즈', '선착순혜택', '앱테크추천', '핫딜' 중 하나 선택
    - reward: 예상 혜택 (예: '랜덤 포인트')
    """
    try:
        # 최신 gemini-2.5-flash 모델 및 최신 호출 방식 적용
        response = client.models.generate_content(
            model='gemini-2.5-flash',
            contents=prompt,
        )
        text = response.text.strip()
        if text.startswith("```"):
            text = text.split("```")[1]
            if text.startswith("json"):
                text = text[4:]
            text = text.strip()
        return json.loads(text)
    except Exception as e:
        print(f"Gemini AI 요약 에러: {e}")
        return {"is_valid": False}

def main():
    print("🚀 실시간 앱테크 수집 및 정리 시작...")
    cleanup_old_events()
    
    scraped_items = fetch_naver_api_hub()
    new_count = 0

    for item in scraped_items:
        existing = supabase.table("events").select("id").eq("source_id", item["source_id"]).execute()
        if existing.data:
            continue

        parsed = clean_and_summarize(item["raw_title"], item["raw_content"])
        
        if not parsed.get("is_valid", False):
            continue

        clean_title = parsed.get("title", item["raw_title"])
        final_url = get_official_url(clean_title, item["url"])

        row_data = {
            "title": clean_title,
            "summary": parsed.get("summary", ""),
            "category": parsed.get("category", "오늘의퀴즈"),
            "reward": parsed.get("reward", "포인트 지급"),
            "is_referral": False,
            "status": "active",
            "source_id": item["source_id"],
            "url": final_url
        }

        supabase.table("events").insert(row_data).execute()
        print(f"✅ 신규 등록 [{row_data['category']}]: {clean_title}")
        new_count += 1
        time.sleep(1)

    print(f"🎉 완료! {new_count}개의 알짜 혜택이 반영되었습니다.")

if __name__ == "__main__":
    main()
