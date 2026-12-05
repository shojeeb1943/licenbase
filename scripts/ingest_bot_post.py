"""Ingest and validate a bot-submitted blog post from GitHub repository_dispatch payload.

Reads JSON from GITHUB_EVENT_PATH (client_payload) or --payload-file, validates it
against blog_store rules, writes assets/img/blog/<slug>-1.svg (if diagram_svg is given)
and posts/<slug>.json, then exits non-zero if validation fails.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import blog_store  # noqa: E402


def ingest_payload(payload: dict) -> str:
    """Validate payload and write posts/<slug>.json (+ optional SVG). Returns slug."""
    post = payload.get("post", payload)
    if not isinstance(post, dict):
        raise ValueError("Payload must be a post object or contain 'post'")

    slug = str(post.get("slug", "")).strip()
    if not blog_store.SLUG_RE.fullmatch(slug):
        raise ValueError("slug must be lowercase-hyphenated (a-z, 0-9, -)")

    diagram_svg = payload.get("diagram_svg")
    if diagram_svg is not None and str(diagram_svg).strip():
        blog_store.BLOG_IMG_DIR.mkdir(parents=True, exist_ok=True)
        svg_path = blog_store.BLOG_IMG_DIR / f"{slug}-1.svg"
        svg_path.write_text(str(diagram_svg).strip() + "\n", encoding="utf-8", newline="\n")

    errs, warns = blog_store.validate_post(post, check_draft_images=False)
    for w in warns:
        print(f"WARNING: {w}")
    if errs:
        raise ValueError("Validation failed:\n- " + "\n- ".join(errs))

    clean = blog_store.normalize_post(post)
    clean["faq"] = [list(pair) for pair in clean["faq"]]
    clean["related"] = [list(pair) for pair in clean["related"]]

    blog_store.ensure_dirs()
    out_path = blog_store.POSTS_DIR / f"{slug}.json"
    out_path.write_text(json.dumps(clean, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(f"Ingested posts/{slug}.json")
    return slug


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest bot blog post into posts/<slug>.json")
    parser.add_argument("--payload-file", default="", help="Path to JSON payload (defaults to GITHUB_EVENT_PATH)")
    args = parser.parse_args()

    src = args.payload_file or os.environ.get("GITHUB_EVENT_PATH", "")
    if not src:
        sys.exit("ERROR: Provide --payload-file or set GITHUB_EVENT_PATH")

    raw = json.loads(Path(src).read_text(encoding="utf-8"))
    payload = raw.get("client_payload", raw)

    try:
        ingest_payload(payload)
    except ValueError as exc:
        sys.exit(f"ERROR: {exc}")


if __name__ == "__main__":
    main()
