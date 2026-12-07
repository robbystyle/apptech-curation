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
    """크롤링 실행 전 기간 만료된 이벤트 자동 정리 (expired 처리)"""
    now = datetime.now()
    today_str = now.strftime("%Y-%m-%d")
    yesterday_str = (now - timedelta(days=1)).isoformat()

    try:
        # 1. 종료일(end_date)이 오늘보다 이전인 활성 이벤트 만료 처리
        supabase.table("events").update({"status": "expired"}).lt("end_date", today_str).eq("status", "active").execute()
        
        # 2. 종료일이 없는 일일 퀴즈 등은 등록 후 24시간 경과 시 만료 처리
        supabase.table("events").update({"status": "expired"}).eq("category", "quiz").lt("created_at", yesterday_str).eq("status", "active").execute()
        
        print("🧹 기간 만료 이벤트 자동 정리 완료")
    except Exception as e:
        print(f"Cleanup error: {e}")

def fetch_community_via_api():
    """네이버 API HUB를 통해 추천인, 신규가입 혜택 이벤트 글 수집"""
    items = []
    queries = [
        "앱테크 추천인", 
        "토스 초대코드", 
        "신규가입 이벤트", 
        "친구초대 이벤트",
        "캐시워크 추천",
        "선착순 기프티콘 이벤트",
        "100% 당첨 룰렛 이벤트"
    ]
    
    headers = {
        "X-NCP-APIGW-API-KEY-ID": NCP_CLIENT_ID,
        "X-NCP-APIGW-API-KEY": NCP_CLIENT_SECRET
    }
    
    for query in queries:
        url = f"https://naverapihub.apigw.ntruss.com/search/v1/blog?query={requests.utils.quote(query)}&display=3&sort=date"
        try:
            res = requests.get(url, headers=headers, timeout=10)
            print(f"[{query}] API 응답 코드: {res.status_code}")
            
            if res.status_code == 200:
                data = res.json()
                post_items = data.get("items", [])
                print(f" -> 수집된 원본 글 수: {len(post_items)}개")
                
                for post in post_items:
                    title = post["title"].replace("<b>", "").replace("</b>", "").replace("&quot;", "\"")
                    description = post["description"].replace("<b>", "").replace("</b>", "").replace("&quot;", "\"")
                    link = post["link"]
                    items.append({
                        "raw_title": title,
                        "raw_content": description,
                        "post_url": link,
                        "source_id": f"comm_api_{hash(link)}"
                    })
            else:
                print(f"API 에러 내용: {res.text}")
        except Exception as e:
            print(f"수집 오류: {e}")
            
    return items

def analyze_post(title: str, content: str, post_url: str):
    prompt = f"""
    다음 블로그 내용을 분석해 실제 금전적 혜택이나 추천인 코드가 있는 앱테크/이벤트인지 판별하고 JSON으로만 응답하세요.
    제목: {title}
    요약내용: {content}
    원본링크: {post_url}
    
    규칙:
    - is_valid: 확실한 앱테크 가입 혜택, 추천인 이벤트, 현금 지급/페이백 정보면 true. 단순 뉴스나 무관한 글은 false.
    - title: [100%지급], [선착순] 등의 혜택 키워드를 포함한 깔끔한 제목 (25자 이내)
    - summary: 참여 방법 및 혜택 요약 (2줄 이내)
    - category: 관리자 카테고리에 맞춰 'quiz'(퀴즈·미션), 'event'(선착순·이벤트), 'referral'(추천인·CPA), 'hotdeal'(핫딜·특가) 중 택 1
    - reward: 예상 혜택 (예: '5,000원 지급', '현금 1만원', '포인트 적립')
    - end_date: 마감일이 명시되어 있다면 "YYYY-MM-DD" 형식, 없으면 null
    - target_url: 원본링크({post_url})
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
        print(f"Gemini 파싱 오류: {e}")
        return {"is_valid": False}

def main():
    print("🚀 스마트 커뮤니티 크롤러 및 만료 정화 시작 (승인 대기 모드)...")
    
    # 1. 크롤링 실행 전 만료된 이벤트 선행 정리
    cleanup_expired_events()

    # 2. 네이버 API를 통한 글 수집
    posts = fetch_community_via_api()
    print(f"총 수집된 원본 후보 글: {len(posts)}개")
    new_count = 0

    for item in posts:
        existing = supabase.table("events").select("id").eq("source_id", item["source_id"]).execute()
        if existing.data:
            continue

        parsed = analyze_post(item["raw_title"], item["raw_content"], item["post_url"])
        if not parsed.get("is_valid", False):
            time.sleep(1)
            continue

        clean_title = parsed.get("title", item["raw_title"])
        
        title_check = supabase.table("events").select("id").eq("title", clean_title).execute()
        if title_check.data:
            continue

        row_data = {
            "title": clean_title,
            "summary": parsed.get("summary", ""),
            "category": parsed.get("category", "referral"),
            "reward": parsed.get("reward", "혜택 지급"),
            "is_referral": True,
            "referral_code": None,  
            "status": "pending",    # 무조건 관리자 대기실로 진입
            "source_id": item["source_id"],
            "url": parsed.get("target_url", item["post_url"]),
            "end_date": parsed.get("end_date", None) # 마감일 컬럼 추가
        }

        supabase.table("events").insert(row_data).execute()
        print(f"⏳ 승인 대기함으로 수집 완료: {clean_title}")
        new_count += 1
        time.sleep(2)

    print(f"🎉 크롤링 완료! {new_count}개의 이벤트가 승인 대기 목록에 쌓였습니다.")

if __name__ == "__main__":
    main()
