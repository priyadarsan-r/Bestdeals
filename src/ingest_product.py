#!/usr/bin/env python3
"""
Product ingestion & garment routing CLI (GitHub-first replacement for FastAPI ingestion).

Features:
  - Extracts basic OpenGraph metadata / og:image from a product URL (gracefully
    falls back if a marketplace blocks datacenter IPs).
  - Downloads up to 4 images into products/<slug>/ as package.jpg, detail.jpg,
    flatlay.jpg, tryon.jpg (converting to clean RGB JPEG when Pillow is installed).
  - Classifies garment type (saree vs kurti/ethnic vs dress vs top) so the GPU
    worker routes sarees to the dedicated saree workflow instead of western VTON.
  - Writes products/<slug>/product.json with affiliate disclosure and safe CTA.
  - Optionally registers the product in queue.json.
"""
import argparse
import html
import json
import re
import sys
import urllib.request
from pathlib import Path

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
IMAGE_SLOTS = ["package.jpg", "detail.jpg", "flatlay.jpg", "tryon.jpg"]
GARMENT_KEYWORDS = [
    ("saree", ("saree", "sari", "pallu", "kanjeevaram", "banarasi", "kanjivaram", "drape", "blouse piece")),
    ("lehenga", ("lehenga", "ghagra", "chaniya", "choli")),
    ("kurti", ("kurti", "kurta", "anarkali", "salwar", "churidar", "kameez", "sharara", "palazzo set")),
    ("dress", ("dress", "bodycon", "maxi", "midi", "gown", "one piece", "frock", "jumpsuit")),
    ("top", ("top", "blouse", "shirt", "t-shirt", "tshirt", "tunic", "crop top", "camisole")),
    ("ethnic", ("ethnic", "dupatta", "co-ord", "festive", "traditional")),
]


