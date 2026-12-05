"""Pure-stdlib MCP (Model Context Protocol) stdio server for LicenBase blog drafting.

Allows bots (OpenMausBot, Grok Bot, Claude, Cursor) to inspect LicenBase's blog
guidelines and valid product slugs, and submit validated blog drafts into drafts/
for human review and publishing via admin.py.

Usage in OpenMausBot / MCP config:
    {
      "mcpServers": {
        "licenbase-blog": {
          "command": "python",
          "args": ["C:/dev/licenbase/mcp_blog_server.py"]
        }
      }
    }
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import blog_store  # noqa: E402
from blog_posts import POSTS  # noqa: E402


TOOLS = [
    {
        "name": "get_blog_guidelines",
        "description": (
            "Return LicenBase's exact blog post schema, SEO rules, CSS helper classes, "
            "allowed categories/icons, and valid product slugs. Call this before writing a draft."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "list_products",
        "description": "List all valid LicenBase product page slugs (for in-article links and related sidebar).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "list_drafts",
        "description": "List all pending blog drafts in drafts/ with their validation status.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "submit_blog_draft",
        "description": (
            "Validate and save a blog post draft to drafts/<slug>.json for human review. "
            "Does NOT publish live. Returns validation errors if any rule is violated so you can fix and resubmit."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "slug": {"type": "string", "description": "Lowercase-hyphenated URL slug (max 60 chars, no .html)."},
                "title": {"type": "string", "description": "H1 title (max 70 chars)."},
                "seo_title": {"type": "string", "description": "SEO title without ' | LicenBase' (total with suffix <= 60 chars)."},
                "description": {"type": "string", "description": "Meta description (110-160 chars)."},
                "excerpt": {"type": "string", "description": "Card excerpt (100-140 chars recommended)."},
                "category": {"type": "string", "enum": list(blog_store.ALLOWED_CATEGORIES)},
                "date": {"type": "string", "description": "Publish date YYYY-MM-DD."},
                "updated": {"type": "string", "description": "Last updated date YYYY-MM-DD."},
                "image_alt": {"type": "string", "description": "Feature image alt text (40-125 chars)."},
                "og": {
                    "type": "object",
                    "properties": {
                        "headline": {"type": "string", "description": "Max 28 chars."},
                        "subtitle": {"type": "string", "description": "Max 45 chars."},
                        "icon": {"type": "string", "enum": list(blog_store.ALLOWED_ICONS)},
                    },
                    "required": ["headline", "subtitle", "icon"],
                },
                "related": {
                    "type": "array",
                    "description": "List of [product_slug, label] pairs, e.g. [['cpanel-license', 'cPanel & WHM License']].",
                    "items": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 2},
                    "minItems": 1,
                },
                "faq": {
                    "type": "array",
                    "description": "3 to 8 [question, answer] pairs.",
                    "items": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 2},
                    "minItems": 3,
                    "maxItems": 8,
                },
                "body": {
                    "type": "string",
                    "description": (
                        "Semantic article HTML: starts with <p class=\"text-lg text-gray-600\">, "
                        "has 4-9 <section class=\"space-y-4\"> blocks with <h2 ...>, >=700 words total, "
                        "at least 1 <img src=\"/assets/img/blog/<slug>-1.svg\" ...>, "
                        "and >=2 links to different product pages (e.g. href=\"/cpanel-license\"). No <h1>."
                    ),
                },
                "diagram_svg": {
                    "type": "string",
                    "description": "Optional SVG markup to save as drafts/<slug>-1.svg for the in-article diagram.",
                },
                "source": {"type": "string", "description": "Bot name (e.g. 'openmausbot' or 'grokbot')."},
                "notes": {"type": "string", "description": "Optional notes for the human reviewer."},
            },
            "required": [
                "slug", "title", "seo_title", "description", "excerpt", "category",
                "date", "updated", "image_alt", "og", "related", "faq", "body",
            ],
        },
    },
]


def handle_tool(name: str, args: dict) -> tuple[str, bool]:
    """Execute a tool call and return (text_output, is_error)."""
    if name == "get_blog_guidelines":
        info = {
            "workflow": "Bot submits draft via submit_blog_draft -> Human reviews & publishes via admin.py",
            "allowed_categories": list(blog_store.ALLOWED_CATEGORIES),
            "allowed_og_icons": list(blog_store.ALLOWED_ICONS),
            "valid_product_slugs": blog_store.list_products(),
            "rules": {
                "slug": "lowercase-hyphenated, max 60 chars, must not duplicate an existing post",
                "seo_title": "total <title> with ' | LicenBase' must be <= 60 chars (so seo_title <= 49 chars)",
                "title": "H1 heading, max 70 chars",
                "description": "110-160 chars",
                "excerpt": "100-140 chars recommended",
                "image_alt": "40-125 chars",
                "faq": "3 to 8 [question, answer] pairs",
                "word_count": "minimum 700 words (aim for 900-1,400 words) including FAQ",
                "headings": "4-9 <section class=\"space-y-4\"> blocks with <h2 class=\"text-2xl font-bold text-gray-900 mt-8 mb-3\">; NEVER use <h1>",
                "in_article_image": "At least 1 <img> with src=\"/assets/img/blog/<slug>-1.svg\", width/height, and descriptive alt (>=10 chars). Pass SVG in diagram_svg.",
                "internal_links": "At least 2 distinct product links like <a href=\"/cpanel-license\" class=\"text-blue-600 font-semibold hover:underline\">cPanel license</a> (NO .html extension), plus trust links (/about, /contact, /license-policy, /refund-policy).",
                "eeat": "No fabricated benchmarks, fake reviews, or claims of official vendor partnership.",
            },
        }
        return json.dumps(info, indent=2), False

    if name == "list_products":
        return json.dumps({"products": blog_store.list_products()}, indent=2), False

    if name == "list_drafts":
        return json.dumps({"drafts": blog_store.list_drafts()}, indent=2), False

    if name == "submit_blog_draft":
        slug = str(args.get("slug", ""))
        diagram_svg = args.get("diagram_svg")
        temp_svg = None
        if diagram_svg and blog_store.SLUG_RE.fullmatch(slug):
            blog_store.ensure_dirs()
            temp_svg = blog_store.DRAFTS_DIR / f"{slug}-1.svg"
            temp_svg.write_text(str(diagram_svg).strip() + "\n", encoding="utf-8", newline="\n")

        existing_slugs = {p["slug"] for p in POSTS}
        errs, warns = blog_store.validate_post(args, check_draft_images=True, existing_slugs=existing_slugs)
        if errs:
            if temp_svg and temp_svg.exists() and not (blog_store.DRAFTS_DIR / f"{slug}.json").exists():
                temp_svg.unlink()
            return json.dumps({"status": "rejected", "errors": errs, "warnings": warns}, indent=2), True

        path = blog_store.save_draft(
            args,
            diagram_svg=diagram_svg,
            source=str(args.get("source", "openmausbot")),
            notes=str(args.get("notes", "")),
        )
        return json.dumps(
            {
                "status": "draft_saved",
                "path": str(path),
                "warnings": warns,
                "message": f"Draft '{slug}' saved for human review in admin.py.",
            },
            indent=2,
        ), False

    return json.dumps({"error": f"Unknown tool: {name}"}), True


def respond(req_id, result=None, error=None) -> None:
    msg: dict = {"jsonrpc": "2.0", "id": req_id}
    if error is not None:
        msg["error"] = error
    else:
        msg["result"] = result
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue

        method = req.get("method")
        req_id = req.get("id")
        params = req.get("params") or {}

        if req_id is None:
            # JSON-RPC notification (e.g. notifications/initialized) — no reply
            continue

        if method == "initialize":
            respond(
                req_id,
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "licenbase-blog", "version": "1.0.0"},
                },
            )
        elif method == "ping":
            respond(req_id, {})
        elif method == "tools/list":
            respond(req_id, {"tools": TOOLS})
        elif method == "tools/call":
            tool_name = params.get("name", "")
            tool_args = params.get("arguments") or {}
            text, is_err = handle_tool(tool_name, tool_args)
            respond(req_id, {"content": [{"type": "text", "text": text}], "isError": is_err})
        else:
            respond(req_id, error={"code": -32601, "message": f"Method not found: {method}"})


if __name__ == "__main__":
    main()
