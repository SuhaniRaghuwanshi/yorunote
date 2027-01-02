// ==========================================
// YoruNote — Shared Frontend Utilities
// ==========================================

const YORU_ICONS = {
  home: `<svg class="ico" viewBox="0 0 24 24"><path d="M3 10.5 12 3l9 7.5"/><path d="M5.5 9.5V20a1 1 0 0 0 1 1h11a1 1 0 0 0 1-1V9.5"/></svg>`,
  search: `<svg class="ico" viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>`,
  chat: `<svg class="ico" viewBox="0 0 24 24"><path d="M21 11.5a8.5 8.5 0 0 1-12.3 7.6L3 20.5l1.4-5.4A8.5 8.5 0 1 1 21 11.5Z"/></svg>`,
  bell: `<svg class="ico" viewBox="0 0 24 24"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9"/><path d="M13.7 21a2 2 0 0 1-3.4 0"/></svg>`,
  bookmark: `<svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M6 4a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v17l-6-4-6 4V4Z"/></svg>`,
  heart: `<svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M20.4 5.6a5.2 5.2 0 0 0-7.4 0L12 6.6l-1-1a5.2 5.2 0 0 0-7.4 7.4l1 1L12 21.4l7.4-7.4 1-1a5.2 5.2 0 0 0 0-7.4Z"/></svg>`,
  heartFill: `<svg class="ico ico-sm ico-fill" viewBox="0 0 24 24"><path d="M20.4 5.6a5.2 5.2 0 0 0-7.4 0L12 6.6l-1-1a5.2 5.2 0 0 0-7.4 7.4l1 1L12 21.4l7.4-7.4 1-1a5.2 5.2 0 0 0 0-7.4Z"/></svg>`,
  repost: `<svg class="ico ico-sm" viewBox="0 0 24 24"><path d="m17 2 4 4-4 4"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><path d="m7 22-4-4 4-4"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/></svg>`,
  reply: `<svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M21 11.5a8.4 8.4 0 0 1-12 7.5L3 20.5l1.4-5.3A8.5 8.5 0 1 1 21 11.5Z"/></svg>`,
  trash: `<svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/></svg>`,
  moon: `<svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M21 12.8A9 9 0 1 1 11.2 3 7 7 0 0 0 21 12.8Z"/></svg>`,
  sun: `<svg class="ico ico-sm" viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>`,
  sparkle: `<svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8L12 3Z"/></svg>`,
  send: `<svg class="ico ico-sm" viewBox="0 0 24 24"><path d="m22 2-7 20-4-9-9-4Z"/><path d="M22 2 11 13"/></svg>`,
  x: `<svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg>`,
  bookmarkFill: `<svg class="ico ico-sm ico-fill" viewBox="0 0 24 24"><path d="M6 4a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v17l-6-4-6 4V4Z"/></svg>`,
};

function escapeHtml(raw) {
  const div = document.createElement("div");
  div.textContent = raw == null ? "" : String(raw);
  return div.innerHTML;
}

function safeAvatarUrl(url) {
  if (!url || typeof url !== "string") return "/static/avatars/default.png";
  if (url.startsWith("/") || url.startsWith("https://") || url.startsWith("http://")) {
    return escapeHtml(url);
  }
  return "/static/avatars/default.png";
}

