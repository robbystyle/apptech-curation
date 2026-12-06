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

# 1. 상시 백업용 앱테크 데이터 (크롤링 차단/실패 시 비상 공급용)
BACKUP_ITEMS = [
    {
        "title": "토스 행운퀴즈 매일 참여 혜택",
        "summary": "매일 새로운 퀴즈 풀고 즉시 포인트 받아가세요.",
        "category": "오늘의퀴즈",
        "reward": "10원~",
        "is_referral": False,
        "source_id": "backup_toss_quiz_01",
        "url": "https://toss.im"
    },
    {
        "title": "캐시워크 돈버는퀴즈 상시 적립",
        "summary": "걸으면서 포인트 쌓고 퀴즈 정답으로 추가 적립!",
        "category": "앱테크추천",
        "reward": "포인트 적립",
        "is_referral": false,
        "source_id": "backup_cashwalk_02",
        "url": "https://cashwalk.io"
    },
    {
        "title": "신규 가입 즉시 지급 이벤트 모음",
        "summary": "다양한 금융/쇼핑 앱 신규 가입하고 혜택 챙기세요.",
        "category": "선착순혜택",
        "reward": "3,000원~",
        "is_referral": True,
        "source_id": "backup_signup_03",
        "url": "https://naver.com"
    }
]

def fetch_rss_feed():
    """공개 RSS 피드를 통한 차단 없는 실시간 수집"""
    items = []
    # 차단 없는 공개 RSS 검색 피드
    rss_url = "https://news.google.com/rss/search?q=%ED%86%A0%EC%8A%A4%ED%80%B4%EC%A6%88+%EC%95%B9%ED%85%8c%ED%81%AC&hl=ko&gl=KR&ceid=KR:ko"
    
    try:
        feed = feedparser.parse(rss_url)
        for entry in feed.entries[:10]:
            title = entry.title
            link = entry.link
            
            # 앱테크 관련 키워드가 포함된 경우만 허용
            if not any(kw in title for kw in ["퀴즈", "정답", "적립", "토ส", "포인트", "이벤트", "페이"]):
                continue
                
            source_id = f"rss_{entry.id if 'id' in entry else hash(title)}"
            items.append({
                "raw_title": title,
                "raw_content": f"실시간 앱테크 정보: {title}",
                "source_id": source_id,
                "url": link
            })
    except Exception as e:
        print(f"RSS 수집 중 오류: {e}")
    return items

def clean_and_summarize(title: str, content: str):
    prompt = f"""
    다음 앱테크/퀴즈 정보를 분석해서 JSON 형식으로만 답해주세요.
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
    print("🚀 스마트 자동 수집 파이프라인 시작 (백업 로직 탑재)...")
    
    # 1. 실시간 수집 시도
    scraped_items = fetch_rss_feed()
    print(f"총 {len(scraped_items)}개의 실시간 앱테크 글 발견")

    new_count = 0
    
    # 2. 실시간 수집된 데이터 처리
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
        print(f"✅ 신규 실시간 등록 완료 [{status}]: {row_data['title']}")
        new_count += 1
        time.sleep(1)

    # 3. 만약 수집된 글이 0개라면 백업 봇(안전장치) 발동!
    if len(scraped_items) == 0:
        print("⚠️ 실시간 수집된 항목이 없어 상시 백업 데이터를 불러옵니다.")
        for b_item in BACKUP_ITEMS:
            existing = supabase.table("events").select("id").eq("source_id", b_item["source_id"]).execute()
            if existing.data:
                continue
            
            supabase.table("events").insert({
                "title": b_item["title"],
                "summary": b_item["summary"],
                "category": b_item["category"],
                "reward": b_item["reward"],
                "is_referral": b_item["is_referral"],
                "status": "pending" if b_item["is_referral"] else "active",
                "source_id": b_item["source_id"],
                "url": b_item["url"]
            }).execute()
            print(f"🛡️ 백업 데이터 등록 완료: {b_item['title']}")
            new_count += 1

    print(f"🎉 작업 완료! 총 {new_count}개의 혜택이 업데이트되었습니다.")

if __name__ == "__main__":
    main()
