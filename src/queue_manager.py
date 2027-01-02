#!/usr/bin/env python3
"""
Manage queue.json for the GitHub-first affiliate reel pipeline.

Replaces PostgreSQL + Redis queues with a versioned JSON file in Git.
Statuses: pending -> needs_review | ready -> posted | failed
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

VALID_STATUSES = {"pending", "generated", "needs_review", "ready", "posted", "failed"}
DEFAULT_QUEUE = Path("queue.json")


def utc_now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def load_queue(path: Path) -> dict:
    if not path.exists():
        return {"version": 1, "items": []}
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise SystemExit(f"Invalid queue format in {path}")
    return data


def save_queue(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


def find_item(data: dict, slug: str):
    for item in data["items"]:
        if item.get("slug") == slug:
            return item
    return None


def cmd_next(args):
    data = load_queue(Path(args.queue))
    for item in data["items"]:
        if item.get("status") == args.status:
            if args.format == "slug":
                print(item["slug"])
            else:
                print(json.dumps(item, ensure_ascii=False))
            return
    if args.format == "json":
        print("{}")


def cmd_add(args):
    path = Path(args.queue)
    data = load_queue(path)
    if args.status not in VALID_STATUSES:
        raise SystemExit(f"Invalid status '{args.status}'. Must be one of {sorted(VALID_STATUSES)}")

    existing = find_item(data, args.slug)
    entry = existing or {
        "slug": args.slug,
        "product_dir": args.product_dir or f"products/{args.slug}",
        "product_name": args.product_name or args.slug,
        "garment_type": args.garment_type or "unknown",
        "price": args.price or "",
        "source_url": args.source_url or "",
        "affiliate_url": args.affiliate_url or "",
        "status": args.status,
        "video_url": "",
        "cover_url": "",
        "caption": args.caption or "",
        "attempts": 0,
        "last_error": "",
        "ig_media_id": "",
        "ig_permalink": "",
        "posted_at": "",
        "created_at": utc_now(),
    }
    if existing:
        if args.product_dir:
            entry["product_dir"] = args.product_dir
        if args.product_name:
            entry["product_name"] = args.product_name
        if args.garment_type:
            entry["garment_type"] = args.garment_type
        if args.price:
            entry["price"] = args.price
        if args.source_url:
            entry["source_url"] = args.source_url
        if args.affiliate_url:
            entry["affiliate_url"] = args.affiliate_url
        if args.caption:
            entry["caption"] = args.caption
        if args.reset_status:
            entry["status"] = args.status
    else:
        data["items"].append(entry)

    save_queue(path, data)
    print(json.dumps(entry, indent=2, ensure_ascii=False))


def cmd_update(args):
    path = Path(args.queue)
    data = load_queue(path)
    item = find_item(data, args.slug)
    if item is None:
        raise SystemExit(f"Slug '{args.slug}' not found in {path}")

    if args.status is not None:
        if args.status not in VALID_STATUSES:
            raise SystemExit(f"Invalid status '{args.status}'. Must be one of {sorted(VALID_STATUSES)}")
        item["status"] = args.status
    if args.video_url is not None:
        item["video_url"] = args.video_url
    if args.cover_url is not None:
        item["cover_url"] = args.cover_url
    if args.caption is not None:
        item["caption"] = args.caption
    if args.garment_type is not None:
        item["garment_type"] = args.garment_type
    if args.ig_media_id is not None:
        item["ig_media_id"] = args.ig_media_id
    if args.ig_permalink is not None:
        item["ig_permalink"] = args.ig_permalink
    if args.last_error is not None:
        item["last_error"] = args.last_error
    if args.increment_attempts:
        item["attempts"] = int(item.get("attempts", 0)) + 1
    if args.mark_posted:
        item["status"] = "posted"
        item["posted_at"] = utc_now()
        item["last_error"] = ""

    save_queue(path, data)
    print(json.dumps(item, indent=2, ensure_ascii=False))


def cmd_validate(args):
    path = Path(args.queue)
    data = load_queue(path)
    seen = set()
    errors = []
    for i, item in enumerate(data["items"]):
        slug = item.get("slug", "")
        if not slug:
            errors.append(f"items[{i}]: missing slug")
            continue
        if slug in seen:
            errors.append(f"items[{i}]: duplicate slug '{slug}'")
        seen.add(slug)

        status = item.get("status", "")
        if status not in VALID_STATUSES:
            errors.append(f"{slug}: invalid status '{status}'")

        pdir = Path(item.get("product_dir", ""))
        if not pdir or not pdir.exists():
            errors.append(f"{slug}: product_dir does not exist: '{pdir}'")
        elif not (pdir / "product.json").exists():
            errors.append(f"{slug}: missing {pdir / 'product.json'}")

        if status == "ready" and not item.get("video_url", "").startswith("https://"):
            errors.append(f"{slug}: status is 'ready' but video_url is not a public https:// URL")

    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        raise SystemExit(1)
    print(f"Queue valid: {len(data['items'])} item(s).")


def cmd_export_catalog(args):
    data = load_queue(Path(args.queue))
    out_path = Path(args.out)
    catalog_items = []
    for item in data["items"]:
        if item.get("status") not in {"ready", "posted"}:
            continue
        if not item.get("affiliate_url"):
            continue
        catalog_items.append({
            "slug": item["slug"],
            "product_name": item.get("product_name") or item["slug"],
            "garment_type": item.get("garment_type", "ethnic"),
            "price": item.get("price", ""),
            "affiliate_url": item["affiliate_url"],
            "cover_url": item.get("cover_url", ""),
            "video_url": item.get("video_url", ""),
            "ig_permalink": item.get("ig_permalink", ""),
            "status": item["status"],
            "posted_at": item.get("posted_at", ""),
        })
    # Most recently posted/added first
    catalog_items.reverse()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "updated_at": utc_now(),
                "disclosure": "This page contains affiliate links. We may earn a small commission at no extra cost to you.",
                "items": catalog_items,
            },
            f,
            indent=2,
            ensure_ascii=False,
        )
        f.write("\n")
    print(f"Exported {len(catalog_items)} catalog item(s) to {out_path}")


def main():
    ap = argparse.ArgumentParser(description="Manage queue.json for affiliate reels")
    ap.add_argument("--queue", default=str(DEFAULT_QUEUE))
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_next = sub.add_parser("next", help="Get next item with given status")
    p_next.add_argument("--status", default="ready")
    p_next.add_argument("--format", choices=["slug", "json"], default="json")
    p_next.set_defaults(func=cmd_next)

    p_add = sub.add_parser("add", help="Add or update a product in queue.json")
    p_add.add_argument("--slug", required=True)
    p_add.add_argument("--product-dir")
    p_add.add_argument("--product-name")
    p_add.add_argument("--garment-type", default="unknown")
    p_add.add_argument("--price", default="")
    p_add.add_argument("--source-url", default="")
    p_add.add_argument("--affiliate-url", default="")
    p_add.add_argument("--caption", default="")
    p_add.add_argument("--status", default="pending")
    p_add.add_argument("--reset-status", action="store_true")
    p_add.set_defaults(func=cmd_add)

    p_upd = sub.add_parser("update", help="Update fields on an existing queue item")
    p_upd.add_argument("--slug", required=True)
    p_upd.add_argument("--status")
    p_upd.add_argument("--video-url")
    p_upd.add_argument("--cover-url")
    p_upd.add_argument("--caption")
    p_upd.add_argument("--garment-type")
    p_upd.add_argument("--ig-media-id")
    p_upd.add_argument("--ig-permalink")
    p_upd.add_argument("--last-error")
    p_upd.add_argument("--increment-attempts", action="store_true")
    p_upd.add_argument("--mark-posted", action="store_true")
    p_upd.set_defaults(func=cmd_update)

    p_val = sub.add_parser("validate", help="Validate queue.json schema and paths")
    p_val.set_defaults(func=cmd_validate)

    p_exp = sub.add_parser("export-catalog", help="Export static catalog.json for GitHub Pages")
    p_exp.add_argument("--out", default="docs/catalog.json")
    p_exp.set_defaults(func=cmd_export_catalog)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
