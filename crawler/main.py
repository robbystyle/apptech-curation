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

def get_official_app_url(title: str) -> str:
    """글 제목에 포함된 앱 이름을 인식해 공식 앱/사이트로 연결"""
    if "토스" in title:
        return "https://toss.im"
    elif "캐시워크" in title:
        return "https://www.cashwalk.com"
    elif "신한" in title or "쏠퀴즈" in title:
        return "https://www.shinhan.com"
    elif "카카오뱅크" in title or "카뱅" in title:
        return "https://www.kakaobank.com"
    elif "KB" in title or "국민" in title or "스타퀴즈" in title:
        return "https://www.kbstar.com"
    elif "비트버니" in title:
        return "https://bitbunny.io"
    return "https://m.naver.com"

def fetch_naver_api_hub():
    items = []
    # 확실한 앱테크 퀴즈 위주로 검색
    queries = ["토스 행운퀴즈 정답", "캐시워크 돈버는퀴즈 정답", "신한 쏠퀴즈 정답", "비트버니 오늘의 퀴즈 정답"]
    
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
                        "source_id": f"naver_hub_{hash(link)}"
                    })
        except Exception as e:
            print(f"수집 중 오류 발생: {e}")
            
    return items

def clean_and_summarize(title: str, content: str):
    prompt = f"""
    다음 블로그 검색 결과에서 '실제 퀴즈의 구체적인 정답(O, X, 숫자, 단어 등)'을 추출할 수 있는지 엄격히 판별하고 JSON으로만 응답하세요.
    제목: {title}
    요약내용: {content}
    
    규칙:
    - is_valid: 요약내용 안에 퀴즈의 '구체적인 정답(예: O, X, 1번, 특정 단어/숫자)'이 명확히 적혀 있을 때만 true. 
      ⚠️ 절대 주의: 정답을 찾을 수 없어서 "본문 참조", "통합본 확인", "힌트 확인", "앱에서 확인하세요" 등으로 적어야 하는 글은 무조건 false로 처리할 것!
    - title: 앱 이름과 퀴즈명 (예: "신한 슈퍼SOL 출석퀴즈 정답", 25자 이내)
    - summary: 아래 형식에 맞춰 '정답'과 '앱 내 진입 경로'를 깔끔하게 작성할 것.
      형식: "정답: [추출한 정답] | 경로: [앱 내 메뉴 위치]"
      (경로 작성 기준: 원문에 경로가 있으면 활용하고, 없다면 AI의 지식을 바탕으로 해당 앱의 대표 퀴즈 메뉴를 안내할 것. 예: 토스 앱 하단 [혜택] > [행운퀴즈], 신한 SOL뱅크 > [쏠야구] 또는 [혜택], 카카오뱅크 하단 [혜택] > [OX 퀴즈], 캐시워크 홈 > [돈버는퀴즈], 비트버니 홈 > [오늘의 퀴즈]. 생소한 앱이면 "해당 앱 홈 또는 혜택 메뉴"로 표기)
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
        # 1차: source_id 중복 검사
        existing = supabase.table("events").select("id").eq("source_id", item["source_id"]).execute()
        if existing.data:
            continue

        parsed = clean_and_summarize(item["raw_title"], item["raw_content"])
        if not parsed or not parsed.get("is_valid", False):
            time.sleep(2)
            continue

        clean_title = parsed.get("title", item["raw_title"])
        
        # 🌟 2차 핵심: 이미 DB에 똑같은 제목의 퀴즈가 등록되어 있다면 중복 등록 방지!
        title_check = supabase.table("events").select("id").eq("title", clean_title).execute()
        if title_check.data:
            print(f"⏩ 이미 등록된 중복 퀴즈 스킵: {clean_title}")
            continue

        official_url = get_official_app_url(clean_title)

        row_data = {
            "title": clean_title,
            "summary": parsed.get("summary", ""),
            "category": "오늘의퀴즈",
            "reward": parsed.get("reward", "포인트 지급"),
            "is_referral": False,
            "status": "active",
            "source_id": item["source_id"],
            "url": official_url 
        }

        supabase.table("events").insert(row_data).execute()
        print(f"✅ 알짜 퀴즈 등록: {clean_title}")
        new_count += 1
        time.sleep(4)


    print(f"🎉 완료! {new_count}개의 순수 퀴즈 혜택이 반영되었습니다.")

if __name__ == "__main__":
    main()
