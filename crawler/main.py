import os
import json
import time
import feedparser
import google.generativeai as genai
from supabase import create_client, Client

SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_SERVICE_ROLE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)
genai.configure(api_key=GEMINI_API_KEY)
model = genai.GenerativeModel('gemini-2.5-flash')

def fetch_rss_feed():
    """구글 뉴스 RSS를 통한 차단 없는 실시간 앱테크/퀴즈 수집"""
    items = []
    # 구글 뉴스 RSS 검색 URL (앱테크, 토스퀴즈 등 실시간 모니터링)
    rss_url = "https://news.google.com/rss/search?q=%EC%앱테크+%ED%86%A0%EC%8A%A4%ED%80%B4%EC%A6%88+%EC%9D%B4%EB%B2%A5%ED%8A%B8&hl=ko&gl=KR&ceid=KR:ko"
    
    # 만약 위 URL이 복잡하다면 기본 RSS 피드 활용
    fallback_url = "https://news.google.com/rss/search?q=%EC%95%B9%ED%85%8c%ED%81%AC&hl=ko&gl=KR&ceid=KR:ko"
    
    try:
        feed = feedparser.parse(rss_url)
        if not feed.entries:
            feed = feedparser.parse(fallback_url)
            
        for entry in feed.entries[:10]:
            title = entry.title
            link = entry.link
            source_id = f"rss_{entry.id if 'id' in entry else hash(title)}"
            
            items.append({
                "raw_title": title,
                "raw_content": f"뉴스/웹 피드 실시간 수집 내용: {title}",
                "source_id": source_id,
                "url": link
            })
    except Exception as e:
        print(f"RSS 수집 중 오류: {e}")
    return items

def clean_and_summarize(title: str, content: str):
    prompt = f"""
    다음 앱테크/혜택 관련 소식을 분석해서 JSON 형식으로만 답해주세요.
    제목: {title}
    내용: {content}
    
    반드시 아래 키를 가진 JSON으로만 응답하세요:
    - title: 핵심이 한눈에 들어오게 다듬은 제목 (25자 이내)
    - summary: 참여 방법 및 핵심 혜택 요약 (2줄 이내)
    - category: '오늘의퀴즈', '선착순혜택', '앱테크추천', '핫딜' 중 하나 선택
    - is_referral: 추천인 코드 입력이나 친구 초대 필수가 포함된 내용이면 true, 아니면 false
    - reward: 예상 혜택 금액이나 상품 (예: '10원', '3,000원', '포인트')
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
            "summary": "상세 내용은 링크를 통해 확인해 주세요.",
            "category": "앱테크추천",
            "is_referral": False,
            "reward": "혜택 확인"
        }

def main():
    print("🚀 RSS 기반 차단 없는 앱테크 자동 수집 파이프라인 시작...")
    
    scraped_items = fetch_rss_feed()
    print(f"총 {len(scraped_items)}개의 피드 항목 수집 완료")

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
