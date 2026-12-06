import os
import json
import time
import requests
from bs4 import BeautifulSoup
import google.generativeai as genai
from supabase import create_client, Client

# 1. 환경 변수 로드
SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_SERVICE_ROLE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)
genai.configure(api_key=GEMINI_API_KEY)
model = genai.GenerativeModel('gemini-2.5-flash')

# 봇 차단 방지용 브라우저 헤더
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
}

# 앱테크 핵심 키워드 (이 단어가 포함된 글만 수집)
KEYWORDS = ["퀴즈", "정답", "포인트", "적립", "토스", "페이", "출석", "선착순", "증정", "무료", "이벤트", "원", "캐시"]

def is_apptech_related(title: str) -> bool:
    return any(kw in title for kw in KEYWORDS)

def scrape_ppomppu():
    """뽐뿌 앱테크/이벤트 게시판 최신글 수집"""
    items = []
    url = "https://www.ppomppu.co.kr/zboard/zboard.php?id=money"
    try:
        res = requests.get(url, headers=HEADERS, timeout=10)
        res.encoding = 'euc-kr'
        soup = BeautifulSoup(res.text, 'html.parser')
        
        rows = soup.select("tr.baseList")
        for row in rows[:15]:  # 최신 15개 확인
            title_tag = row.select_one("a.baseList-title")
            if not title_tag:
                continue
            title = title_tag.get_text(strip=True)
            href = title_tag.get("href", "")
            
            if not is_apptech_related(title):
                continue
                
            full_url = f"https://www.ppomppu.co.kr/zboard/{href}" if not href.startswith("http") else href
            # 고유 ID 추출
            source_id = f"ppomppu_{href.split('no=')[-1].split('&')[0]}" if "no=" in href else f"ppomppu_{hash(title)}"
            
            items.append({
                "raw_title": title,
                "raw_content": f"뽐뿌 재테크/앱테크 게시판 실시간 정보: {title}",
                "source_id": source_id,
                "url": full_url
            })
    except Exception as e:
        print(f"뽐뿌 수집 중 오류: {e}")
    return items

def scrape_clien():
    """클리앙 알뜰구매 게시판 최신글 수집"""
    items = []
    url = "https://www.clien.net/service/board/jirum"
    try:
        res = requests.get(url, headers=HEADERS, timeout=10)
        soup = BeautifulSoup(res.text, 'html.parser')
        
        rows = soup.select("div.list_item.symph_row")
        for row in rows[:15]:  # 최신 15개 확인
            title_tag = row.select_one("span.subject_fixed")
            link_tag = row.select_one("a.list_subject")
            if not title_tag or not link_tag:
                continue
            title = title_tag.get_text(strip=True)
            href = link_tag.get("href", "")
            
            if not is_apptech_related(title):
                continue
                
            full_url = f"https://www.clien.net{href}"
            post_no = href.split("/")[-1].split("?")[0]
            source_id = f"clien_{post_no}"
            
            items.append({
                "raw_title": title,
                "raw_content": f"클리앙 알뜰구매 실시간 혜택: {title}",
                "source_id": source_id,
                "url": full_url
            })
    except Exception as e:
        print(f"클리앙 수집 중 오류: {e}")
    return items

def clean_and_summarize(title: str, content: str):
    prompt = f"""
    다음 앱테크/혜택 게시글 제목과 내용을 분석해서 JSON 형식으로만 답해주세요.
    저작권 문제가 없도록 원문을 그대로 베끼지 말고 핵심 혜택 위주로 깔끔하게 새로 작성해주세요.
    
    원본 제목: {title}
    원본 내용: {content}
    
    반드시 아래 키를 가진 JSON으로만 응답하세요:
    - title: 핵심이 한눈에 들어오게 다듬은 제목 (25자 이내)
    - summary: 참여 방법 및 핵심 혜택 요약 (2줄 이내)
    - category: '오늘의퀴즈', '선착순혜택', '앱테크추천', '핫딜' 중 가장 어울리는 것 1개 선택
    - is_referral: 추천인 코드 입력, 친구 초대, 신규 가입 추천이 필수인 이벤트면 true, 아니면 false
    - reward: 예상 혜택 금액이나 상품 (예: '10원~', '3,000원', '포인트 적립', '할인 혜택')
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
        print(f"Gemini AI 요약 에러 (기본값 대체): {e}")
        return {
            "title": title[:30],
            "summary": "상세 혜택 및 참여 방법은 하단 링크를 통해 확인하세요.",
            "category": "앱테크추천",
            "is_referral": False,
            "reward": "혜택 확인"
        }

def main():
    print("🚀 실전 커뮤니티 앱테크 자동 수집 파이프라인 시작...")
    
    scraped_items = []
    scraped_items.extend(scrape_ppomppu())
    scraped_items.extend(scrape_clien())
    
    print(f"총 {len(scraped_items)}개의 키워드 일치 게시글 발견")

    new_count = 0
    for item in scraped_items:
        # 1. 중복 체크
        existing = supabase.table("events").select("id").eq("source_id", item["source_id"]).execute()
        if existing.data:
            continue

        # 2. Gemini AI 정제 및 카테고리 분류
        parsed = clean_and_summarize(item["raw_title"], item["raw_content"])
        
        # 3. 추천인 필수 여부에 따른 하이브리드 등록 (추천인 필수면 관리자 대기함 pending으로)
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
        
        # API 무료 할당량 보호를 위한 짧은 대기 (분당 호출 제한 방지)
        time.sleep(2)

    print(f"🎉 작업 완료! 총 {new_count}개의 새로운 혜택이 추가되었습니다.")

if __name__ == "__main__":
    main()
