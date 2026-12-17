const DEFAULT_SUPABASE_URL = "https://bowszbimobrplpjjduvi.supabase.co";
const DEFAULT_SUPABASE_ANON_KEY = "sb_publishable_Mk7cEHmeyPsTmhhYitHs_Q_LPexoRKz";
const DEFAULT_WEBAPP_BASE_URL = "https://apptech-curation.sunnythink7.workers.dev";
const DEFAULT_CHANNEL_URL = "https://t.me/my_apptech";
// 🧩 퀴즈·미션정답 카테고리 SSR 초기 카드 노출 여부 (index.html의 SHOW_QUIZ_CATEGORY와 동일하게 유지)
const SHOW_QUIZ_CATEGORY = false;

function isQuizCategory(cat) {
  const c = String(cat || "").trim();
  return c === "퀴즈·미션정답" || c === "quiz" || c === "오늘의퀴즈" || c === "퀴즈";
}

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
  const cleanBase = String(baseUrl || DEFAULT_WEBAPP_BASE_URL).replace(/\/$/, "");
  return `${cleanBase}/?event=${encodeURIComponent(String(eventId))}`;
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
    const channelUrl = (env.TELEGRAM_CHANNEL_URL || DEFAULT_CHANNEL_URL).trim();
    const webappBaseUrl = (env.WEBAPP_BASE_URL || DEFAULT_WEBAPP_BASE_URL).trim();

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