def slugify(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").strip().lower()).strip("-")
    return cleaned[:60] or "product"


def classify_garment(text: str, explicit: str = "auto") -> str:
    if explicit and explicit.lower() not in {"auto", "unknown", ""}:
        return explicit.lower().strip()
    haystack = (text or "").lower()
    for label, keywords in GARMENT_KEYWORDS:
        if any(kw in haystack for kw in keywords):
            return label
    return "dress"


def parse_issue_body(body: str) -> dict:
    """Parse GitHub Issue Form markdown sections ('### Heading\\n\\nvalue')."""
    sections = {}
    current = None
    buf = []
    for line in (body or "").splitlines():
        m = re.match(r"^###\s+(.*?)\s*$", line)
        if m:
            if current is not None:
                val = "\n".join(buf).strip()
                if val and val != "_No response_":
                    sections[current] = val
            current = m.group(1).strip().lower()
            buf = []
        else:
            buf.append(line)
    if current is not None:
        val = "\n".join(buf).strip()
        if val and val != "_No response_":
            sections[current] = val
    return sections


def split_urls(raw: str) -> list:
    if not raw:
        return []
    parts = re.split(r"[\s,]+", raw.strip())
    return [p for p in parts if p.startswith(("http://", "https://"))]


def fetch_og_metadata(url: str, timeout: int = 15) -> dict:
    """Best-effort OpenGraph extraction; never aborts ingestion if blocked."""
    meta = {"title": "", "description": "", "images": []}
    if not url or not url.startswith(("http://", "https://")):
        return meta
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = resp.headers.get("Content-Type", "")
            if "text/html" not in ctype and "application/xhtml" not in ctype:
                return meta
            raw = resp.read(512_000).decode("utf-8", errors="ignore")
    except Exception as exc:
        print(f"WARN: Metadata fetch skipped for {url}: {exc}", file=sys.stderr)
        return meta

    def find_meta(prop: str) -> str:
        patterns = [
            rf'<meta[^>]+(?:property|name)=["\']{re.escape(prop)}["\'][^>]+content=["\']([^"\']+)["\']',
            rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']{re.escape(prop)}["\']',
        ]
        for pat in patterns:
            m = re.search(pat, raw, flags=re.IGNORECASE)
            if m:
                return html.unescape(m.group(1).strip())
        return ""

    meta["title"] = find_meta("og:title")
    if not meta["title"]:
        tm = re.search(r"<title[^>]*>(.*?)</title>", raw, flags=re.IGNORECASE | re.DOTALL)
        if tm:
            meta["title"] = html.unescape(re.sub(r"\s+", " ", tm.group(1)).strip())

    meta["description"] = find_meta("og:description") or find_meta("description")
    for img_prop in ("og:image", "twitter:image"):
        img_url = find_meta(img_prop)
        if img_url.startswith(("http://", "https://")) and img_url not in meta["images"]:
            meta["images"].append(img_url)
    return meta


def download_image(url: str, dest: Path, timeout: int = 25) -> bool:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = resp.headers.get("Content-Type", "").lower()
            data = resp.read(15_000_000)
        if not data or (ctype and not ctype.startswith("image/")):
            print(f"WARN: Skipping non-image URL ({ctype}): {url}", file=sys.stderr)
            return False
    except Exception as exc:
        print(f"WARN: Could not download image {url}: {exc}", file=sys.stderr)
        return False

    try:
        import io
        from PIL import Image

        img = Image.open(io.BytesIO(data)).convert("RGB")
        img.thumbnail((1600, 1600))
        img.save(dest, "JPEG", quality=92)
    except ImportError:
        dest.write_bytes(data)
    except Exception as exc:
        print(f"WARN: Image decode failed for {url}: {exc}", file=sys.stderr)
        return False
    return True


def build_caption(product_name: str, price: str, description: str,
                  base_caption: str, affiliate_url: str) -> str:
    if base_caption:
        caption = base_caption.strip()
    else:
        parts = [product_name]
        if price:
            parts.append(f"for just {price}")
        first = " ".join(parts) + "."
        lines = [first]
        if description:
            lines.append(description.strip())
        lines.append("Link in bio to check it out.")
        caption = " ".join(lines)

    if affiliate_url and "#ad" not in caption.lower() and "affiliate" not in caption.lower():
        caption += "\n\n(Affiliate link — I may earn a small commission at no extra cost to you.)"
    return caption


def build_hashtags(garment_type: str, custom: str) -> str:
    if custom:
        return custom.strip()
    defaults = {
        "saree": "#saree #sareelove #ethnicwear #indianfashion #budgetfinds #fashionreels #ad",
        "kurti": "#kurti #kurtiset #ethnicwear #indianfashion #budgetfinds #fashionreels #ad",
        "lehenga": "#lehenga #festivewear #indianfashion #weddingguest #fashionreels #ad",
        "dress": "#dress #womensfashion #outfitideas #budgetfinds #fashionreels #ad",
        "top": "#tops #womensfashion #outfitideas #budgetfinds #fashionreels #ad",
    }
    return defaults.get(garment_type, "#womensfashion #ethnicwear #outfitideas #budgetfinds #fashionreels #ad")


def main():
    ap = argparse.ArgumentParser(description="Ingest product link/images into products/<slug>/")
    ap.add_argument("--slug", default="")
    ap.add_argument("--product-name", default="")
    ap.add_argument("--source-url", default="")
    ap.add_argument("--image-urls", default="", help="Comma or newline separated direct image URLs")
    ap.add_argument("--affiliate-url", default="")
    ap.add_argument("--price", default="")
    ap.add_argument("--garment-type", default="auto")
    ap.add_argument("--description", default="")
    ap.add_argument("--title-line1", default="Best Deals")
    ap.add_argument("--title-line2", default="")
    ap.add_argument("--details", default="", help="Pipe or newline separated highlight bullets")
    ap.add_argument("--cta", default="")
    ap.add_argument("--caption", default="")
    ap.add_argument("--hashtags", default="")
    ap.add_argument("--issue-body", default="", help="Optional raw GitHub Issue Form body")
    ap.add_argument("--products-root", default="products")
    ap.add_argument("--queue", default="queue.json")
    ap.add_argument("--enqueue", action="store_true")
    ap.add_argument("--skip-fetch", action="store_true", help="Skip network calls to source_url")
    args = ap.parse_args()

    # Merge GitHub Issue Form fields if provided (explicit CLI flags win)
    if args.issue_body:
        sec = parse_issue_body(args.issue_body)
        args.product_name = args.product_name or sec.get("product name", "")
        args.slug = args.slug or sec.get("slug (optional)", "")
        args.garment_type = (
            args.garment_type
            if args.garment_type != "auto"
            else sec.get("garment type", "auto")
        )
        args.source_url = args.source_url or sec.get("product url (optional)", "")
        args.image_urls = args.image_urls or sec.get("direct image urls", "")
        args.affiliate_url = args.affiliate_url or sec.get("affiliate link", "")
        args.price = args.price or sec.get("price", "")
        args.description = args.description or sec.get("outfit description", "")
        args.details = args.details or sec.get("highlight bullets (one per line)", "")
        args.cta = args.cta or sec.get("call to action", "")
        args.caption = args.caption or sec.get("caption (optional)", "")
        args.hashtags = args.hashtags or sec.get("hashtags (optional)", "")

    meta = {"title": "", "description": "", "images": []}
    if args.source_url and not args.skip_fetch:
        meta = fetch_og_metadata(args.source_url)

    product_name = (args.product_name or meta["title"] or "New Fashion Find").strip()
    slug = slugify(args.slug or product_name)
    description = (args.description or meta["description"] or product_name).strip()
    garment_type = classify_garment(f"{product_name} {description}", args.garment_type)

    product_dir = Path(args.products_root) / slug
    product_dir.mkdir(parents=True, exist_ok=True)

    # Prefer explicit image URLs, fall back to og:image from source_url
    urls = split_urls(args.image_urls)
    for u in meta["images"]:
        if u not in urls:
            urls.append(u)

    downloaded = []
    if not args.skip_fetch:
        for slot, url in zip(IMAGE_SLOTS, urls):
            dest = product_dir / slot
            if download_image(url, dest):
                downloaded.append(str(dest))

    # Build bullets
    raw_details = re.split(r"[\n|]+", args.details) if args.details else []
    details = [d.strip(" -•\t") for d in raw_details if d.strip(" -•\t")][:3]
    if not details and args.price:
        details.append(f"Only {args.price}")

    cta = (args.cta or "LINK IN BIO").strip()
    caption = build_caption(product_name, args.price, description, args.caption, args.affiliate_url)
    hashtags = build_hashtags(garment_type, args.hashtags)

    product_json = {
        "product_name": product_name,
        "garment_type": garment_type,
        "price": args.price,
        "source_url": args.source_url,
        "affiliate_url": args.affiliate_url,
        "title_line1": args.title_line1,
        "title_line2": args.title_line2 or product_name[:32],
        "description": description,
        "details": details,
        "look_text": "The full look",
        "cta": cta,
        "caption": caption,
        "hashtags": hashtags,
    }
    product_json_path = product_dir / "product.json"
    with open(product_json_path, "w", encoding="utf-8") as f:
        json.dump(product_json, f, indent=2, ensure_ascii=False)
        f.write("\n")

    if args.enqueue:
        import queue_manager as qm

        qpath = Path(args.queue)
        data = qm.load_queue(qpath)
        full_caption = (caption + ("\n\n" + hashtags if hashtags else "")).strip()
        existing = qm.find_item(data, slug)
        if existing:
            existing.update({
                "product_dir": str(product_dir),
                "product_name": product_name,
                "garment_type": garment_type,
                "price": args.price,
                "source_url": args.source_url or existing.get("source_url", ""),
                "affiliate_url": args.affiliate_url or existing.get("affiliate_url", ""),
                "caption": full_caption,
                "status": "pending",
            })
        else:
            data["items"].append({
                "slug": slug,
                "product_dir": str(product_dir),
                "product_name": product_name,
                "garment_type": garment_type,
                "price": args.price,
                "source_url": args.source_url,
                "affiliate_url": args.affiliate_url,
                "status": "pending",
                "video_url": "",
                "cover_url": "",
                "caption": full_caption,
                "attempts": 0,
                "last_error": "",
                "ig_media_id": "",
                "ig_permalink": "",
                "posted_at": "",
                "created_at": qm.utc_now(),
            })
        qm.save_queue(qpath, data)

    result = {
        "slug": slug,
        "product_dir": str(product_dir),
        "garment_type": garment_type,
        "images_downloaded": len(downloaded),
        "has_package_image": any((product_dir / f"package{ext}").exists() for ext in (".jpg", ".jpeg", ".png", ".webp")),
        "product_json": str(product_json_path),
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
