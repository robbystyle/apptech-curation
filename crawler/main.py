import os
import json
import time
import requests
from datetime import datetime, timedelta
from google import genai
from google.genai import types
from supabase import create_client, Client

SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_SERVICE_ROLE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
NCP_CLIENT_ID = os.environ.get("NCP_CLIENT_ID")
NCP_CLIENT_SECRET = os.environ.get("NCP_CLIENT_SECRET")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)
client = genai.Client(api_key=GEMINI_API_KEY)

def cleanup_expired_events():
    """크롤링 실행 전 기간 만료된 이벤트 및 24시간 지난 퀴즈 자동 청소"""
    now = datetime.now()
    today_str = now.strftime("%Y-%m-%d")
    yesterday_str = (now - timedelta(days=1)).isoformat()

    try:
        supabase.table("events").update({"status": "expired"}).lt("end_date", today_str).eq("status", "active").execute()
        supabase.table("events").update({"status": "expired"}).eq("category", "quiz").lt("created_at", yesterday_str).eq("status", "active").execute()
        print("🧹 [통합] 기간 만료 이벤트 및 지난 퀴즈 자동 정화 완료")
    except Exception as e:
        print(f"Cleanup error: {e}")

def fetch_all_events_via_api():
    """네이버 API HUB를 통해 퀴즈, 추천인, 선착순, 이벤트 글 수집"""
    items = []
    queries = [
        "토스 행운퀴즈 정답",
        "캐시워크 돈버는퀴즈 정답",
        "앱테크 추천인", 
        "토스 초대코드", 
        "신규가입 이벤트", 
        "선착순 기프티콘 이벤트"
    ]
    
    headers = {
        "X-NCP-APIGW-API-KEY-ID": NCP_CLIENT_ID,
        "X-NCP-APIGW-API-KEY": NCP_CLIENT_SECRET
    }
    
    for query in queries:
        url = f"https://naverapihub.apigw.ntruss.com/search/v1/blog?query={requests.utils.quote(query)}&display=2&sort=date"
        try:
            res = requests.get(url, headers=headers, timeout=10)
            if res.status_code == 200:
                data = res.json()
                for post in data.get("items", []):
                    title = post["title"].replace("<b>", "").replace("</b>", "").replace("&quot;", "\"")
                    description = post["description"].replace("<b>", "").replace("</b>", "").replace("&quot;", "\"")
                    link = post["link"]
                    items.append({
                        "raw_title": title,
                        "raw_content": description,
                        "post_url": link,
                        "source_id": f"all_api_{hash(link)}"
                    })
            time.sleep(1) # API 요청 간격 조절
        except Exception as e:
            print(f"수집 오류: {e}")
            
    return items

def analyze_post(title: str, content: str, post_url: str):
    """속도 제한(429) 및 과부하(503) 대응 재시도 로직 포함 분석 함수"""
    prompt = f"""
    다음 블로그 내용을 분석해 실제 금전적 혜택, 퀴즈 정답, 추천인 코드가 있는 앱테크/이벤트인지 판별하고 JSON으로만 응답하세요.
    제목: {title}
    요약내용: {content}
    원본링크: {post_url}
    
    규칙:
    - is_valid: 확실한 퀴즈 정답, 앱테크 가입 혜택, 추천인, 선착순 정보면 true, 무관한 글은 false.
    - title: [100%지급], [선착순], [퀴즈] 등의 키워드를 포함한 깔끔한 제목 (25자 이내)
    - summary: 참여 방법 및 혜택 요약 (2줄 이내)
    - category: 'quiz'(퀴즈·미션), 'event'(선착순·이벤트), 'referral'(추천인·CPA), 'hotdeal'(핫딜·특가) 중 알맞은 것 택 1
    - reward: 예상 혜택 (예: '퀴즈 정답', '5,000원 지급', '아메리카노')
    - end_date: 마감일이 명시되어 있다면 "YYYY-MM-DD", 없으면 null
    - target_url: 원본링크({post_url})
    """
    
    max_retries = 3
    for attempt in range(max_retries):
        try:
            response = client.models.generate_content(
                model='gemini-3.5-flash-lite',
                contents=prompt,
            )
            text = response.text.strip()
            if text.startswith("```"):
                text = text.split("```")[1]
                if text.startswith("json"): text = text[4:]
                text = text.strip()
            return json.loads(text)
        except Exception as e:
            print(f"Gemini 파싱 시도 {attempt+1} 실패: {e}")
            if attempt < max_retries - 1:
                print("⏳ 30초 대기 후 재시도합니다...")
                time.sleep(30) # 429 에러 발생 시 충분히 대기
            else:
                return {"is_valid": False}

def main():
    print("🚀 [통합 줍줍타임 크롤러] 시작...")
    
    cleanup_expired_events()
    posts = fetch_all_events_via_api()
    print(f"총 수집된 원본 후보 글: {len(posts)}개")
    new_count = 0

    for item in posts:
        existing = supabase.table("events").select("id").eq("source_id", item["source_id"]).execute()
        if existing.data:
            continue

        parsed = analyze_post(item["raw_title"], item["raw_content"], item["post_url"])
        if not parsed.get("is_valid", False):
            time.sleep(4) # 요청 간격을 4초 이상으로 늘려 분당 15회 제한 우회
            continue

        clean_title = parsed.get("title", item["raw_title"])
        
        title_check = supabase.table("events").select("id").eq("title", clean_title).execute()
        if title_check.data:
            continue

        row_data = {
            "title": clean_title,
            "summary": parsed.get("summary", ""),
            "category": parsed.get("category", "event"),
            "reward": parsed.get("reward", "혜택 지급"),
            "is_referral": True,
            "referral_code": None,  
            "status": "pending",    
            "source_id": item["source_id"],
            "url": parsed.get("target_url", item["post_url"]),
            "end_date": parsed.get("end_date", None)
        }

        supabase.table("events").insert(row_data).execute()
        print(f"⏳ [승인 대기 적재] {clean_title}")
        new_count += 1
        
        # 💡 중요: 무료 티어 분당 15회 제한을 지키기 위해 요청마다 4~5초씩 대기
        time.sleep(5)

    print(f"🎉 [통합 크롤러 완료] {new_count}개의 이벤트가 관리자 대기실에 쌓였습니다.")

if __name__ == "__main__":
    main()
