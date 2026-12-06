import os
import json
import time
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

def cleanup_old_events():
    """24시간 지난 오래된 게시물 자동 정리"""
    try:
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
        supabase.table("events").delete().lt("created_at", cutoff).execute()
        print("🧹 24시간 지난 오래된 게시물 정리 완료")
    except Exception as e:
        print(f"정리 오류: {e}")

def fetch_naver_api_hub():
    items = []
    # 확실하게 정답이 올라오는 퀴즈 위주로 검색
    queries = ["토스 행운퀴즈 정답", "캐시워크 돈버는퀴즈 정답", "신한 쏠퀴즈 정답"]
    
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
                        "url": link # 원본 블로그 링크 보존
                    })
        except Exception as e:
            print(f"수집 중 오류 발생: {e}")
            
    return items

def clean_and_summarize(title: str, content: str):
    prompt = f"""
    다음 블로그 검색 결과 내용을 분석해 실제 퀴즈 정답이나 참여 혜택이 담긴 알짜 정보인지 판별하고 JSON으로만 응답하세요.
    제목: {title}
    요약내용: {content}
    
    규칙:
    - is_valid: 실제 퀴즈 정답이나 포인트 이벤트 내용이 포함되어 있으면 true. 무관한 글이면 false.
    - title: 핵심이 한눈에 들어오는 제목 (예: "토스 행운퀴즈 실시간 정답", 25자 이내)
    - summary: ⚠️가장 중요: 요약내용에 있는 퀴즈 정답이나 핵심 힌트를 2줄 이내로 명확하게 작성하세요. (예: "정답은 OOO입니다. 링크를 눌러 정답을 확인하세요!")
    - category: '오늘의퀴즈'
    - reward: 예상 혜택 (예: '랜덤 포인트', '캐시')
    """
    try:
        response = client.models.generate_content(
            model='gemini-3.5-flash-lite',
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
    print("🚀 실시간 앱테크 수집 및 정제 시작...")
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

        row_data = {
            "title": clean_title,
            "summary": parsed.get("summary", ""),
            "category": "오늘의퀴즈",
            "reward": parsed.get("reward", "포인트 지급"),
            "is_referral": False,
            "status": "active",
            "source_id": item["source_id"],
            "url": item["url"]  # 👈 사용자가 누르면 정답이 있는 원본 블로그로 정확히 이동
        }

        supabase.table("events").insert(row_data).execute()
        print(f"✅ 신규 등록: {clean_title}")
        new_count += 1
        time.sleep(1)

    print(f"🎉 완료! {new_count}개의 퀴즈가 알기 쉽게 정리되어 반영되었습니다.")

if __name__ == "__main__":
    main()
