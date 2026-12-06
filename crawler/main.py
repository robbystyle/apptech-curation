import os
import google.generativeai as genai
from supabase import create_client, Client

# 1. 환경 변수 로드
SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_SERVICE_ROLE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

# Supabase 클라이언트 초기화
supabase: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)

# Gemini AI 초기화
genai.configure(api_key=GEMINI_API_KEY)
model = genai.GenerativeModel('gemini-1.5-flash')

def clean_and_summarize(title: str, content: str):
    prompt = f"""
    다음 앱테크 이벤트 게시글을 분석해서 JSON 형식으로만 답해주세요.
    제목: {title}
    내용: {content}
    
    반드시 아래 키를 가진 JSON으로만 응답하세요:
    - title: 깔끔하게 다듬은 제목
    - summary: 핵심 혜택 요약 (2줄 이내)
    - category: 'toss', 'attendance', 'invite', 'quiz' 중 하나
    - is_referral: 추천인이 필수로 들어가거나 초대코드가 필요한 이벤트면 true, 아니면 false
    - reward: 예상 혜택 (예: '10원', '5,000원')
    """
    try:
        response = model.generate_content(prompt)
        text = response.text.strip()
        # 혹시 마크다운 코드블록(```json ... ```)이 포함되어 있다면 제거
        if text.startswith("```"):
            text = text.split("```")[1]
            if text.startswith("json"):
                text = text[4:]
            text = text.strip()
        
        import json
        return json.loads(text)
    except Exception as e:
        print(f"Gemini AI 파싱 에러 (기본값 대체): {e}")
        # AI 에러 발생 시 기본값 반환
        return {
            "title": title,
            "summary": content[:50],
            "category": "toss",
            "is_referral": False,
            "reward": "확인필요"
        }

def main():
    print("🚀 앱테크 자동 수집 및 AI 정제 파이프라인 시작...")
    
    # 테스트용 수집 데이터
    sample_scraped_items = [
        {
            "raw_title": "[토스] 행운퀴즈 실시간 정답 공유",
            "raw_content": "토스 행운퀴즈 정답은 '줍줍타임'입니다. 선착순 1만명 10원 적립 https://toss.im",
            "source_id": "toss_quiz_002"
        }
    ]

    for item in sample_scraped_items:
        # 중복 체크 (source_id 기준)
        existing = supabase.table("events").select("id").eq("source_id", item["source_id"]).execute()
        if existing.data:
            print(f"이미 존재하는 항목 스킵: {item['source_id']}")
            continue

        # AI 정제
        parsed = clean_and_summarize(item["raw_title"], item["raw_content"])
        
        # 하이브리드 등록 시스템: 추천인 필수면 pending, 아니면 active
        status = "pending" if parsed.get("is_referral", False) else "active"

        # Supabase 저장 데이터 구성
        row_data = {
            "title": parsed.get("title", item["raw_title"]),
            "summary": parsed.get("summary", ""),
            "category": parsed.get("category", "toss"),
            "reward": parsed.get("reward", "무료"),
            "is_referral": parsed.get("is_referral", False),
            "status": status,
            "source_id": item["source_id"],
            "url": "https://toss.im"
        }

        res = supabase.table("events").insert(row_data).execute()
        print(f"DB 저장 완료: {row_data['title']} (상태: {status})")

if __name__ == "__main__":
    main()
