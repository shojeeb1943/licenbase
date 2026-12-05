"""Local Admin Panel for reviewing, editing, previewing, and publishing LicenBase blog drafts.

Zero external dependencies (pure Python stdlib + self-contained HTML/CSS/JS).
Run:
    python admin.py
Then open:
    http://127.0.0.1:8080
"""
from __future__ import annotations

import argparse
import hmac
import json
import mimetypes
import os
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import blog_store  # noqa: E402
from blog_posts import POSTS  # noqa: E402

HOST = os.environ.get("LICENBASE_ADMIN_HOST", "127.0.0.1")
PORT = int(os.environ.get("LICENBASE_ADMIN_PORT", "8080"))
ADMIN_TOKEN = os.environ.get("LICENBASE_ADMIN_TOKEN", "").strip()


def _extract_token(handler: BaseHTTPRequestHandler) -> str:
    auth = handler.headers.get("Authorization", "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return handler.headers.get("X-Admin-Token", "").strip()


def _is_authorized(handler: BaseHTTPRequestHandler, *, require_token: bool = False) -> bool:
    if not ADMIN_TOKEN:
        return not require_token
    provided = _extract_token(handler)
    return bool(provided) and hmac.compare_digest(provided, ADMIN_TOKEN)


def _require_auth(handler: BaseHTTPRequestHandler, *, always_require: bool = False) -> bool:
    """Return True if authorized; otherwise send 401/503 JSON and return False."""
    if always_require and not ADMIN_TOKEN:
        _json_response(handler, 503, {"ok": False, "error": "LICENBASE_ADMIN_TOKEN is not configured"})
        return False
    if not _is_authorized(handler, require_token=always_require):
        handler.send_response(401)
        handler.send_header("WWW-Authenticate", 'Bearer realm="LicenBase Admin"')
        body = json.dumps({"ok": False, "error": "Unauthorized: invalid or missing token"}).encode("utf-8")
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
        return False
    return True


def _json_response(handler: BaseHTTPRequestHandler, status: int, data: dict | list) -> None:
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _read_json_body(handler: BaseHTTPRequestHandler) -> dict:
    length = int(handler.headers.get("Content-Length", "0"))
    raw = handler.rfile.read(length) if length > 0 else b"{}"
    return json.loads(raw.decode("utf-8"))


def _save_and_validate_draft(payload: dict, *, default_source: str = "human") -> tuple[int, dict]:
    """Validate slug, save optional SVG + draft JSON, and return (http_status, body)."""
    post = payload.get("post", payload)
    if not isinstance(post, dict):
        return 400, {"ok": False, "error": "Payload must be a post object or contain 'post'"}

    diagram_svg = payload.get("diagram_svg")
    source = str(payload.get("source", post.get("_meta", {}).get("source", default_source)))
    notes = str(payload.get("notes", post.get("_meta", {}).get("notes", "")))

    slug = str(post.get("slug", "")).strip()
    if not blog_store.SLUG_RE.fullmatch(slug):
        return 400, {"ok": False, "error": "slug must be lowercase-hyphenated (a-z, 0-9, -)"}

    if diagram_svg is not None and str(diagram_svg).strip():
        blog_store.ensure_dirs()
        (blog_store.DRAFTS_DIR / f"{slug}-1.svg").write_text(
            str(diagram_svg).strip() + "\n", encoding="utf-8", newline="\n"
        )

    blog_store.save_draft(post, diagram_svg=None, source=source, notes=notes)
    existing_slugs = {p["slug"] for p in POSTS}
    errs, warns = blog_store.validate_post(post, check_draft_images=True, existing_slugs=existing_slugs)
    return 200, {"ok": True, "slug": slug, "errors": errs, "warnings": warns}


class AdminHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        # Keep terminal clean; only log API actions or errors
        if args and str(args[0]).startswith(("POST", "DELETE")):
            super().log_message(fmt, *args)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/health":
            _json_response(self, 200, {"ok": True, "token_required": bool(ADMIN_TOKEN)})
            return

        if path == "/api/bot/guidelines":
            if not _require_auth(self, always_require=True):
                return
            _json_response(
                self,
                200,
                {
                    "ok": True,
                    "allowed_categories": list(blog_store.ALLOWED_CATEGORIES),
                    "allowed_icons": list(blog_store.ALLOWED_ICONS),
                    "products": blog_store.list_products(),
                    "required_fields": list(blog_store.REQUIRED_FIELDS),
                    "rules": {
                        "word_count_min": 700,
                        "sections": "4-9 <section class='space-y-4'> blocks with <h2>, no <h1> in body",
                        "images": "At least 1 <img src='/assets/img/blog/<slug>-1.svg' ...> (pass diagram_svg to auto-save)",
                        "product_links": "At least 2 links to different product pages (e.g. href='/cpanel-license')",
                    },
                },
            )
            return

        if path == "/":
            html_bytes = ADMIN_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html_bytes)))
            self.end_headers()
            self.wfile.write(html_bytes)
            return

        if path == "/api/drafts":
            if not _require_auth(self):
                return
            published_json = [p.stem for p in sorted(blog_store.POSTS_DIR.glob("*.json"))] if blog_store.POSTS_DIR.exists() else []
            _json_response(
                self,
                200,
                {
                    "drafts": blog_store.list_drafts(),
                    "published_json": published_json,
                    "products": blog_store.list_products(),
                    "categories": list(blog_store.ALLOWED_CATEGORIES),
                    "icons": list(blog_store.ALLOWED_ICONS),
                },
            )
            return

        if path.startswith("/api/draft/"):
            if not _require_auth(self):
                return
            slug = unquote(path[len("/api/draft/"):]).strip("/")
            data = blog_store.load_draft(slug)
            if not data:
                _json_response(self, 404, {"error": "Draft not found"})
                return
            svg_path = blog_store.DRAFTS_DIR / f"{slug}-1.svg"
            diagram_svg = svg_path.read_text(encoding="utf-8") if svg_path.exists() else ""
            existing_slugs = {p["slug"] for p in POSTS}
            errs, warns = blog_store.validate_post(data, check_draft_images=True, existing_slugs=existing_slugs)
            words = blog_store.word_count(str(data.get("body", "")))
            _json_response(
                self,
                200,
                {
                    "post": data,
                    "diagram_svg": diagram_svg,
                    "errors": errs,
                    "warnings": warns,
                    "words": words,
                },
            )
            return

        if path.startswith("/assets/img/blog/"):
            fname = Path(unquote(path[len("/assets/img/blog/"):])).name
            candidate = blog_store.DRAFTS_DIR / fname
            if not candidate.exists():
                candidate = blog_store.BLOG_IMG_DIR / fname
            if candidate.exists() and candidate.is_file():
                ctype, _ = mimetypes.guess_type(str(candidate))
                data = candidate.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", ctype or "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

        self.send_error(404, "Not found")

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/bot/post":
            if not _require_auth(self, always_require=True):
                return
            try:
                payload = _read_json_body(self)
            except Exception as exc:
                _json_response(self, 400, {"ok": False, "error": f"Invalid JSON: {exc}"})
                return

            status, res = _save_and_validate_draft(payload, default_source="bot")
            if status != 200:
                _json_response(self, status, res)
                return

            if res["errors"]:
                _json_response(
                    self,
                    400,
                    {
                        "ok": False,
                        "status": "validation_failed",
                        "slug": res["slug"],
                        "errors": res["errors"],
                        "warnings": res["warnings"],
                    },
                )
                return

            if bool(payload.get("publish", False)):
                git_push = bool(payload.get("git_push", False))
                ok, output = blog_store.publish_draft(res["slug"], git_push=git_push)
                _json_response(
                    self,
                    200 if ok else 400,
                    {
                        "ok": ok,
                        "status": "published" if ok else "publish_failed",
                        "slug": res["slug"],
                        "warnings": res["warnings"],
                        "output": output,
                    },
                )
                return

            _json_response(
                self,
                200,
                {
                    "ok": True,
                    "status": "draft_saved",
                    "slug": res["slug"],
                    "warnings": res["warnings"],
                },
            )
            return

        if path == "/api/draft":
            if not _require_auth(self):
                return
            try:
                payload = _read_json_body(self)
            except Exception as exc:
                _json_response(self, 400, {"error": f"Invalid JSON: {exc}"})
                return

            status, res = _save_and_validate_draft(payload, default_source="human")
            _json_response(self, status, res)
            return

        if path.startswith("/api/publish/"):
            if not _require_auth(self):
                return
            slug = unquote(path[len("/api/publish/"):]).strip("/")
            try:
                payload = _read_json_body(self)
            except Exception:
                payload = {}
            git_push = bool(payload.get("git_push", False))
            ok, output = blog_store.publish_draft(slug, git_push=git_push)
            _json_response(self, 200 if ok else 400, {"ok": ok, "output": output})
            return

        _json_response(self, 404, {"error": "Unknown endpoint"})

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/draft/"):
            if not _require_auth(self):
                return
            slug = unquote(path[len("/api/draft/"):]).strip("/")
            deleted = blog_store.delete_draft(slug)
            _json_response(self, 200 if deleted else 404, {"ok": deleted})
            return
        _json_response(self, 404, {"error": "Unknown endpoint"})