function formatNoteText(rawText) {
  const escaped = escapeHtml(rawText || "");
  return escaped
    .replace(/(#[a-zA-Z0-9_]+)/g, '<a class="hashtag" href="/explore?q=$1" onclick="event.stopPropagation();">$1</a>')
    .replace(/@([a-zA-Z0-9_.]{3,24})/g, '<a class="mention" href="/u/$1" onclick="event.stopPropagation();">@$1</a>');
}

function formatRelativeTime(sqliteUtc) {
  if (!sqliteUtc) return "";
  const iso = sqliteUtc.includes("T") ? sqliteUtc : sqliteUtc.replace(" ", "T") + "Z";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return String(sqliteUtc).slice(0, 16);
  const diffSec = Math.floor((Date.now() - date.getTime()) / 1000);
  if (diffSec < 45) return "just now";
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h`;
  const diffDay = Math.floor(diffHr / 24);
  if (diffDay < 7) return `${diffDay}d`;
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

// ==========================================
// TOASTS & CUSTOM CONFIRM MODAL
// ==========================================
function showToast(message, type = "info") {
  let stack = document.getElementById("toast-stack");
  if (!stack) {
    stack = document.createElement("div");
    stack.id = "toast-stack";
    stack.className = "toast-stack";
    document.body.appendChild(stack);
  }
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = message;
  stack.appendChild(el);
  setTimeout(() => {
    el.style.opacity = "0";
    el.style.transition = "opacity 0.25s ease";
    setTimeout(() => el.remove(), 260);
  }, 2900);
}

function askConfirm(title, bodyText, okLabel = "Confirm") {
  return new Promise((resolve) => {
    const backdrop = document.createElement("div");
    backdrop.className = "modal-backdrop open";
    backdrop.innerHTML = `
      <div class="card modal-card" style="max-width:360px;">
        <div class="modal-head">
          <h3 class="modal-title">${escapeHtml(title)}</h3>
        </div>
        <p style="color:var(--text-muted); font-size:0.9rem; margin:0 0 18px; line-height:1.5;">${escapeHtml(bodyText)}</p>
        <div style="display:flex; justify-content:flex-end; gap:9px;">
          <button class="btn btn-ghost btn-sm" id="cfm-cancel">Cancel</button>
          <button class="btn btn-danger btn-sm" id="cfm-ok">${escapeHtml(okLabel)}</button>
        </div>
      </div>
    `;
    document.body.appendChild(backdrop);
    const cleanup = (val) => {
      backdrop.remove();
      resolve(val);
    };
    backdrop.querySelector("#cfm-cancel").onclick = () => cleanup(false);
    backdrop.querySelector("#cfm-ok").onclick = () => cleanup(true);
    backdrop.addEventListener("click", (e) => {
      if (e.target === backdrop) cleanup(false);
    });
  });
}

// ==========================================
// SAFE FETCH WRAPPER (handles 401 cleanly)
// ==========================================
async function apiFetch(url, options = {}) {
  const opts = { credentials: "same-origin", ...options };
  const res = await fetch(url, opts);
  if (res.status === 401 && !url.startsWith("/api/login")) {
    window.location.href = "/auth";
    throw new Error("Session expired");
  }
  return res;
}

// ==========================================
// THEME TOGGLE (Light / Dark synced to DB)
// ==========================================
function syncThemeMeta(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  try { localStorage.setItem("yorunote_theme", theme); } catch (_) {}
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute("content", theme === "light" ? "#fdf7fb" : "#100d1a");
  document.querySelectorAll("[data-theme-label]").forEach((el) => {
    el.textContent = theme === "light" ? "Day mode" : "Night mode";
  });
  document.querySelectorAll("[data-theme-icon]").forEach((el) => {
    el.innerHTML = theme === "light" ? YORU_ICONS.sun : YORU_ICONS.moon;
  });
}

async function toggleAppTheme(persistToServer = true) {
  const current = document.documentElement.getAttribute("data-theme") || "dark";
  const next = current === "dark" ? "light" : "dark";
  syncThemeMeta(next);
  if (persistToServer) {
    try {
      await fetch("/api/settings/theme", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ theme: next }),
      });
    } catch (_) {}
  }
}

// ==========================================
// MODALS & COMPOSER
// ==========================================
function openModal(id) {
  const el = document.getElementById(id);
  if (el) el.classList.add("open");
}

function closeModal(id) {
  const el = document.getElementById(id);
  if (el) el.classList.remove("open");
}

document.addEventListener("click", (e) => {
  if (e.target.classList && e.target.classList.contains("modal-backdrop")) {
    e.target.classList.remove("open");
  }
});

// ==========================================
// POST CARD RENDERING & ACTIONS
// ==========================================
function buildPostCardHtml(p, currentUserId) {
  const avatar = safeAvatarUrl(p.avatar_url);
  const name = escapeHtml(p.username || p.user_handle);
  const handle = escapeHtml(p.user_handle);
  const moodHtml = p.mood ? `<span class="mood-badge">${escapeHtml(p.mood)}</span>` : "";
  const canDel = Number(p.user_id) === Number(currentUserId);
  const timeLabel = formatRelativeTime(p.created_at);

  return `
    <article class="card post-card" id="post-${p.id}">
      <a href="/u/${encodeURIComponent(p.user_handle)}" style="text-decoration:none;">
        <img class="avatar" src="${avatar}" alt="@${handle}" onerror="this.src='/static/avatars/default.png'" />
      </a>
      <div class="post-main">
        <div class="post-top">
          <a href="/u/${encodeURIComponent(p.user_handle)}" class="post-author">
            <span class="post-name">${name}</span>
            <span class="post-handle">@${handle}</span>
            <span class="post-time">· ${escapeHtml(timeLabel)}</span>
          </a>
          ${canDel ? `<button class="icon-btn" style="width:30px;height:30px;" title="Delete note" onclick="deletePost(${p.id})">${YORU_ICONS.trash}</button>` : ""}
        </div>
        ${moodHtml}
        <div class="post-content" onclick="if(event.target.tagName !== 'A') window.location.href='/p/${p.id}'">${formatNoteText(p.content)}</div>
        <div class="post-actions">
          <button class="act-btn reply" onclick="toggleComments(${p.id})" title="Replies">
            ${YORU_ICONS.reply}
            <span id="c-count-${p.id}">${Number(p.comment_count || 0)}</span>
          </button>
          <button class="act-btn repost ${p.reposted_by_me ? "active" : ""}" onclick="toggleRepost(${p.id}, this)" title="Echo">
            ${YORU_ICONS.repost}
            <span>${Number(p.repost_count || 0)}</span>
          </button>
          <button class="act-btn like ${p.liked_by_me ? "active" : ""}" onclick="toggleLike(${p.id}, this)" title="Like">
            <span class="like-ico">${p.liked_by_me ? YORU_ICONS.heartFill : YORU_ICONS.heart}</span>
            <span>${Number(p.like_count || 0)}</span>
          </button>
          <button class="act-btn bookmark ${p.bookmarked_by_me ? "active" : ""}" onclick="toggleBookmark(${p.id}, this)" title="Save note">
            <span class="bm-ico">${p.bookmarked_by_me ? YORU_ICONS.bookmarkFill : YORU_ICONS.bookmark}</span>
          </button>
        </div>

        <div class="comments-box" id="comments-box-${p.id}" style="display:none;">
          <div id="comments-list-${p.id}"></div>
          <form class="comment-compose" onsubmit="submitComment(event, ${p.id})">
            <input type="text" id="comment-input-${p.id}" maxlength="500" placeholder="Write a gentle reply..." />
            <button type="submit" class="btn btn-sm" id="comment-btn-${p.id}">Reply</button>
          </form>
        </div>
      </div>
    </article>
  `;
}

function renderPostList(posts, containerId, currentUserId, append = false) {
  const container = document.getElementById(containerId);
  if (!container) return;

  if (!posts.length && !append) {
    container.innerHTML = `
      <div class="card empty-state">
        <div style="color:var(--pink); display:flex; justify-content:center;">${YORU_ICONS.sparkle}</div>
        <div class="empty-title">Quiet sky right now</div>
        <div style="font-size:0.86rem;">Share the first soft note of tonight.</div>
      </div>`;
    return;
  }

  const html = posts.map((p) => buildPostCardHtml(p, currentUserId)).join("");
  if (append) {
    container.insertAdjacentHTML("beforeend", html);
  } else {
    container.innerHTML = html;
  }
}

async function toggleLike(postId, btn) {
  try {
    const res = await apiFetch(`/api/posts/${postId}/like`, { method: "POST" });
    if (!res.ok) return;
    const data = await res.json();
    btn.classList.toggle("active", data.liked);
    btn.querySelector(".like-ico").innerHTML = data.liked ? YORU_ICONS.heartFill : YORU_ICONS.heart;
    btn.querySelector("span:last-child").textContent = data.like_count;
  } catch (_) {
    showToast("Could not update like.", "error");
  }
}

async function toggleRepost(postId, btn) {
  try {
    const res = await apiFetch(`/api/posts/${postId}/repost`, { method: "POST" });
    if (!res.ok) return;
    const data = await res.json();
    btn.classList.toggle("active", data.reposted);
    btn.querySelector("span").textContent = data.repost_count;
    showToast(data.reposted ? "Echoed to the night wall" : "Echo removed", "success");
  } catch (_) {
    showToast("Could not update echo.", "error");
  }
}

async function toggleBookmark(postId, btn) {
  try {
    const res = await apiFetch(`/api/posts/${postId}/bookmark`, { method: "POST" });
    if (!res.ok) return;
    const data = await res.json();
    btn.classList.toggle("active", data.bookmarked);
    btn.querySelector(".bm-ico").innerHTML = data.bookmarked ? YORU_ICONS.bookmarkFill : YORU_ICONS.bookmark;
    showToast(data.bookmarked ? "Saved to your bookmarks" : "Removed from bookmarks", "success");
  } catch (_) {
    showToast("Could not update bookmark.", "error");
  }
}

async function deletePost(postId) {
  const ok = await askConfirm("Delete this note?", "Once deleted, this note and its replies cannot be recovered.", "Delete");
  if (!ok) return;
  try {
    const res = await apiFetch(`/api/posts/${postId}`, { method: "DELETE" });
    if (res.ok) {
      const card = document.getElementById(`post-${postId}`);
      if (card) card.remove();
      showToast("Note deleted", "success");
      if (window.location.pathname === `/p/${postId}`) {
        window.location.href = "/feed";
      }
    } else {
      const err = await res.json();
      showToast(err.detail || "Could not delete note.", "error");
    }
  } catch (_) {
    showToast("Network error while deleting.", "error");
  }
}

async function toggleComments(postId) {
  const box = document.getElementById(`comments-box-${postId}`);
  if (!box) return;
  if (box.style.display === "none") {
    box.style.display = "block";
    await loadComments(postId);
  } else {
    box.style.display = "none";
  }
}

async function loadComments(postId) {
  const list = document.getElementById(`comments-list-${postId}`);
  if (!list) return;
  try {
    const res = await apiFetch(`/api/posts/${postId}/comments`);
    if (!res.ok) {
      list.innerHTML = `<div style="font-size:0.84rem; color:var(--text-muted);">Replies unavailable.</div>`;
      return;
    }
    const comments = await res.json();
    const cCount = document.getElementById(`c-count-${postId}`);
    if (cCount) cCount.textContent = comments.length;

    if (!comments.length) {
      list.innerHTML = `<div style="font-size:0.84rem; color:var(--text-muted); padding:4px 2px;">No replies yet. Say something kind.</div>`;
      return;
    }

    list.innerHTML = comments
      .map((c) => `
        <div class="comment-item" id="comment-${c.id}">
          <a href="/u/${encodeURIComponent(c.user_handle)}">
            <img class="avatar avatar-sm" src="${safeAvatarUrl(c.avatar_url)}" alt="@${escapeHtml(c.user_handle)}" onerror="this.src='/static/avatars/default.png'" />
          </a>
          <div class="comment-body">
            <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
              <a href="/u/${encodeURIComponent(c.user_handle)}" style="font-weight:700; text-decoration:none; font-size:0.84rem;">${escapeHtml(c.username || c.user_handle)}</a>
              <span style="font-size:0.75rem; color:var(--text-muted);">@${escapeHtml(c.user_handle)} · ${escapeHtml(formatRelativeTime(c.created_at))}</span>
            </div>
            <div style="margin-top:3px;">${formatNoteText(c.content)}</div>
          </div>
          ${c.can_delete ? `<button class="icon-btn" style="width:28px;height:28px;" title="Delete reply" onclick="deleteComment(${c.id}, ${postId})">${YORU_ICONS.trash}</button>` : ""}
        </div>
      `)
      .join("");
  } catch (_) {
    list.innerHTML = `<div style="font-size:0.84rem; color:var(--danger);">Failed to load replies.</div>`;
  }
}

async function submitComment(event, postId) {
  if (event) event.preventDefault();
  const input = document.getElementById(`comment-input-${postId}`);
  const btn = document.getElementById(`comment-btn-${postId}`);
  if (!input) return;
  const content = input.value.trim();
  if (!content) return;

  if (btn) btn.disabled = true;
  try {
    const res = await apiFetch(`/api/posts/${postId}/comments`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content }),
    });
    if (res.ok) {
      input.value = "";
      await loadComments(postId);
    } else {
      const err = await res.json();
      showToast(err.detail || "Could not send reply.", "error");
    }
  } catch (_) {
    showToast("Network error while replying.", "error");
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function deleteComment(commentId, postId) {
  const ok = await askConfirm("Delete reply?", "This reply will be removed permanently.", "Delete");
  if (!ok) return;
  try {
    const res = await apiFetch(`/api/comments/${commentId}`, { method: "DELETE" });
    if (res.ok) {
      await loadComments(postId);
      showToast("Reply deleted", "success");
    }
  } catch (_) {
    showToast("Could not delete reply.", "error");
  }
}

// Follow helper (used on suggested cards & search results)
async function toggleFollowUser(targetId, btn) {
  if (btn) btn.disabled = true;
  try {
    const res = await apiFetch(`/api/users/${targetId}/follow`, { method: "POST" });
    if (!res.ok) return;
    const data = await res.json();
    if (btn) {
      btn.textContent = data.following ? "Following" : "Follow";
      btn.className = data.following ? "btn btn-ghost btn-sm" : "btn btn-sm";
    }
    const fCount = document.getElementById("profile-followers-count");
    if (fCount && btn && btn.dataset.profile === "true") {
      fCount.textContent = data.followers_count;
    }
  } catch (_) {
    showToast("Could not update follow status.", "error");
  } finally {
    if (btn) btn.disabled = false;
  }
}

// Quick Modal Composer (sidebar button / mobile FAB)
async function submitModalNote(event) {
  event.preventDefault();
  const input = document.getElementById("modal-note-input");
  const moodEl = document.getElementById("modal-note-mood");
  const btn = document.getElementById("modal-note-submit");
  const content = (input?.value || "").trim();
  if (!content) return;

  btn.disabled = true;
  try {
    const res = await apiFetch("/api/posts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content, mood: moodEl?.value || "" }),
    });
    if (res.ok) {
      input.value = "";
      if (moodEl) moodEl.value = "";
      closeModal("compose-modal");
      showToast("Shared to the night wall", "success");
      if (typeof window.onNoteCreated === "function") {
        window.onNoteCreated();
      } else {
        window.location.href = "/feed";
      }
    } else {
      const err = await res.json();
      showToast(err.detail || "Could not post note.", "error");
    }
  } catch (_) {
    showToast("Network error while posting.", "error");
  } finally {
    btn.disabled = false;
  }
}

// Right sidebar widgets (Trending + Suggested Souls)
async function loadRightSidebarWidgets() {
  const tagsBox = document.getElementById("rail-trending-tags");
  const sugBox = document.getElementById("rail-suggested-users");

  if (tagsBox) {
    try {
      const res = await apiFetch("/api/trending/hashtags");
      if (res.ok) {
        const tags = await res.json();
        tagsBox.innerHTML = tags.length
          ? tags
              .map(
                (t) => `
            <a class="trend-item" href="/explore?q=${encodeURIComponent(t.tag)}">
              <span class="trend-tag">${escapeHtml(t.tag)}</span>
              <span class="trend-count">${t.count} note${t.count === 1 ? "" : "s"}</span>
            </a>`
              )
              .join("")
          : `<div style="font-size:0.84rem; color:var(--text-muted);">No trending tags yet.</div>`;
      }
    } catch (_) {}
  }

  if (sugBox) {
    try {
      const res = await apiFetch("/api/users/suggested");
      if (res.ok) {
        const users = await res.json();
        sugBox.innerHTML = users.length
          ? users
              .map(
                (u) => `
            <div class="user-row">
              <a href="/u/${encodeURIComponent(u.user_handle)}">
                <img class="avatar avatar-sm" src="${safeAvatarUrl(u.avatar_url)}" alt="@${escapeHtml(u.user_handle)}" onerror="this.src='/static/avatars/default.png'" />
              </a>
              <a href="/u/${encodeURIComponent(u.user_handle)}" class="user-row-info">
                <div class="user-row-name">${escapeHtml(u.username || u.user_handle)}</div>
                <div class="user-row-handle">@${escapeHtml(u.user_handle)}</div>
              </a>
              <button class="btn btn-sm" onclick="toggleFollowUser(${u.id}, this)">Follow</button>
            </div>`
              )
              .join("")
          : `<div style="font-size:0.84rem; color:var(--text-muted);">You're connected with everyone here.</div>`;
      }
    } catch (_) {}
  }
}

