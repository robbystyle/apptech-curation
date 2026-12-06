
import os
import hashlib
import requests
from supabase import create_client

# Supabase 및 Gemini 설정 (환경 변수 또는 직접 입력)
SUPABASE_URL = "https://bowszbimobrplpjjduvi.supabase.co"
SUPABASE_KEY = "sb_publishable_Mk7cEHmeyPsTmhhYitHs_Q_LPexoRKz"
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "여기에_직접넣는다면_임시로입력")

db = create_client(SUPABASE_URL, SUPABASE_KEY)

def summarize_with_gemini(raw_text):
    """
    Gemini API를 활용해 원문에서 핵심 혜택, 참여 방법, 기간을 추출하고 
    추천인 코드가 필수인지 판단하는 함수
    """
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent?key={GEMINI_API_KEY}"
    
    prompt = f"""
    다음 앱테크 이벤트 원문을 분석해서 아래 JSON 형식으로만 정확하게 답변해줘. 마크다운(```)이나 다른 설명은 절대 쓰지 마.
    
    원문: {raw_text}
    
    출력 형식:
    {{
      "category": "오늘의퀴즈 또는 선착순혜택 또는 앱테크추천 또는 핫딜 중 하나",
      "title": "핵심만 담은 깔끔한 제목 (30자 이내)",
      "summary": "참여 방법 및 혜택 요약 (3줄 이내)",
      "reward": "받을 수 있는 혜택 (예: 5,000P 즉시 지급)",
      "period": "이벤트 기간 (예: ~12/31 또는 상시)",
      "needs_referral": true 또는 false (추천인 코드나 친구 초대 링크가 필수인 이벤트면 true, 아니면 false),
      "target_url": "원문에 포함된 링크 주소 (없으면 빈 문자열)"
    }}
    """
    
    payload = {"contents": [{"parts": [{"text": prompt}]}]}
    res = requests.post(url, json=payload)
    
    try:
        data = res.json()
        ai_response = data['candidates'][0]['content']['parts'][0]['text']
        # 혹시 모를 마크다운 기호 제거
        clean_json = ai_response.replace("```json", "").replace("```", "").strip()
        import json
        return json.loads(clean_json)
    except Exception as e:
        print("Gemini AI 파싱 에러:", e)
        return None

def run_crawler_pipeline():
    print("🚀 앱테크 자동 수집 및 AI 정제 파이프라인 시작...")
    
    # [테스트용 샘플 수집 데이터] (추후 실제 크롤러 코드로 확장할 영역)
    sample_scraped_items = [
        {
            "raw_title": "[토스] 행운퀴즈 정답 공유합니다",
            "raw_content": "토스 행운퀴즈 정답은 '줍줍타임'입니다. 선착순 1만명 10원 적립 [https://toss.im](https://toss.im)",
            "source_id": "toss_quiz_001"
        },
        {
            "raw_title": "OO페이 신규가입하고 5천원 받으세요 (추천인 필수)",
            "raw_content": "가입할 때 추천인 코드 입력하면 5천원 즉시 지급! 초대코드: CHERRY77 링크: [https://oopay.co.kr](https://oopay.co.kr)",
            "source_id": "oo_pay_002"
        }
    ]

    for item in sample_scraped_items:
        # 1. 중복 판별용 고유 해시 생성
        source_hash = hashlib.sha256(item['source_id'].encode()).hexdigest()
        
        # 이미 DB에 수집된 글인지 확인
        existing = db.from_("events").select("id").eq("source_hash", source_hash).execute()
        if existing.data:
            print(f"이미 등록된 중복 이벤트 스킵: {item['raw_title']}")
            continue

        # 2. Gemini AI 요약 및 정제 실행
        ai_result = summarize_with_gemini(item['raw_content'])
        if not ai_result:
            continue

        # 3. 추천인 필수 여부에 따라 상태(status) 자동 분기
        # 추천인이 필요하면 'pending'(승인 대기함), 아니면 'published'(즉시 게시)
        event_status = "pending" if ai_result.get("needs_referral", False) else "published"

        payload = {
            "category": ai_result.get("category", "앱테크추천"),
            "title": ai_result.get("title"),
            "summary": ai_result.get("summary"),
            "reward": ai_result.get("reward"),
            "period": ai_result.get("period"),
            "needs_referral": ai_result.get("needs_referral", False),
            "target_url": ai_result.get("target_url") or "[https://example.com](https://example.com)",
            "source_hash": source_hash,
            "status": event_status
        }

        # 4. Supabase DB에 저장
        res = db.from_("events").insert(payload).execute()
        print(f"✅ 등록 완료 [{event_status.upper()}]: {payload['title']}")

if __name__ == "__main__":
    run_crawler_pipeline()
  
