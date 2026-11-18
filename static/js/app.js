function formatFeelingText(rawText) {
  const div = document.createElement("div");
  div.textContent = rawText;
  const escaped = div.innerHTML;
  return escaped.replace(/(#[a-zA-Z0-9_]+)/g, '<span class="hashtag" onclick="searchTag(\'$1\')">$1</span>');
}

function searchTag(tag) {
  window.location.href = `/feed?tab=explore&q=${encodeURIComponent(tag)}`;
}

function renderPostList(posts, containerId, currentUserId) {
  const container = document.getElementById(containerId);
  if (!container) return;

  if (!posts.length) {
    container.innerHTML = `<div class="card" style="text-align:center; color:var(--text-muted);">No feelings shared yet... 🌙</div>`;
    return;
  }

  container.innerHTML = posts.map(p => `
    <div class="card" id="post-${p.id}">
      <div class="post-header">
        <a href="/u/${p.user_handle}" class="post-handle">@${p.user_handle}</a>
        <div style="display:flex; align-items:center; gap:10px;">
          <span style="font-size:0.78rem; color:var(--text-muted);">${p.created_at.slice(0, 16)}</span>
          ${p.user_id === currentUserId ? `<button onclick="deletePost(${p.id})" title="Delete feeling" style="background:none; border:none; color:var(--danger); cursor:pointer; font-weight:700;">✕</button>` : ''}
        </div>
      </div>

      <div class="post-content">${formatFeelingText(p.content)}</div>

      <div class="post-actions">
        <button class="action-chip ${p.liked_by_me ? 'liked' : ''}" onclick="toggleLike(${p.id}, this)">
          <span>${p.liked_by_me ? '🩷' : '🤍'}</span>
          <span class="like-count">${p.like_count}</span>
        </button>
        <button class="action-chip" onclick="toggleComments(${p.id})">
          <span>💬</span>
          <span id="c-count-${p.id}">${p.comment_count}</span>
        </button>
      </div>

      <div class="comments-box" id="comments-box-${p.id}" style="display:none;">
        <div id="comments-list-${p.id}"></div>
        <div style="display:flex; gap:8px; margin-top:10px;">
          <input type="text" id="comment-input-${p.id}" placeholder="Write a gentle reply..." />
          <button class="btn" onclick="submitComment(${p.id})">Send</button>
        </div>
      </div>
    </div>
  `).join("");
}

async function toggleLike(postId, btn) {
  const res = await fetch(`/api/posts/${postId}/like`, { method: "POST" });
  if (res.ok) {
    const data = await res.json();
    btn.classList.toggle("liked", data.liked);
    btn.children[0].textContent = data.liked ? "🩷" : "🤍";
    btn.children[1].textContent = data.like_count;
  }
}

async function deletePost(postId) {
  if (!confirm("Are you sure you want to delete this feeling?")) return;
  const res = await fetch(`/api/posts/${postId}`, { method: "DELETE" });
  if (res.ok) {
    document.getElementById(`post-${postId}`).remove();
  }
}

async function toggleComments(postId) {
  const box = document.getElementById(`comments-box-${postId}`);
  if (box.style.display === "none") {
    box.style.display = "block";
    await loadComments(postId);
  } else {
    box.style.display = "none";
  }
}

async function loadComments(postId) {
  const res = await fetch(`/api/posts/${postId}/comments`);
  const comments = await res.json();
  const list = document.getElementById(`comments-list-${postId}`);
  document.getElementById(`c-count-${postId}`).textContent = comments.length;

  if (!comments.length) {
    list.innerHTML = `<div style="font-size:0.85rem; color:var(--text-muted); margin-bottom:6px;">No comments yet.</div>`;
    return;
  }

  list.innerHTML = comments.map(c => {
    const safeDiv = document.createElement("div");
    safeDiv.textContent = c.content;
    return `
      <div class="comment-item" id="comment-${c.id}">
        <div>
          <a href="/u/${c.user_handle}" class="post-handle" style="font-size:0.83rem;">@${c.user_handle}</a>
          <div style="font-size:0.9rem; margin-top:3px;">${safeDiv.innerHTML}</div>
        </div>
        ${c.can_delete ? `<button onclick="deleteComment(${c.id}, ${postId})" style="background:none; border:none; color:var(--danger); cursor:pointer; font-size:0.85rem;">Delete</button>` : ''}
      </div>
    `;
  }).join("");
}

async function submitComment(postId) {
  const input = document.getElementById(`comment-input-${postId}`);
  const content = input.value.trim();
  if (!content) return;

  const res = await fetch(`/api/posts/${postId}/comments`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content })
  });
  if (res.ok) {
    input.value = "";
    await loadComments(postId);
  }
}

async function deleteComment(commentId, postId) {
  const res = await fetch(`/api/comments/${commentId}`, { method: "DELETE" });
  if (res.ok) {
    await loadComments(postId);
  }
}