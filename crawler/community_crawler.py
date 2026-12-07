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
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 Mobile/15E148 Safari/604.1",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7"
}

def fetch_community_posts():
    """안정적인 모바일/웹 우회 경로를 통해 커뮤니티 핫딜·앱테크 글 수집"""
    items = []
    # 뽐뿌 모바일/웹 접근 경로
    target_urls = [
        "https://m.ppomppu.co.kr/new/bbs_list.php?id=coupon",
        "https://www.ppomppu.co.kr/zboard/zboard.php?id=coupon"
    ]
    
    html_text = ""
    for url in target_urls:
        try:
            res = requests.get(url, headers=HEADERS, timeout=10)
            if res.status_code == 200:
                res.encoding = 'euc-kr'
                html_text = res.text
                break
        except Exception as e:
            continue
            
    if not html_text:
        print("⚠️ 커뮤니티 접속 우회 경로 시도 실패. 다음 주기에 재시도합니다.")
        return items

    soup = BeautifulSoup(html_text, "html.parser")
    # 게시글 목록 파싱 (모바일 및 웹 구조 대응)
    rows = soup.select("tr.list_left, tr.baseList, li")
    
    for row in rows[:10]:
        title_tag = row.select_one("a.list_title, a.baseList-title, a")
        if not title_tag:
            continue
            
        title = title_tag.get_text(strip=True)
        href = title_tag.get("href", "")
        
        # 키워드 필터링 (앱테크, 추천인, 페이백, 핫딜 관련 글만 우선 선별)
        keywords = ["추천인", "코드", "이벤트", "페이백", "지급", "적립", "특가", "할인", "선착순"]
        if not any(kw in title for kw in keywords):
            continue
            
        if not href.startswith("http"):
            post_url = "https://m.ppomppu.co.kr/new/" + href.lstrip("./")
        else:
            post_url = href

        # 본문 가져오기
        try:
            post_res = requests.get(post_url, headers=HEADERS, timeout=8)
            post_res.encoding = 'euc-kr'
            post_soup = BeautifulSoup(post_res.text, "html.parser")
            content_div = post_soup.select_one("div.board_contents, td.board-contents, div.c_content")
            content_text = content_div.get_text(" ", strip=True)[:1000] if content_div else ""
            
            items.append({
                "raw_title": title,
                "raw_content": content_text,
                "post_url": post_url,
                "source_id": f"ppomppu_v2_{hash(post_url)}"
            })
            time.sleep(1)
        except:
            continue
            
    return items

def analyze_community_post(title: str, content: str, post_url: str):
    """AI가 커뮤니티 글을 분석해 추천인 코드 및 혜택 추출"""
    prompt = f"""
    다음은 커뮤니티(뽐뿌)의 앱테크 및 이벤트 게시글입니다. 내용을 분석해서 JSON으로만 응답하세요.
    제목: {title}
    본문: {content}
    원본링크: {post_url}
    
    규칙:
    - is_valid: 실제로 사용자에게 돈, 포인트, 기프티콘, 할인 등 금전적 혜택이 돌아가는 유용한 이벤트/핫딜/추천인 글이면 true. 단순 질문, 잡담, 끝난 이벤트, 광고성 스팸은 false.
    - title: 혜택을 한눈에 알 수 있는 깔끔한 제목 (25자 이내)
    - summary: 참여 방법과 핵심 혜택 요약 (2줄 이내)
    - category: '앱테크추천', '핫딜', '선착순혜택' 중 하나 선택
    - reward: 예상 혜택 금액이나 상품 (예: '5,000원 지급', '네이버페이 3천원')
    - referral_code: 본문에 친구초대 코드나 추천인 코드가 있다면 그 코드 문자열만 추출. 없으면 null.
    - target_url: 본문 안에 실제 이벤트 참여 외부 링크가 보이면 그것을 적고, 없으면 원본링크({post_url})를 사용할 것.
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
    print("🚀 2단계: 안정형 커뮤니티 핫딜·추천인 크롤러 시작...")
    posts = fetch_community_posts()
    new_count = 0

    for item in posts:
        existing = supabase.table("events").select("id").eq("source_id", item["source_id"]).execute()
        if existing.data:
            continue

        parsed = analyze_community_post(item["raw_title"], item["raw_content"], item["post_url"])
        if not parsed.get("is_valid", False):
            time.sleep(2)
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
        time.sleep(3) # API 분당 제한 방지

    print(f"🎉 2단계 완료! {new_count}개의 핫딜/추천인 혜택이 추가되었습니다.")

if __name__ == "__main__":
    main()
