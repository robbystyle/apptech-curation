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

def scrape_apptech_web():
    """실시간 앱테크 및 퀴즈 정답이 올라오는 모바일 웹/블로그 검색 수집"""
    items = []
    # 실시간 퀴즈와 앱테크 이벤트가 집중적으로 올라오는 검색어 조합
    search_queries = [
        "토스 만보기 퀴즈 정답",
        "캐시워크 돈버는퀴즈 오늘정답",
        "앱테크 선착순 이벤트 적립"
    ]
    
    for query in search_queries:
        url = f"https://m.search.naver.com/search.naver?where=m_view&sm=mtb_jum&query={query}"
        try:
            res = requests.get(url, headers=HEADERS, timeout=10)
            soup = BeautifulSoup(res.text, 'html.parser')
            
            # 검색 결과의 각 문서 영역 추출
            posts = soup.select("div.detail_box")
            for post in posts[:5]:
                title_elem = post.select_one("a.api_txt_lines")
                if not title_elem:
                    continue
                
                title = title_elem.get_text(strip=True)
                link = title_elem.get("href", "#")
                
                # 본문 미리보기 텍스트 추출
                snippet_elem = post.select_one("div.dsc_txt")
                snippet = snippet_elem.get_text(strip=True) if snippet_elem else title
                
                # 너무 짧거나 무관한 글 스킵
                if len(title) < 4:
                    continue
                
                source_id = f"apptech_{hash(title)}"
                items.append({
                    "raw_title": title,
                    "raw_content": snippet,
                    "source_id": source_id,
                    "url": link
                })
        except Exception as e:
            print(f"수집 중 오류 발생 ({query}): {e}")
            
    return items

def clean_and_summarize(title: str, content: str):
    prompt = f"""
    다음은 실시간 앱테크/퀴즈 관련 정보입니다. 이 내용을 분석해서 웹앱에 올릴 JSON 형식으로만 답해주세요.
    제목: {title}
    내용: {content}
    
    반드시 아래 키를 가진 JSON으로만 응답하세요:
    - title: 핵심 혜택이나 정답이 한눈에 보이게 다듬은 제목 (25자 이내, 예: '토스 행운퀴즈 정답 총정리')
    - summary: 참여 방법 및 핵심 혜택 요약 (2줄 이내)
    - category: '오늘의퀴즈', '선착순혜택', '앱테크추천', '핫딜' 중 가장 어울리는 것 1개 선택
    - is_referral: 추천인 코드 입력이나 친구 초대 필수가 포함된 내용이면 true, 아니면 false
    - reward: 예상 혜택 금액이나 상품 (예: '10원~', '포인트 적립', '캐시백')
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
            "summary": "상세 참여 방법은 하단 링크에서 확인하세요.",
            "category": "앱테크추천",
            "is_referral": False,
            "reward": "혜택 확인"
        }

def main():
    print("🚀 진짜 앱테크/퀴즈 맞춤형 자동 수집 시작...")
    
    scraped_items = scrape_apptech_web()
    print(f"총 {len(scraped_items)}개의 앱테크 후보 글 발견")

    new_count = 0
    for item in scraped_items:
        # 중복 체크
        existing = supabase.table("events").select("id").eq("source_id", item["source_id"]).execute()
        if existing.data:
            continue

        # Gemini AI로 깔끔하게 정제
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

    print(f"🎉 작업 완료! 총 {new_count}개의 앱테크 혜택이 추가되었습니다.")

if __name__ == "__main__":
    main()