ADMIN_HTML = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>LicenBase Blog Admin</title>
  <style>
    :root {
      --bg: #0f172a; --panel: #1e293b; --panel-2: #111827; --border: #334155;
      --text: #f1f5f9; --muted: #94a3b8; --brand: #3b82f6; --brand-h: #2563eb;
      --ok: #10b981; --warn: #f59e0b; --err: #ef4444;
    }
    * { box-sizing: border-box; }
    body { margin: 0; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; background: var(--bg); color: var(--text); height: 100vh; display: flex; flex-direction: column; }
    header { display: flex; align-items: center; justify-content: space-between; padding: 12px 20px; background: var(--panel-2); border-bottom: 1px solid var(--border); }
    header h1 { margin: 0; font-size: 16px; font-weight: 700; display: flex; align-items: center; gap: 10px; }
    .pill { font-size: 11px; padding: 2px 8px; border-radius: 999px; background: #1d4ed8; color: #dbeafe; font-weight: 600; }
    .layout { display: grid; grid-template-columns: 300px 1fr; flex: 1; min-height: 0; }
    aside { background: var(--panel-2); border-right: 1px solid var(--border); display: flex; flex-direction: column; min-height: 0; }
    .aside-head { padding: 14px; border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; }
    .draft-list { overflow-y: auto; flex: 1; padding: 8px; }
    .draft-item { padding: 10px 12px; border-radius: 8px; cursor: pointer; border: 1px solid transparent; margin-bottom: 6px; }
    .draft-item:hover { background: var(--panel); }
    .draft-item.active { background: var(--panel); border-color: var(--brand); }
    .draft-title { font-size: 13px; font-weight: 600; margin-bottom: 4px; line-height: 1.3; }
    .draft-meta { font-size: 11px; color: var(--muted); display: flex; justify-content: space-between; align-items: center; }
    .badge { font-size: 10px; font-weight: 700; padding: 2px 6px; border-radius: 4px; text-transform: uppercase; }
    .badge.ok { background: rgba(16,185,129,.15); color: var(--ok); }
    .badge.err { background: rgba(239,68,68,.15); color: var(--err); }
    main { display: flex; flex-direction: column; min-height: 0; overflow: hidden; }
    .toolbar { padding: 12px 20px; background: var(--panel); border-bottom: 1px solid var(--border); display: flex; flex-wrap: wrap; gap: 10px; align-items: center; justify-content: space-between; }
    .tabs { display: flex; gap: 6px; }
    button { border: 1px solid var(--border); background: var(--panel-2); color: var(--text); padding: 7px 12px; border-radius: 7px; font-size: 13px; font-weight: 600; cursor: pointer; }
    button:hover { border-color: var(--muted); }
    button.primary { background: var(--brand); border-color: var(--brand); color: #fff; }
    button.primary:hover { background: var(--brand-h); }
    button.success { background: var(--ok); border-color: var(--ok); color: #052e16; }
    button.danger { background: rgba(239,68,68,.15); border-color: var(--err); color: #fca5a5; }
    button.tab.active { background: var(--brand); border-color: var(--brand); }
    button:disabled { opacity: .5; cursor: not-allowed; }
    .content { flex: 1; overflow-y: auto; padding: 20px; }
    .card { background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 16px; margin-bottom: 16px; }
    .checks-err { color: #fca5a5; font-size: 13px; margin: 4px 0; }
    .checks-warn { color: #fcd34d; font-size: 13px; margin: 4px 0; }
    .checks-ok { color: #6ee7b7; font-size: 13px; font-weight: 600; }
    .preview-article { background: #ffffff; color: #1e293b; border-radius: 12px; padding: 28px 32px; max-width: 820px; line-height: 1.7; }
    .preview-article h1 { font-size: 30px; line-height: 1.2; color: #0f172a; margin-top: 0; }
    .preview-article h2 { font-size: 22px; color: #0f172a; margin-top: 28px; }
    .preview-article img { max-width: 100%; height: auto; border-radius: 10px; border: 1px solid #e2e8f0; }
    .preview-article table { width: 100%; border-collapse: collapse; margin: 16px 0; font-size: 14px; }
    .preview-article th, .preview-article td { border: 1px solid #e2e8f0; padding: 8px 10px; text-align: left; }
    .grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
    label { display: block; font-size: 12px; font-weight: 600; color: var(--muted); margin-bottom: 5px; }
    input, select, textarea { width: 100%; background: var(--panel-2); border: 1px solid var(--border); color: var(--text); border-radius: 7px; padding: 8px 10px; font-size: 13px; font-family: inherit; }
    textarea.mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; }
    .counter { font-size: 11px; float: right; color: var(--muted); }
    .counter.bad { color: var(--err); }
    pre.log { background: #020617; color: #cbd5e1; padding: 14px; border-radius: 8px; font-size: 12px; overflow-x: auto; white-space: pre-wrap; max-height: 300px; }
    .empty { text-align: center; color: var(--muted); padding: 60px 20px; }
    .faq-box { border-top: 1px solid #e2e8f0; margin-top: 24px; padding-top: 16px; }
    .faq-q { font-weight: 700; color: #0f172a; margin: 10px 0 4px; }
  </style>
</head>
<body>
  <header>
    <h1>LicenBase Blog Admin <span class="pill">Draft → Publish</span></h1>
    <div style="font-size:12px;color:var(--muted)" id="stats">Loading...</div>
  </header>

  <div class="layout">
    <aside>
      <div class="aside-head">
        <strong style="font-size:13px">Pending Drafts</strong>
        <button class="primary" onclick="newDraft()">+ New</button>
      </div>
      <div class="draft-list" id="draftList"></div>
    </aside>

    <main>
      <div class="toolbar" id="toolbar" style="display:none">
        <div class="tabs">
          <button class="tab active" id="tabPreviewBtn" onclick="switchTab('preview')">Preview &amp; SEO</button>
          <button class="tab" id="tabEditBtn" onclick="switchTab('edit')">Edit Fields</button>
        </div>
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
          <label style="display:flex;align-items:center;gap:6px;margin:0;cursor:pointer;font-size:12px;color:var(--text)">
            <input type="checkbox" id="gitPushChk" style="width:auto" /> Git commit &amp; push
          </label>
          <button onclick="saveCurrent()">Save Draft</button>
          <button class="danger" onclick="deleteCurrent()">Delete</button>
          <button class="success" id="publishBtn" onclick="publishCurrent()">Approve &amp; Publish</button>
        </div>
      </div>

      <div class="content" id="mainContent">
        <div class="empty">Select a bot draft on the left, or click <strong>+ New</strong> to create one.</div>
      </div>
    </main>
  </div>

<script>
let state = { drafts: [], products: [], categories: [], icons: [], currentSlug: null, currentData: null, tab: 'preview' };

async function apiFetch(url, options = {}) {
  const headers = Object.assign({}, options.headers || {});
  const saved = sessionStorage.getItem('lb_admin_token');
  if (saved) headers['Authorization'] = 'Bearer ' + saved;
  let res = await fetch(url, Object.assign({}, options, { headers }));
  if (res.status === 401) {
    const tok = prompt('Enter LicenBase Admin Token:');
    if (tok) {
      sessionStorage.setItem('lb_admin_token', tok.trim());
      headers['Authorization'] = 'Bearer ' + tok.trim();
      res = await fetch(url, Object.assign({}, options, { headers }));
    }
  }
  return res;
}

async function loadList(selectSlug = null) {
  const res = await apiFetch('/api/drafts');
  const data = await res.json();
  state.drafts = data.drafts;
  state.products = data.products;
  state.categories = data.categories;
  state.icons = data.icons;
  document.getElementById('stats').textContent = `${data.drafts.length} pending draft(s) · ${data.published_json.length} JSON published`;
  renderSidebar();
  if (selectSlug) await openDraft(selectSlug);
}

function renderSidebar() {
  const el = document.getElementById('draftList');
  if (!state.drafts.length) {
    el.innerHTML = '<div style="padding:16px;font-size:12px;color:var(--muted)">No drafts yet. Ask OpenMausBot / GrokBot to submit one!</div>';
    return;
  }
  el.innerHTML = state.drafts.map(d => `
    <div class="draft-item ${d.slug === state.currentSlug ? 'active' : ''}" onclick="openDraft('${d.slug}')">
      <div class="draft-title">${esc(d.title || d.slug)}</div>
      <div class="draft-meta">
        <span>${esc(d.source || 'bot')} · ${esc(d.date || '')}</span>
        <span class="badge ${d.ready ? 'ok' : 'err'}">${d.ready ? 'Ready' : d.errors.length + ' err'}</span>
      </div>
    </div>
  `).join('');
}

async function openDraft(slug) {
  const res = await apiFetch('/api/draft/' + encodeURIComponent(slug));
  if (!res.ok) return;
  state.currentSlug = slug;
  state.currentData = await res.json();
  document.getElementById('toolbar').style.display = 'flex';
  renderSidebar();
  renderMain();
}

function switchTab(tab) {
  if (state.tab === 'edit' && tab !== 'edit') collectFormIntoState();
  state.tab = tab;
  document.getElementById('tabPreviewBtn').classList.toggle('active', tab === 'preview');
  document.getElementById('tabEditBtn').classList.toggle('active', tab === 'edit');
  renderMain();
}

function renderMain() {
  if (!state.currentData) return;
  const { post, diagram_svg, errors, warnings, words } = state.currentData;
  const el = document.getElementById('mainContent');

  if (state.tab === 'preview') {
    const errHtml = errors.length
      ? errors.map(e => `<div class="checks-err">✖ ${esc(e)}</div>`).join('')
      : '<div class="checks-ok">✔ All build &amp; SEO checks passed! Ready to publish.</div>';
    const warnHtml = warnings.map(w => `<div class="checks-warn">⚠ ${esc(w)}</div>`).join('');
    const faqHtml = (post.faq || []).map(([q, a]) => `<div class="faq-q">${esc(q)}</div><div>${esc(a)}</div>`).join('');

    el.innerHTML = `
      <div class="card">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
          <strong>SEO &amp; Build Validation</strong>
          <span style="font-size:12px;color:var(--muted)">${words} body words · ${(post.faq||[]).length} FAQs</span>
        </div>
        ${errHtml}${warnHtml}
        <div id="publishLog"></div>
      </div>

      <div class="preview-article">
        <div style="font-size:12px;font-weight:700;color:#2563eb;text-transform:uppercase">${esc(post.category)} · ${esc(post.date)}</div>
        <h1>${esc(post.title)}</h1>
        <p style="font-size:13px;color:#64748b"><strong>SEO Title:</strong> ${esc(post.seo_title)} | LicenBase (${(post.seo_title||'').length + 12}/60)<br>
        <strong>Meta Desc:</strong> ${esc(post.description)} (${(post.description||'').length}/160)</p>
        ${post.body || ''}
        <div class="faq-box"><h2>Frequently asked questions</h2>${faqHtml}</div>
      </div>
    `;
  } else {
    const og = post.og || { headline: '', subtitle: '', icon: 'layers' };
    el.innerHTML = `
      <div class="card">
        <div class="grid-2">
          <div><label>Slug (no .html)</label><input id="f_slug" value="${esc(post.slug||'')}" /></div>
          <div><label>Category</label><select id="f_category">${state.categories.map(c => `<option ${c===post.category?'selected':''}>${esc(c)}</option>`).join('')}</select></div>
          <div><label>H1 Title <span class="counter" id="c_title"></span></label><input id="f_title" value="${esc(post.title||'')}" oninput="updCounters()" /></div>
          <div><label>SEO Title (+ ' | LicenBase' &le; 60) <span class="counter" id="c_seo"></span></label><input id="f_seo_title" value="${esc(post.seo_title||'')}" oninput="updCounters()" /></div>
          <div><label>Date (YYYY-MM-DD)</label><input id="f_date" value="${esc(post.date||'')}" /></div>
          <div><label>Updated (YYYY-MM-DD)</label><input id="f_updated" value="${esc(post.updated||'')}" /></div>
        </div>
        <div style="margin-top:12px"><label>Meta Description (110-160 chars) <span class="counter" id="c_desc"></span></label><textarea id="f_description" rows="2" oninput="updCounters()">${esc(post.description||'')}</textarea></div>
        <div style="margin-top:12px"><label>Card Excerpt (100-140 chars)</label><input id="f_excerpt" value="${esc(post.excerpt||'')}" /></div>
        <div style="margin-top:12px"><label>Feature Image Alt (40-125 chars)</label><input id="f_image_alt" value="${esc(post.image_alt||'')}" /></div>
        <div class="grid-2" style="margin-top:12px">
          <div><label>OG Headline (&le;28 chars)</label><input id="f_og_headline" value="${esc(og.headline||'')}" /></div>
          <div><label>OG Subtitle (&le;45 chars)</label><input id="f_og_subtitle" value="${esc(og.subtitle||'')}" /></div>
          <div><label>OG Icon</label><select id="f_og_icon">${state.icons.map(i => `<option ${i===og.icon?'selected':''}>${esc(i)}</option>`).join('')}</select></div>
          <div><label>Related Products JSON ([[slug, label], ...])</label><input class="mono" id="f_related" value="${esc(JSON.stringify(post.related||[]))}" /></div>
        </div>
        <div style="margin-top:12px"><label>FAQs JSON (3-8 [[question, answer], ...])</label><textarea class="mono" id="f_faq" rows="6">${esc(JSON.stringify(post.faq||[], null, 2))}</textarea></div>
        <div style="margin-top:12px"><label>Article Body HTML</label><textarea class="mono" id="f_body" rows="14">${esc(post.body||'')}</textarea></div>
        <div style="margin-top:12px"><label>Diagram SVG (saved as drafts/&lt;slug&gt;-1.svg)</label><textarea class="mono" id="f_svg" rows="6">${esc(diagram_svg||'')}</textarea></div>
      </div>
    `;
    updCounters();
  }
}

function updCounters() {
  const t = document.getElementById('f_title')?.value || '';
  const s = document.getElementById('f_seo_title')?.value || '';
  const d = document.getElementById('f_description')?.value || '';
  setC('c_title', `${t.length}/70`, t.length > 70);
  setC('c_seo', `${s.length + 12}/60`, s.length + 12 > 60);
  setC('c_desc', `${d.length} (110-160)`, d.length < 110 || d.length > 160);
}
function setC(id, txt, bad) {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = txt;
  el.className = 'counter' + (bad ? ' bad' : '');
}

function collectFormIntoState() {
  if (!document.getElementById('f_slug')) return;
  const p = state.currentData.post;
  p.slug = document.getElementById('f_slug').value.trim();
  p.category = document.getElementById('f_category').value;
  p.title = document.getElementById('f_title').value.trim();
  p.seo_title = document.getElementById('f_seo_title').value.trim();
  p.date = document.getElementById('f_date').value.trim();
  p.updated = document.getElementById('f_updated').value.trim();
  p.description = document.getElementById('f_description').value.trim();
  p.excerpt = document.getElementById('f_excerpt').value.trim();
  p.image_alt = document.getElementById('f_image_alt').value.trim();
  p.og = {
    headline: document.getElementById('f_og_headline').value.trim(),
    subtitle: document.getElementById('f_og_subtitle').value.trim(),
    icon: document.getElementById('f_og_icon').value,
  };
  try { p.related = JSON.parse(document.getElementById('f_related').value); } catch (e) { alert('Invalid Related JSON'); throw e; }
  try { p.faq = JSON.parse(document.getElementById('f_faq').value); } catch (e) { alert('Invalid FAQ JSON'); throw e; }
  p.body = document.getElementById('f_body').value;
  state.currentData.diagram_svg = document.getElementById('f_svg').value;
}

async function saveCurrent() {
  if (state.tab === 'edit') collectFormIntoState();
  const res = await apiFetch('/api/draft', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ post: state.currentData.post, diagram_svg: state.currentData.diagram_svg, source: 'human' })
  });
  const data = await res.json();
  if (!res.ok) { alert(data.error || 'Save failed'); return; }
  await loadList(data.slug);
}

async function deleteCurrent() {
  if (!state.currentSlug || !confirm(`Delete draft '${state.currentSlug}'?`)) return;
  await apiFetch('/api/draft/' + encodeURIComponent(state.currentSlug), { method: 'DELETE' });
  state.currentSlug = null;
  state.currentData = null;
  document.getElementById('toolbar').style.display = 'none';
  document.getElementById('mainContent').innerHTML = '<div class="empty">Draft deleted.</div>';
  await loadList();
}

async function publishCurrent() {
  if (!state.currentSlug) return;
  if (state.tab === 'edit') await saveCurrent();
  const btn = document.getElementById('publishBtn');
  const gitPush = document.getElementById('gitPushChk').checked;
  btn.disabled = true;
  btn.textContent = 'Publishing...';
  const res = await apiFetch('/api/publish/' + encodeURIComponent(state.currentSlug), {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ git_push: gitPush })
  });
  const data = await res.json();
  btn.disabled = false;
  btn.textContent = 'Approve & Publish';
  if (state.tab !== 'preview') switchTab('preview');
  const log = document.getElementById('publishLog');
  if (data.ok) {
    log.innerHTML = `<div class="checks-ok" style="margin-top:10px">✔ Published successfully!</div><pre class="log">${esc(data.output)}</pre>`;
    state.currentSlug = null;
    await loadList();
  } else {
    log.innerHTML = `<div class="checks-err" style="margin-top:10px">✖ Publish failed</div><pre class="log">${esc(data.output)}</pre>`;
  }
}

function newDraft() {
  const today = new Date().toISOString().slice(0, 10);
  state.currentSlug = 'new-blog-post';
  state.currentData = {
    post: {
      slug: 'new-blog-post', title: 'New Blog Post Title', seo_title: 'New Blog Post Title',
      description: '', excerpt: '', category: 'Guide', date: today, updated: today,
      image_alt: '', og: { headline: 'New Guide', subtitle: 'Practical hosting licensing guide', icon: 'layers' },
      related: [['cpanel-license', 'cPanel & WHM License']], faq: [['Question 1?', 'Answer 1.'], ['Question 2?', 'Answer 2.'], ['Question 3?', 'Answer 3.']],
      body: '<p class="text-lg text-gray-600">Lead paragraph...</p>\n'
    },
    diagram_svg: '', errors: ['Fill in required fields'], warnings: [], words: 3
  };
  document.getElementById('toolbar').style.display = 'flex';
  switchTab('edit');
}

function esc(s) {
  return String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

loadList();
</script>
</body>
</html>
"""


def main() -> None:
    global HOST, PORT, ADMIN_TOKEN
    parser = argparse.ArgumentParser(description="LicenBase Blog Admin & Remote Bot API")
    parser.add_argument("--host", default=HOST, help="Bind host (default: 127.0.0.1; use 0.0.0.0 for remote)")
    parser.add_argument("--port", type=int, default=PORT, help="Bind port (default: 8080)")
    parser.add_argument("--token", default="", help="Bearer token (overrides LICENBASE_ADMIN_TOKEN)")
    parser.add_argument("--no-browser", action="store_true", help="Do not open browser on startup")
    args = parser.parse_args()

    HOST = args.host
    PORT = args.port
    if args.token:
        ADMIN_TOKEN = args.token.strip()

    is_loopback = HOST in ("127.0.0.1", "localhost", "::1")
    if not is_loopback and not ADMIN_TOKEN:
        sys.exit("ERROR: Refusing to bind to non-loopback host without LICENBASE_ADMIN_TOKEN or --token.")

    blog_store.ensure_dirs()
    server = ThreadingHTTPServer((HOST, PORT), AdminHandler)
    url = f"http://{HOST}:{PORT}"
    auth_mode = "token-protected" if ADMIN_TOKEN else "local-no-token (bot endpoints disabled)"
    print(f"LicenBase Blog Admin running at {url} [{auth_mode}]  (Ctrl+C to stop)")
    if is_loopback and not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
