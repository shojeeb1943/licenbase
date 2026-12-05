"""Shared storage, validation, and publishing helpers for LicenBase blog drafts and posts."""
from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DRAFTS_DIR = ROOT / "drafts"
POSTS_DIR = ROOT / "posts"
BLOG_IMG_DIR = ROOT / "assets" / "img" / "blog"

REQUIRED_FIELDS = (
    "slug",
    "title",
    "seo_title",
    "description",
    "excerpt",
    "category",
    "date",
    "updated",
    "image_alt",
    "og",
    "related",
    "faq",
    "body",
)

ALLOWED_CATEGORIES = ("Comparison", "How-to", "Guide", "Security & Licensing")
ALLOWED_ICONS = (
    "server",
    "zap",
    "layout-grid",
    "credit-card",
    "shield-check",
    "cpu",
    "globe",
    "users",
    "layers",
    "database",
    "lock",
    "tag",
    "home",
    "info",
)

H2_RE = re.compile(r"<h2 ([^>]*)>(.*?)</h2>", re.S)
TAG_RE = re.compile(r"<[^>]+>")
SLUG_RE = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


def ensure_dirs() -> None:
    """Create drafts/ and posts/ directories if they do not exist."""
    DRAFTS_DIR.mkdir(parents=True, exist_ok=True)
    POSTS_DIR.mkdir(parents=True, exist_ok=True)


def list_products() -> list[str]:
    """Return all valid product page slugs (without .html)."""
    return sorted(p.stem for p in ROOT.glob("*-license.html"))


def normalize_post(raw: dict) -> dict:
    """Return a clean post dict with tuple pairs for faq/related and no internal _meta."""
    post = {k: raw[k] for k in REQUIRED_FIELDS if k in raw}
    if "faq" in post:
        post["faq"] = [(str(q), str(a)) for q, a in post["faq"]]
    if "related" in post:
        post["related"] = [(str(s), str(lbl)) for s, lbl in post["related"]]
    return post


