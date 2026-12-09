import os
import re
from datetime import datetime, timezone
from typing import Optional
import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHANNEL_ID = os.getenv("TELEGRAM_CHANNEL_ID", "@my_apptech").strip()
TELEGRAM_CHANNEL_URL = os.getenv("TELEGRAM_CHANNEL_URL", "https://t.me/my_apptech").strip()
WEBAPP_BASE_URL = os.getenv("WEBAPP_BASE_URL", "").strip().rstrip("/")
SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # 운영 시 실제 관리자 페이지 출처로 제한 권장
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class NotifyRequest(BaseModel):
    event_id: str
    title: str
    summary: str = ""
    reward: Optional[str] = ""
    referral_code: Optional[str] = ""
    detail_url: Optional[str] = ""


def make_summary(text: str, limit: int = 200) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[:limit].rstrip() + "..."


def build_blog_post(
    title: str,
    summary: str,
    reward: str,
    referral_code: str,
    detail_url: str,
) -> str:
    short_summary = make_summary(summary, limit=200)
    lines = [f"[{title}]", ""]

    if reward:
        lines.append(f"🎁 혜택: {reward}")
    if short_summary:
        lines.append(f"📝 참여 요약: {short_summary}")
    if referral_code:
        lines.append(f"🔑 추천인 코드: {referral_code}")

    lines.extend([
        "",
        "자세한 내용과 참여 방법은 웹앱 상세페이지에서 확인해 보세요.",
        f"👉 상세페이지 바로가기: {detail_url}",
        "",
        "빠른 앱테크·이벤트 소식은 텔레그램 채널에서도 받아보실 수 있습니다.",
        f"📣 텔레그램 채널: {TELEGRAM_CHANNEL_URL}",
        "",
        "#앱테크 #이벤트 #추천인 #혜택정보",
    ])
    return "\n".join(lines)


async def send_telegram_channel_message(text: str) -> None:
    if not TELEGRAM_BOT_TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN 환경변수가 설정되지 않았습니다.")

    api_url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            api_url,
            json={
                "chat_id": TELEGRAM_CHANNEL_ID,
                "text": text,
                "disable_web_page_preview": False,
            },
        )
        data = resp.json()
        if resp.status_code != 200 or not data.get("ok"):
            raise RuntimeError(f"텔레그램 발송 실패: {data}")


@app.post("/api/admin/events/publish-notify")
async def publish_and_notify(req: NotifyRequest):
    if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
        raise HTTPException(status_code=500, detail="Supabase 서버 환경변수가 누락되었습니다.")

    clean_title = req.title.strip()
    if not clean_title:
        raise HTTPException(status_code=400, detail="제목이 비어 있습니다.")

    detail_url = (req.detail_url or "").strip()
    if not detail_url:
        base = WEBAPP_BASE_URL or "https://example.com"
        detail_url = f"{base}/?id={req.event_id}"

    headers = {
        "apikey": SUPABASE_SERVICE_ROLE_KEY,
        "Authorization": f"Bearer {SUPABASE_SERVICE_ROLE_KEY}",
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(timeout=10.0) as client:
        # 1. 현재 DB의 telegram_sent 상태 조회 (중복 발송 방지)
        res = await client.get(
            f"{SUPABASE_URL}/rest/v1/events?id=eq.{req.event_id}&select=id,telegram_sent",
            headers=headers,
        )
        rows = res.json()
        if not rows:
            raise HTTPException(status_code=404, detail="대상 이벤트를 찾을 수 없습니다.")

        already_sent = bool(rows[0].get("telegram_sent", False))
        telegram_status = "skipped_already_sent"

        # 2. 아직 발송되지 않은 글일 때만 텔레그램 발송
        if not already_sent:
            tg_text = f"{clean_title}\n\n{detail_url}"
            await send_telegram_channel_message(tg_text)

            patch_res = await client.patch(
                f"{SUPABASE_URL}/rest/v1/events?id=eq.{req.event_id}",
                headers=headers,
                json={
                    "telegram_sent": True,
                    "telegram_sent_at": datetime.now(timezone.utc).isoformat(),
                },
            )
            if patch_res.status_code not in (200, 204):
                raise HTTPException(status_code=500, detail="telegram_sent 플래그 저장 실패")

            telegram_status = "sent"

    blog_text = build_blog_post(
        title=clean_title,
        summary=(req.summary or "").strip(),
        reward=(req.reward or "").strip(),
        referral_code=(req.referral_code or "").strip(),
        detail_url=detail_url,
    )

    return {
        "ok": True,
        "event_id": req.event_id,
        "detail_url": detail_url,
        "telegram_status": telegram_status,
        "blog_post": blog_text,
    }

