import os
import json
import time
import requests
import google.generativeai as genai
from supabase import create_client, Client

SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_SERVICE_ROLE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

# 네이버 클라우드 플랫폼(NCP) API HUB 전용 시크릿 변수명 매핑
NCP_CLIENT_ID = os.environ.get("NCP_CLIENT_ID")
NCP_CLIENT_SECRET = os.environ.get("NCP_CLIENT_SECRET")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)
genai.configure(api_key=GEMINI_API_KEY)
model = genai.GenerativeModel('gemini-2.5-flash')

def fetch_naver_api_hub():
    """네이버 클라우드 플랫폼 API HUB를 통한 실시간 앱테크/퀴즈 수집"""
    items = []
    queries = ["토스 행운퀴즈 정답", "캐시워크 돈버는퀴즈", "앱테크 선착순 이벤트"]
    
    # 네이버 클라우드 API HUB 인증 헤더 (NCP 기준)
    headers = {
        "X-Ncp-Apigw-Api-Key-Id": NCP_CLIENT_ID,
        "X-Ncp-Apigw-Api-Key": NCP_CLIENT_SECRET
    }
    
    for query in queries:
        url = f"https://naverapihub.apigw.ntruss.com/search/v1/blog?query={requests.utils.quote(query)}&display=10&sort=date"
        try:
            res = requests.get(url, headers=headers, timeout=10)
            if res.status_code == 200:
                data = res.json()
                for post in data.get("items", []):
                    title = post["title"].replace("<b>", "").replace("</b>", "").replace("&quot;", "\"")
                    description = post["description"].replace("<b>", "").replace("</b>", "").replace("&quot;", "\"")
                    link = post["link"]
                    
                    source_id = f"naver_hub_{hash(link)}"
                    items.append({
                        "raw_title": title,
                        "raw_content": description,
                        "source_id": source_id,
                        "url": link
                    })
            else:
                print(f"네이버 API HUB 호출 에러 ({query}): status code {res.status_code}")
                print(res.text) # 에러 상세 내용 출력
        except Exception as e:
            print(f"수집 중 오류 발생: {e}")
            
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
    print("🚀 네이버 API HUB 기반 실시간 자동 수집 시작...")
    
    scraped_items = fetch_naver_api_hub()
    print(f"총 {len(scraped_items)}개의 검색 결과 수집 완료")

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

    print(f"🎉 작업 완료! 총 {new_count}개의 새로운 혜택이 업데이트되었습니다.")

if __name__ == "__main__":
    main()
