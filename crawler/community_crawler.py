import os
import json
import time
import requests
from bs4 import BeautifulSoup
from google import genai
from supabase import create_client, Client

SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_SERVICE_ROLE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)
client = genai.Client(api_key=GEMINI_API_KEY)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7"
}

def get_working_kr_proxy():
    """실시간 무료 한국(KR) IP 프락시를 찾아 연결 테스트 후 반환"""
    print("🔍 한국(KR) 우회 IP 탐색 중...")
    try:
        # 무료 한국 프락시 리스트 API 호출
        res = requests.get("https://api.proxyscrape.com/v2/?request=displayproxies&protocol=http&timeout=3000&country=KR&ssl=all&anonymity=all", timeout=10)
        proxy_list = [p.strip() for p in res.text.split("\r\n") if p.strip()]
        
        for proxy in proxy_list[:15]: # 상위 15개 중 작동하는 것 테스트
            proxies = {"http": f"http://{proxy}", "https": f"http://{proxy}"}
            try:
                test = requests.get("https://www.ppomppu.co.kr", proxies=proxies, headers=HEADERS, timeout=4)
                if test.status_code == 200:
                    print(f"✅ 한국 IP 우회 성공! ({proxy})")
                    return proxies
            except:
                continue
    except Exception as e:
        print(f"프락시 목록 조회 실패: {e}")
    
    print("⚠️ 작동하는 한국 프락시를 찾지 못했습니다. 다음 주기에 재시도합니다.")
    return None

def fetch_ppomppu_apptech(proxies):
    """한국 IP 프락시를 이용해 뽐뿌 앱테크/이벤트 게시판 최신글 수집"""
    items = []
    # 뽐뿌 재테크/앱테크 관련 게시판 (예: coupon 또는 재테크포럼)
    board_url = "https://www.ppomppu.co.kr/zboard/zboard.php?id=coupon"
    
    try:
        res = requests.get(board_url, proxies=proxies, headers=HEADERS, timeout=10)
        res.encoding = 'euc-kr' # 뽐뿌 인코딩 처리
        soup = BeautifulSoup(res.text, "html.parser")
        
        rows = soup.select("tr.baseList")
        for row in rows[:8]: # 최신 8개 글 확인
            title_tag = row.select_one("a.baseList-title")
            if not title_tag:
                continue
                
            title = title_tag.get_text(strip=True)
            href = title_tag.get("href", "")
            if not href.startswith("http"):
                post_url = "https://www.ppomppu.co.kr/zboard/" + href.lstrip("/")
            else:
                post_url = href

            # 본문 상세 내용 긁어오기
            try:
                post_res = requests.get(post_url, proxies=proxies, headers=HEADERS, timeout=8)
                post_res.encoding = 'euc-kr'
                post_soup = BeautifulSoup(post_res.text, "html.parser")
                content_div = post_soup.select_one("td.board-contents")
                content_text = content_div.get_text(" ", strip=True)[:800] if content_div else ""
                
                items.append({
                    "raw_title": title,
                    "raw_content": content_text,
                    "post_url": post_url,
                    "source_id": f"ppomppu_{hash(post_url)}"
                })
                time.sleep(1)
            except:
                continue
                
    except Exception as e:
        print(f"뽐뿌 크롤링 중 오류: {e}")
        
    return items

def analyze_community_post(title: str, content: str, post_url: str):
    """AI가 커뮤니티 글을 분석해 추천인 코드 및 돈 되는 혜택인지 판별"""
    prompt = f"""
    다음은 한국 커뮤니티(뽐뿌)의 이벤트/앱테크 게시글입니다. 내용을 분석해서 JSON으로만 응답하세요.
    제목: {title}
    본문: {content}
    원본링크: {post_url}
    
    규칙:
    - is_valid: 실제로 사용자에게 돈, 포인트, 기프티콘, 할인 등 금전적 혜택이 돌아가는 유용한 이벤트/핫딜/추천인 글이면 true. 단순 질문, 잡담, 끝난 이벤트, 광고성 스팸은 false.
    - title: 혜택을 한눈에 알 수 있는 매력적인 제목 (25자 이내)
    - summary: 참여 방법과 핵심 혜택 요약 (2~3줄 이내)
    - category: '앱테크추천', '핫딜', '선착순혜택' 중 가장 어울리는 것 하나 선택
    - reward: 예상 혜택 금액이나 상품 (예: '5,000원 지급', '네이버페이 3천원', '특가 할인')
    - referral_code: 본문에 친구초대 코드나 추천인 코드가 적혀 있다면 그 코드 문자열만 추출. 없으면 null.
    - target_url: 본문 안에 실제 이벤트 참여 외부 링크(예: 이벤트 페이지 URL)가 보이면 그것을 적고, 없으면 원본링크({post_url})를 그대로 사용할 것.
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
        print(f"AI 분석 에러: {e}")
        return {"is_valid": False}

def main():
    print("🚀 2단계: 커뮤니티 핫딜·추천인 크롤러 시작...")
    proxies = get_working_kr_proxy()
    if not proxies:
        return

    posts = fetch_ppomppu_apptech(proxies)
    new_count = 0

    for item in posts:
        existing = supabase.table("events").select("id").eq("source_id", item["source_id"]).execute()
        if existing.data:
            continue

        parsed = analyze_community_post(item["raw_title"], item["raw_content"], item["post_url"])
        if not parsed.get("is_valid", False):
            continue

        ref_code = parsed.get("referral_code")
        row_data = {
            "title": parsed.get("title", item["raw_title"]),
            "summary": parsed.get("summary", ""),
            "category": parsed.get("category", "앱테크추천"),
            "reward": parsed.get("reward", "혜택 지급"),
            "is_referral": bool(ref_code),
            "referral_code": ref_code,
            "status": "active",
            "source_id": item["source_id"],
            "url": parsed.get("target_url", item["post_url"])
        }

        supabase.table("events").insert(row_data).execute()
        print(f"💰 핫딜/추천인 등록 완료: {row_data['title']} (코드: {ref_code})")
        new_count += 1
        time.sleep(1)

    print(f"🎉 2단계 완료! {new_count}개의 핫딜/추천인 혜택이 추가되었습니다.")

if __name__ == "__main__":
    main()
      