def load_json_posts() -> list[dict]:
    """Load all published JSON posts from posts/*.json."""
    if not POSTS_DIR.exists():
        return []
    loaded: list[dict] = []
    for path in sorted(POSTS_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        loaded.append(normalize_post(data))
    return loaded


def word_count(body: str) -> int:
    return len(TAG_RE.sub(" ", body).split())


def validate_post(
    post: dict,
    *,
    check_draft_images: bool = True,
    existing_slugs: set[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Validate a post dict against generate_blog.py and AGENTS.md rules.

    Returns (errors, warnings). Empty errors means it passes build validation.
    """
    errs: list[str] = []
    warns: list[str] = []

    missing = [k for k in REQUIRED_FIELDS if k not in post]
    if missing:
        return [f"Missing required fields: {', '.join(missing)}"], warns

    slug = str(post["slug"])
    if not SLUG_RE.fullmatch(slug) or len(slug) > 60:
        errs.append("slug must be lowercase-hyphenated (a-z, 0-9, -), max 60 chars")
    if existing_slugs and slug in existing_slugs:
        errs.append(f"slug '{slug}' already exists in published posts")

    seo_full = html.unescape(str(post["seo_title"])) + " | LicenBase"
    if len(seo_full) > 60:
        errs.append(f"<title> is {len(seo_full)} chars (max 60 including ' | LicenBase')")

    desc = html.unescape(str(post["description"]))
    if not 110 <= len(desc) <= 160:
        errs.append(f"description is {len(desc)} chars (must be 110-160)")

    excerpt = html.unescape(str(post["excerpt"]))
    if not 80 <= len(excerpt) <= 160:
        warns.append(f"excerpt is {len(excerpt)} chars (recommended 100-140)")

    if post["category"] not in ALLOWED_CATEGORIES:
        warns.append(f"category '{post['category']}' is not one of {ALLOWED_CATEGORIES}")

    for k in ("date", "updated"):
        try:
            date.fromisoformat(str(post[k]))
        except ValueError:
            errs.append(f"{k} must be ISO date YYYY-MM-DD")
    if not errs:
        try:
            if date.fromisoformat(str(post["updated"])) < date.fromisoformat(str(post["date"])):
                errs.append("updated date cannot be earlier than date")
        except ValueError:
            pass

    if len(str(post["title"])) > 70:
        errs.append(f"title (H1) is {len(str(post['title']))} chars (max 70)")

    alt = html.unescape(str(post["image_alt"]))
    if not 40 <= len(alt) <= 125:
        errs.append(f"image_alt is {len(alt)} chars (must be 40-125)")

    og = post.get("og")
    if not isinstance(og, dict) or not {"headline", "subtitle", "icon"} <= set(og):
        errs.append("og must be an object with headline, subtitle, and icon")
    else:
        if len(str(og["headline"])) > 28:
            warns.append(f"og.headline is {len(str(og['headline']))} chars (max 28 recommended)")
        if len(str(og["subtitle"])) > 45:
            warns.append(f"og.subtitle is {len(str(og['subtitle']))} chars (max 45 recommended)")
        if og["icon"] not in ALLOWED_ICONS:
            warns.append(f"og.icon '{og['icon']}' not in standard icons: {', '.join(ALLOWED_ICONS)}")

    related = post.get("related", [])
    if not isinstance(related, list) or not related:
        errs.append("related must be a non-empty list of [slug, label] pairs")
    else:
        for item in related:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                errs.append("each related entry must be [slug, label]")
                break
            rel_slug = str(item[0])
            if not (ROOT / f"{rel_slug}.html").exists():
                errs.append(f"related product page not found: {rel_slug}.html")

    faq = post.get("faq", [])
    if not isinstance(faq, list) or not 3 <= len(faq) <= 8:
        errs.append("faq needs 3-8 [question, answer] pairs")

    body = str(post["body"])
    if len(H2_RE.findall(body)) < 3:
        errs.append("body needs at least 3 <h2 ...> sections")
    if "<h1" in body.lower():
        errs.append("body must not contain an <h1> (the page title is the H1)")

    faq_words = sum(len((str(q) + " " + str(a)).split()) for q, a in faq) if isinstance(faq, list) else 0
    total_words = word_count(body) + faq_words
    if total_words < 700:
        errs.append(f"article is {total_words} words including FAQ (minimum 700)")

    imgs = re.findall(r"<img [^>]*>", body)
    if not imgs:
        errs.append("body needs at least one in-article <img> (e.g. /assets/img/blog/<slug>-1.svg)")
    for im in imgs:
        if not re.search(r'alt="[^"]{10,}"', im):
            errs.append("every in-article image needs descriptive alt text (10+ chars)")
        m = re.search(r'src="/(assets/[^"]+)"', im)
        if not m:
            errs.append(f"in-article image src must start with /assets/: {im[:60]}")
        else:
            rel_path = m.group(1)
            exists_in_assets = (ROOT / rel_path).exists()
            exists_in_drafts = check_draft_images and (DRAFTS_DIR / Path(rel_path).name).exists()
            if not exists_in_assets and not exists_in_drafts:
                errs.append(f"in-article image file missing: {rel_path}")

    prod_links = re.findall(r'href="/([a-z0-9-]+-license)"', body)
    if len(set(prod_links)) < 2:
        errs.append("body needs links to at least 2 different product pages (e.g. href=\"/cpanel-license\")")

    return errs, warns


def save_draft(
    post: dict,
    *,
    diagram_svg: str | None = None,
    source: str = "bot",
    notes: str = "",
) -> Path:
    """Save a validated draft JSON (and optional <slug>-1.svg) into drafts/."""
    ensure_dirs()
    slug = str(post["slug"])
    if diagram_svg:
        svg_path = DRAFTS_DIR / f"{slug}-1.svg"
        svg_path.write_text(diagram_svg.strip() + "\n", encoding="utf-8", newline="\n")

    payload = normalize_post(post)
    payload["faq"] = [list(pair) for pair in payload.get("faq", [])]
    payload["related"] = [list(pair) for pair in payload.get("related", [])]
    payload["_meta"] = {
        "source": source,
        "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "notes": notes,
    }
    draft_path = DRAFTS_DIR / f"{slug}.json"
    draft_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return draft_path


def list_drafts() -> list[dict]:
    """Return metadata and validation summary for all drafts in drafts/."""
    ensure_dirs()
    items: list[dict] = []
    for path in sorted(DRAFTS_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            items.append({"slug": path.stem, "error": f"Invalid JSON: {exc}", "path": str(path)})
            continue
        errs, warns = validate_post(data, check_draft_images=True)
        meta = data.get("_meta", {})
        items.append(
            {
                "slug": data.get("slug", path.stem),
                "title": data.get("title", ""),
                "category": data.get("category", ""),
                "date": data.get("date", ""),
                "source": meta.get("source", "unknown"),
                "saved_at": meta.get("saved_at", ""),
                "errors": errs,
                "warnings": warns,
                "ready": len(errs) == 0,
            }
        )
    return items


def load_draft(slug: str) -> dict | None:
    """Load a draft JSON by slug, or None if missing."""
    path = DRAFTS_DIR / f"{slug}.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def delete_draft(slug: str) -> bool:
    """Delete a draft JSON and any associated draft images."""
    draft_path = DRAFTS_DIR / f"{slug}.json"
    if not draft_path.exists():
        return False
    draft_path.unlink()
    for img in DRAFTS_DIR.glob(f"{slug}-*.*"):
        img.unlink()
    return True


def publish_draft(slug: str, *, git_push: bool = False) -> tuple[bool, str]:
    """Promote drafts/<slug>.json to posts/, run publish_blog.py, and optionally git push.

    Rolls back the file move if publish_blog.py fails.
    """
    ensure_dirs()
    draft_path = DRAFTS_DIR / f"{slug}.json"
    if not draft_path.exists():
        return False, f"Draft not found: drafts/{slug}.json"

    raw = json.loads(draft_path.read_text(encoding="utf-8"))
    errs, _ = validate_post(raw, check_draft_images=True)
    if errs:
        return False, "Validation failed:\n- " + "\n- ".join(errs)

    clean = normalize_post(raw)
    clean["faq"] = [list(pair) for pair in clean["faq"]]
    clean["related"] = [list(pair) for pair in clean["related"]]

    post_path = POSTS_DIR / f"{slug}.json"
    moved_images: list[tuple[Path, Path]] = []
    BLOG_IMG_DIR.mkdir(parents=True, exist_ok=True)

    try:
        for img in DRAFTS_DIR.glob(f"{slug}-*.*"):
            dest = BLOG_IMG_DIR / img.name
            shutil.move(str(img), str(dest))
            moved_images.append((img, dest))

        post_path.write_text(json.dumps(clean, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        draft_backup = draft_path.read_text(encoding="utf-8")
        draft_path.unlink()

        res = subprocess.run(
            [sys.executable, str(ROOT / "publish_blog.py")],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        output = (res.stdout or "") + ("\n" + res.stderr if res.stderr else "")
        if res.returncode != 0:
            # Rollback so posts/ never stays broken
            draft_path.write_text(draft_backup, encoding="utf-8", newline="\n")
            if post_path.exists():
                post_path.unlink()
            for src, dest in moved_images:
                if dest.exists():
                    shutil.move(str(dest), str(src))
            return False, f"publish_blog.py failed (rolled back):\n{output.strip()}"

        if git_push:
            git_cmds = [
                ["git", "add", "posts", "blog", "assets/img", "assets/css", "sitemap.xml"],
                ["git", "commit", "-m", f"Publish blog: {slug}"],
                ["git", "push"],
            ]
            for cmd in git_cmds:
                gres = subprocess.run(
                    cmd,
                    cwd=str(ROOT),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                output += f"\n$ {' '.join(cmd)}\n{gres.stdout}{gres.stderr}"
                if gres.returncode != 0:
                    return False, f"Published locally, but git step failed:\n{output.strip()}"

        return True, output.strip()
    except Exception as exc:
        return False, f"Unexpected error during publish: {exc}"
