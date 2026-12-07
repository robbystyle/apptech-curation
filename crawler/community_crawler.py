import os
import json
import time
import requests
from google import genai
from supabase import create_client, Client

SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_SERVICE_ROLE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
NCP_CLIENT_ID = os.environ.get("NCP_CLIENT_ID")
NCP_CLIENT_SECRET = os.environ.get("NCP_CLIENT_SECRET")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)
client = genai.Client(api_key=GEMINI_API_KEY)

def fetch_community_via_api():
    """추천인, 신규 가입 이벤트, 페이백 혜택 글 수집을 위한 확장된 키워드 검색"""
    items = []
    queries = [
        "앱테크 추천인", 
        "토스 초대 코드 혜택", 
        "신규 가입 이벤트 돈", 
        "페이백 이벤트 참여", 
        "출석체크 추천인 코드",
        "캐시워크 친구초대",
        "계좌 개설 이벤트 현금"
    ]
    
    headers = {
        "X-Ncp-Apigw-Api-Key-Id": NCP_CLIENT_ID,
        "X-Ncp-Apigw-Api-Key": NCP_CLIENT_SECRET
    }
    
    for query in queries:
        url = f"https://naverapihub.apigw.ntruss.com/search/v1/blog?query={requests.utils.quote(query)}&display=3&sort=date"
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
                        "post_url": link,
                        "source_id": f"comm_api_{hash(link)}"
                    })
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
    - title: 혜택 중심의 깔끔한 제목 (25자 이내)
    - summary: 참여 방법 및 혜택 요약 (2줄 이내)
    - category: '앱테크추천', '선착순혜택', '핫딜' 중 택1
    - reward: 예상 혜택 (예: '5,000원 지급', '현금 1만원', '포인트 적립')
    - referral_code: 본문에 추천인 코드나 초대 코드가 있으면 해당 코드 문자열만 정확히 추출. 없으면 null.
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
    except:
        return {"is_valid": False}

def main():
    print("🚀 2단계: 추천인 및 핫딜 크롤러 시작...")
    posts = fetch_community_via_api()
    new_count = 0

    for item in posts:
        existing = supabase.table("events").select("id").eq("source_id", item["source_id"]).execute()
        if existing.data:
            continue

        parsed = analyze_post(item["raw_title"], item["raw_content"], item["post_url"])
        if not parsed.get("is_valid", False):
            time.sleep(2)
            continue

        clean_title = parsed.get("title", item["raw_title"])
        
        # 중복 제목 체크
        title_check = supabase.table("events").select("id").eq("title", clean_title).execute()
        if title_check.data:
            continue

        ref_code = parsed.get("referral_code")
        row_data = {
            "title": clean_title,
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
        print(f"💰 추천인/핫딜 등록: {clean_title} (코드: {ref_code})")
        new_count += 1
        time.sleep(4)

    print(f"🎉 2단계 완료! {new_count}개의 혜택이 추가되었습니다.")

if __name__ == "__main__":
    main()
