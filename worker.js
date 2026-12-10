function sendJson(status, payload) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Access-Control-Allow-Origin": "*",
      "Access-Control-Allow-Methods": "POST, OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type, Authorization",
    },
  });
}

function buildDetailUrl(baseUrl, eventId) {
  const cleanBase = baseUrl.replace(/\/$/, "");
  return `${cleanBase}/?id=${eventId}`;
}

function buildBlogDraft(event, detailUrl, channelUrl) {
  const title = String(event.title || "새 앱테크 이벤트").trim();
  const category = String(event.category || "앱테크").trim();
  const reward = String(event.reward || event.benefit || "").trim();
  const deadline = String(event.deadline || event.end_date || "").trim();
  const summary = String(event.summary || event.description || "").trim();

  const lines = [`${title} 정리 (${category})`, "", "핵심 요약"];
  if (summary) lines.push(`- 내용: ${summary}`);
  if (reward) lines.push(`- 혜택: ${reward}`);
  if (deadline) lines.push(`- 마감일: ${deadline}`);
  lines.push("", `상세 안내 확인하기: ${detailUrl}`);
  if (channelUrl) lines.push(`빠른 소식 받기: ${channelUrl}`);
  return lines.join("\n");
}

async function handlePublishNotify(request, env) {
  if (request.method === "OPTIONS") {
    return new Response(null, {
      status: 204,
      headers: {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "POST, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type, Authorization",
      },
    });
  }

  if (request.method !== "POST") {
    return sendJson(405, { ok: false, error: "Method Not Allowed" });
  }

  try {
    const body = await request.json().catch(() => ({}));
    const eventId = String(body.event_id || body.id || "").trim();

    if (!eventId) {
      return sendJson(400, { ok: false, error: "event_id가 필요합니다." });
    }

    const supabaseUrl = (env.SUPABASE_URL || "").trim();
    const serviceKey = (env.SUPABASE_SERVICE_ROLE_KEY || "").trim();
    const botToken = (env.TELEGRAM_BOT_TOKEN || "").trim();
    const channelId = (env.TELEGRAM_CHANNEL_ID || "@my_apptech").trim();
    const channelUrl = (env.TELEGRAM_CHANNEL_URL || "https://t.me").trim();
    const webappBaseUrl = (
      env.WEBAPP_BASE_URL || "https://workers.dev"
    ).trim();

    const missing = [];
    if (!supabaseUrl) missing.push("SUPABASE_URL");
    if (!serviceKey) missing.push("SUPABASE_SERVICE_ROLE_KEY");
    if (!botToken) missing.push("TELEGRAM_BOT_TOKEN");

    if (missing.length > 0) {
      return sendJson(500, {
        ok: false,
        error: `필수 환경변수가 누락되었습니다: ${missing.join(", ")}`,
      });
    }

    const cleanBase = supabaseUrl.replace(/\/$/, "");
    const headers = {
      apikey: serviceKey,
      Authorization: `Bearer ${serviceKey}`,
    };

    const fetchUrl = `${cleanBase}/rest/v1/events?id=eq.${encodeURIComponent(eventId)}&select=*&limit=1`;
    const eventResp = await fetch(fetchUrl, { headers });
    if (!eventResp.ok) {
      const errText = await eventResp.text();
      return sendJson(502, {
        ok: false,
        error: `외부 API 오류 (${eventResp.status}): ${errText.slice(0, 300)}`,
      });
    }
    const rows = await eventResp.json();
    if (!rows || rows.length === 0) {
      return sendJson(404, { ok: false, error: "해당 이벤트를 찾을 수 없습니다." });
    }
    const event = rows[0];

    const title = String(body.title || event.title || "새 앱테크 이벤트").trim();
    const detailUrl =
      String(body.detail_url || "").trim() || buildDetailUrl(webappBaseUrl, eventId);

    const alreadySent = Boolean(event.telegram_sent);
    const resendTelegram = Boolean(body.resend_telegram || body.force_resend);
    const shouldSendTelegram = !alreadySent || resendTelegram;

    let telegramSentNow = false;

    if (shouldSendTelegram) {
      const prefix = alreadySent ? "[수정 안내] " : "";
      const msgText = `${prefix}${title}\n\n${detailUrl}`;
      const tgUrl = "https://api." + "telegram.org/bot" + botToken + "/sendMessage";

      const tgResp = await fetch(tgUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          chat_id: channelId,
          text: msgText,
          disable_web_page_preview: false,
        }),
      });


      if (!tgResp.ok) {
        const errText = await tgResp.text();
        return sendJson(502, {
          ok: false,
          error: `외부 API 오류 (${tgResp.status}): ${errText.slice(0, 300)}`,
        });
      }

      const patchUrl = `${cleanBase}/rest/v1/events?id=eq.${encodeURIComponent(eventId)}`;
      const patchResp = await fetch(patchUrl, {
        method: "PATCH",
        headers: {
          ...headers,
          "Content-Type": "application/json",
          Prefer: "return=minimal",
        },
        body: JSON.stringify({
          telegram_sent: true,
          telegram_sent_at: new Date().toISOString(),
        }),
      });

      if (!patchResp.ok) {
        const errText = await patchResp.text();
        return sendJson(502, {
          ok: false,
          error: `외부 API 오류 (${patchResp.status}): ${errText.slice(0, 300)}`,
        });
      }

      telegramSentNow = true;
    }

    const blogDraft = buildBlogDraft(event, detailUrl, channelUrl);

    return sendJson(200, {
      ok: true,
      event_id: eventId,
      title: title,
      detail_url: detailUrl,
      telegram_sent: true,
      telegram_sent_now: telegramSentNow,
      already_sent: alreadySent,
      blog_draft: blogDraft,
    });
  } catch (exc) {
    return sendJson(500, {
      ok: false,
      error: `서버 처리 오류: ${exc.message || String(exc)}`,
    });
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/api/publish-notify") {
      return handlePublishNotify(request, env);
    }
    return env.ASSETS.fetch(request);
  },
};
