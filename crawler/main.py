import os
import json
import time
import requests
from bs4 import BeautifulSoup
import google.generativeai as genai
from supabase import create_client, Client

SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_SERVICE_ROLE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)
genai.configure(api_key=GEMINI_API_KEY)
model = genai.GenerativeModel('gemini-2.5-flash')

HEADERS = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 Mobile/15E148 Safari/605.1.15"
}

def scrape_naver_search():
    """네이버 모바일 검색을 통한 앱테크/퀴즈 실시간 수집 (해외 IP 차단 없음)"""
    items = []
    # 네이버에 '토스 행운퀴즈' 또는 '앱테크 추천' 실시간 검색 우회 수집
    queries = ["토스 행운퀴즈 정답", "앱테크 추천 이벤트", "선착순 포인트 적립"]
    
    for q in queries:
        url = f"https://m.search.naver.com/search.naver?where=m_view&sm=mtb_jum&query={q}"
        try:
            res = requests.get(url, headers=HEADERS, timeout=10)
            soup = BeautifulSoup(res.text, 'html.parser')
            
            # 모바일 뷰 블로그/카페/웹문서 영역 추출
            posts = soup.select("div.detail_box,.api_txt_lines")
            for post in posts[:5]:
                title = post.get_text(strip=True)
                if len(title) < 5:
                    continue
                
                source_id = f"naver_{hash(title)}"
                items.append({
                    "raw_title": title,
                    "raw_content": f"실시간 앱테크 정보 모음: {title}",
                    "source_id": source_id,
                    "url": "https://m.naver.com"
                })
        except Exception as e:
            print(f"수집 중 오류: {e}")
    return items

def clean_and_summarize(title: str, content: str):
    prompt = f"""
    다음 앱테크/혜택 게시글을 분석해서 JSON 형식으로만 답해주세요.
    제목: {title}
    내용: {content}
    
    반드시 아래 키를 가진 JSON으로만 응답하세요:
    - title: 핵심이 한눈에 들어오게 다듬은 제목 (25자 이내)
    - summary: 참여 방법 및 핵심 혜택 요약 (2줄 이내)
    - category: '오늘의퀴즈', '선착순혜택', '앱테크추천', '핫딜' 중 하나 선택
    - is_referral: 추천인 코드 입력, 친구 가입이 필수인 이벤트면 true, 아니면 false
    - reward: 예상 혜택 금액이나 상품 (예: '10원', '3,000원', '포인트 적립')
    """
    try:
        response = model.generate_content(prompt)
        text = response.text.strip()
        if text.startswith("```"):
            text = text.split("```")[1]
            if text.startswith("json"):
                text = text[4:]
            text = text.strip()
        return json.loads(text)
    except Exception as e:
        print(f"Gemini AI 요약 에러: {e}")
        return {
            "title": title[:30],
            "summary": "상세 혜택 및 참여 방법은 링크를 확인하세요.",
            "category": "앱테크추천",
            "is_referral": False,
            "reward": "혜택 확인"
        }

def main():
    print("🚀 우회형 실시간 앱테크 자동 수집 파이프라인 시작...")
    
    scraped_items = scrape_naver_search()
    print(f"총 {len(scraped_items)}개의 게시글 수집 완료")

    new_count = 0
    for item in scraped_items:
        existing = supabase.table("events").select("id").eq("source_id", item["source_id"]).execute()
        if existing.data:
            continue

        parsed = clean_and_summarize(item["raw_title"], item["raw_content"])
        is_ref = parsed.get("is_referral", False)
        status = "pending" if is_ref else "active"

        row_data = {
            "title": parsed.get("title", item["raw_title"]),
            "summary": parsed.get("summary", ""),
            "category": parsed.get("category", "앱테크추천"),
            "reward": parsed.get("reward", "무료 혜택"),
            "is_referral": is_ref,
            "status": status,
            "source_id": item["source_id"],
            "url": item["url"]
        }

        supabase.table("events").insert(row_data).execute()
        print(f"✅ 신규 등록 완료 [{status}]: {row_data['title']}")
        new_count += 1
        time.sleep(1)

    print(f"🎉 작업 완료! 총 {new_count}개의 새로운 혜택이 추가되었습니다.")

if __name__ == "__main__":
    main()
