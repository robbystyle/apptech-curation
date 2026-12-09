from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
import json
import os
import httpx


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _send_json(handler: BaseHTTPRequestHandler, status_code: int, payload: dict) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status_code)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
    handler.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
    handler.end_headers()
    handler.wfile.write(body)


def _fetch_event(client: httpx.Client, supabase_url: str, service_key: str, event_id: str) -> dict | None:
    url = f"{supabase_url.rstrip('/')}/rest/v1/events"
    headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
    }
    params = {
        "id": f"eq.{event_id}",
        "select": "*",
        "limit": "1",
    }
    resp = client.get(url, headers=headers, params=params, timeout=15.0)
    resp.raise_for_status()
    rows = resp.json()
    if not rows:
        return None
    return rows[0]


def _mark_telegram_sent(client: httpx.Client, supabase_url: str, service_key: str, event_id: str) -> None:
    url = f"{supabase_url.rstrip('/')}/rest/v1/events"
    headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
        "Content-Type": "application/json",
        "Prefer": "return=minimal",
    }
    params = {"id": f"eq.{event_id}"}
    data = {
        "telegram_sent": True,
        "telegram_sent_at": datetime.now(timezone.utc).isoformat(),
    }
    resp = client.patch(url, headers=headers, params=params, json=data, timeout=15.0)
    resp.raise_for_status()


def _send_telegram(client: httpx.Client, bot_token: str, channel_id: str, text: str) -> dict:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {
        "chat_id": channel_id,
        "text": text,
        "disable_web_page_preview": False,
    }
    resp = client.post(url, json=payload, timeout=15.0)
    resp.raise_for_status()
    return resp.json()


def _build_detail_url(base_url: str, event: dict, event_id: str) -> str:
    clean_base = base_url.rstrip("/")
    return f"{clean_base}/?id={event_id}"


def _build_blog_draft(event: dict, detail_url: str, channel_url: str) -> str:
    title = str(event.get("title") or "새 앱테크 이벤트").strip()
    category = str(event.get("category") or "앱테크").strip()
    reward = str(event.get("reward") or event.get("benefit") or "").strip()
    deadline = str(event.get("deadline") or event.get("end_date") or "").strip()
    summary = str(event.get("summary") or event.get("description") or "").strip()

    lines = [
        f"{title} 정리 ({category})",
        "",
        "핵심 요약",
    ]
    if summary:
        lines.append(f"- 내용: {summary}")
    if reward:
        lines.append(f"- 혜택: {reward}")
    if deadline:
        lines.append(f"- 마감일: {deadline}")
    lines.extend([
        "",
        f"상세 안내 확인하기: {detail_url}",
    ])
    if channel_url:
        lines.append(f"빠른 소식 받기: {channel_url}")
    return "\n".join(lines)


class handler(BaseHTTPRequestHandler):
    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self) -> None:
        try:
            content_length = int(self.headers.get("Content-Length") or "0")
            raw_body = self.rfile.read(content_length) if content_length > 0 else b"{}"
            body = json.loads(raw_body.decode("utf-8"))

            event_id = str(body.get("event_id") or body.get("id") or "").strip()
            if not event_id:
                _send_json(self, 400, {"ok": False, "error": "event_id가 필요합니다."})
                return

            supabase_url = _env("SUPABASE_URL")
            service_key = _env("SUPABASE_SERVICE_ROLE_KEY")
            bot_token = _env("TELEGRAM_BOT_TOKEN")
            channel_id = _env("TELEGRAM_CHANNEL_ID", "@my_apptech")
            channel_url = _env("TELEGRAM_CHANNEL_URL", "https://t.me/my_apptech")
            webapp_base_url = _env("WEBAPP_BASE_URL", "https://apptech-curation.vercel.app")

            missing = [
                k for k, v in {
                    "SUPABASE_URL": supabase_url,
                    "SUPABASE_SERVICE_ROLE_KEY": service_key,
                    "TELEGRAM_BOT_TOKEN": bot_token,
                }.items()
                if not v
            ]
            if missing:
                _send_json(
                    self,
                    500,
                    {"ok": False, "error": f"필수 환경변수가 누락되었습니다: {', '.join(missing)}"},
                )
                return

            with httpx.Client() as client:
                event = _fetch_event(client, supabase_url, service_key, event_id)
                if not event:
                    _send_json(self, 404, {"ok": False, "error": "해당 이벤트를 찾을 수 없습니다."})
                    return

                title = str(
                    body.get("title")
                    or event.get("title")
                    or "새 앱테크 이벤트"
                ).strip()
                detail_url = _build_detail_url(webapp_base_url, event, event_id)
                already_sent = bool(event.get("telegram_sent"))

                telegram_sent_now = False
                                resend_telegram = bool(
                    body.get("resend_telegram") or body.get("force_resend")
                )
                should_send_telegram = (not already_sent) or resend_telegram

                telegram_sent_now = False
                if should_send_telegram:
                    prefix = "[수정 안내] " if already_sent else ""
                    msg_text = f"{prefix}{title}\n\n{detail_url}"
                    _send_telegram(client, bot_token, channel_id, msg_text)
                    _mark_telegram_sent(client, supabase_url, service_key, event_id)
                    telegram_sent_now = True

                blog_draft = _build_blog_draft(event, detail_url, channel_url)

                _send_json(
                    self,
                    200,
                    {
                        "ok": True,
                        "event_id": event_id,
                        "title": title,
                        "detail_url": detail_url,
                        "telegram_sent": True,
                        "telegram_sent_now": telegram_sent_now,
                        "already_sent": already_sent,
                        "blog_draft": blog_draft,
                    },
                )


                blog_draft = _build_blog_draft(event, detail_url, channel_url)

                _send_json(
                    self,
                    200,
                    {
                        "ok": True,
                        "event_id": event_id,
                        "title": title,
                        "detail_url": detail_url,
                        "telegram_sent": True,
                        "telegram_sent_now": telegram_sent_now,
                        "already_sent": already_sent,
                        "blog_draft": blog_draft,
                    },
                )
        except httpx.HTTPStatusError as exc:
            _send_json(
                self,
                502,
                {
                    "ok": False,
                    "error": f"외부 API 오류 ({exc.response.status_code}): {exc.response.text[:300]}",
                },
            )
        except Exception as exc:
            _send_json(
                self,
                500,
                {"ok": False, "error": f"서버 처리 오류: {str(exc)}"},
            )