function escapeHtml(str) {
  if (!str) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/"/g, "&quot;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function getTodayKstStr() {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Seoul",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date());
}

function parseDateOnly(val) {
  if (!val) return "";
  return String(val).split("T")[0].trim();
}

function isExpiredDate(endDateVal, todayKstStr) {
  const dateOnly = parseDateOnly(endDateVal);
  if (!dateOnly) return false;
  return dateOnly < todayKstStr;
}

function calcDdayBadge(endDateVal, todayKstStr) {
  const dateOnly = parseDateOnly(endDateVal);
  if (!dateOnly) return "";
  const [ty, tm, td] = todayKstStr.split("-").map(Number);
  const [ey, em, ed] = dateOnly.split("-").map(Number);
  if (!ty || !ey) return "";

  const todayUtcMs = Date.UTC(ty, tm - 1, td);
  const endUtcMs = Date.UTC(ey, em - 1, ed);
  const diffDays = Math.round((endUtcMs - todayUtcMs) / 86400000);

  if (diffDays < 0) return "마감됨";
  if (diffDays === 0) return "오늘 마감";
  return `D-${diffDays}`;
}

function sortEventsDeadlineFirst(list) {
  return [...list].sort((a, b) => {
    const aDate = parseDateOnly(a.end_date);
    const bDate = parseDateOnly(b.end_date);

    if (aDate && bDate) {
      if (aDate !== bDate) return aDate < bDate ? -1 : 1;
    } else if (aDate && !bDate) {
      return -1;
    } else if (!aDate && bDate) {
      return 1;
    }

    const aCreated = Date.parse(a.created_at || 0) || 0;
    const bCreated = Date.parse(b.created_at || 0) || 0;
    return bCreated - aCreated;
  });
}

function renderCardHtml(item, todayKstStr) {
  const idStr = String(item.id || "");
  const catStr = String(item.category || "기타");
  const dateOnly = parseDateOnly(item.end_date);
  const createdMs = Date.parse(item.created_at || 0) || 0;

  let periodText = "상시 진행";
  let ddayHtml = "";
  if (dateOnly) {
    periodText = `~ ${dateOnly} 마감`;
    const ddayText = calcDdayBadge(dateOnly, todayKstStr);
    if (ddayText) {
      ddayHtml = `<span class="dday-badge">${escapeHtml(ddayText)}</span>`;
    }
  }

  const refCode = String(item.referral_code || "").trim();
  const hasRef = Boolean(refCode);
  const linkRel = hasRef ? "sponsored noopener noreferrer" : "noopener noreferrer";
  const targetHref = item.url || item.target_url || "#";

  const refHtml = hasRef
    ? `
      <div class="ref-box">
        <div class="ref-info">
          <span class="ref-label">추천코드:</span>
          <span class="ref-code">${escapeHtml(refCode)}</span>
        </div>
        <button type="button" class="btn-copy" data-code="${escapeHtml(refCode)}">코드 복사</button>
      </div>
    `
    : "";

  return `
    <article class="card" data-id="${escapeHtml(idStr)}" data-category="${escapeHtml(catStr)}" data-end-date="${escapeHtml(dateOnly)}" data-created-at="${createdMs}" data-has-ref="${hasRef ? "1" : "0"}">
      <div class="card-top">
        <span class="cat">${escapeHtml(catStr)}</span>
        <span class="period-wrap"><span class="period">${escapeHtml(periodText)}</span>${ddayHtml}</span>
      </div>
      <h2 class="title">${escapeHtml(item.title || "")}</h2>
      <div class="reward">${escapeHtml(item.reward || "")}</div>
      ${item.summary ? `<div class="summary">${escapeHtml(item.summary)}</div>` : ""}
      ${refHtml}
      <div class="btn-group">
        <a class="btn btn-link" href="${escapeHtml(targetHref)}" target="_blank" rel="${linkRel}">
          혜택 받으러 가기
        </a>
      </div>
    </article>
  `;
}

async function fetchActiveEventsForSsr(env) {
  const supabaseUrl = (env.SUPABASE_URL || DEFAULT_SUPABASE_URL).trim().replace(/\/$/, "");
  const apiKey = (env.SUPABASE_SERVICE_ROLE_KEY || env.SUPABASE_ANON_KEY || DEFAULT_SUPABASE_ANON_KEY).trim();

  const endpoint =
    `${supabaseUrl}/rest/v1/events` +
    `?select=*` +
    `&status=in.(active,published)` +
    `&order=created_at.desc`;

  const resp = await fetch(endpoint, {
    headers: {
      apikey: apiKey,
      Authorization: `Bearer ${apiKey}`,
    },
  });

  if (!resp.ok) {
    throw new Error(`Supabase 조회 실패 (${resp.status})`);
  }

  const rows = await resp.json();
  const todayKst = getTodayKstStr();
  const validRows = (Array.isArray(rows) ? rows : []).filter(
    (item) =>
      !isExpiredDate(item.end_date, todayKst) &&
      (SHOW_QUIZ_CATEGORY || !isQuizCategory(item.category))
  );
  return { items: sortEventsDeadlineFirst(validRows), todayKst };
}

async function handleMainSsr(request, env) {
  const cacheUrl = new URL(request.url);
  cacheUrl.search = "";
  const cacheKey = new Request(cacheUrl.toString(), { method: "GET" });
  const cache = caches.default;

  if (request.method === "GET") {
    const cachedResp = await cache.match(cacheKey);
    if (cachedResp) {
      return cachedResp;
    }
  }

  const assetReq = new Request(new URL("/index.html", request.url).toString(), request);
  const assetResp = await env.ASSETS.fetch(assetReq);
  let html = await assetResp.text();

  let feedInnerHtml = `<div class="empty">현재 게시된 이벤트가 없습니다.</div>`;
  try {
    const { items, todayKst } = await fetchActiveEventsForSsr(env);
    if (items.length > 0) {
      feedInnerHtml = items.map((item) => renderCardHtml(item, todayKst)).join("\n");
    }
  } catch (err) {
    feedInnerHtml = `<div class="empty">데이터 로딩 실패: ${escapeHtml(err.message || String(err))}</div>`;
  }

  html = html.replace(
    /<main class="feed" id="feed">[\s\S]*?<\/main>/,
    `<main class="feed" id="feed">\n${feedInnerHtml}\n</main>`
  );

  const response = new Response(html, {
    status: 200,
    headers: {
      "Content-Type": "text/html; charset=utf-8",
      "Cache-Control": "public, max-age=30, s-maxage=60",
    },
  });

  if (request.method === "GET") {
    await cache.put(cacheKey, response.clone());
  }

  return response;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (url.pathname === "/api/publish-notify") {
      return handlePublishNotify(request, env);
    }

    if (url.pathname === "/" || url.pathname === "/index.html") {
      return handleMainSsr(request, env);
    }

    const assetResp = await env.ASSETS.fetch(request);
    if (url.pathname === "/admin.html" || url.pathname === "/admin") {
      const headers = new Headers(assetResp.headers);
      headers.set("Cache-Control", "no-store, no-cache, must-revalidate");
      return new Response(assetResp.body, {
        status: assetResp.status,
        statusText: assetResp.statusText,
        headers,
      });
    }

    return assetResp;
  },
};