// Refresh notification badge count subtly
async function refreshUnreadBadge() {
  try {
    const res = await fetch("/api/notifications/unread-count", {
      credentials: "same-origin",
    });
    if (!res.ok) return;
    const data = await res.json();
    const count = Number(data.count || 0);
    document.querySelectorAll("[data-notif-badge]").forEach((el) => {
      if (count > 0) {
        el.textContent = count > 99 ? "99+" : String(count);
        el.classList.remove("hidden");
      } else {
        el.classList.add("hidden");
      }
    });
  } catch (_) {}
}

// Subtle floating pastel ambient glow dots
function initAmbientDots() {
  if (document.querySelector(".ambient-dots")) return;
  const wrap = document.createElement("div");
  wrap.className = "ambient-dots";
  const spots = [
    { left: "8%", top: "18%", size: 8, color: "var(--pink)", dur: "9s" },
    { left: "88%", top: "14%", size: 10, color: "var(--sky)", dur: "11s" },
    { left: "16%", top: "76%", size: 7, color: "var(--sky)", dur: "13s" },
    { left: "82%", top: "72%", size: 9, color: "var(--pink)", dur: "10s" },
    { left: "50%", top: "88%", size: 6, color: "var(--lavender)", dur: "12s" },
  ];
  wrap.innerHTML = spots
    .map(
      (s) =>
        `<span class="sparkle-dot" style="left:${s.left};top:${s.top};width:${s.size}px;height:${s.size}px;background:${s.color};animation-duration:${s.dur};"></span>`
    )
    .join("");
  document.body.prepend(wrap);
}

// Global init on authenticated pages
document.addEventListener("DOMContentLoaded", () => {
  initAmbientDots();
  const theme = document.documentElement.getAttribute("data-theme") || "dark";
  syncThemeMeta(theme);
  if (document.getElementById("rail-trending-tags") || document.getElementById("rail-suggested-users")) {
    loadRightSidebarWidgets();
  }
  if (document.querySelector("[data-notif-badge]")) {
    setInterval(refreshUnreadBadge, 30000);
  }
});
