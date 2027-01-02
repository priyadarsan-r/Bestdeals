#!/usr/bin/env python3
"""
Publish an Instagram Reel via the Meta Graph API using a public HTTPS MP4 URL.

Required env vars (unless --dry-run):
  IG_USER_ID        Instagram Business/Creator account ID
  IG_ACCESS_TOKEN   Long-lived Meta Graph API token with instagram_content_publish
Optional env vars:
  IG_GRAPH_VERSION  default: v21.0
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


def check_url_reachable(url: str, timeout: int = 20) -> tuple[bool, str]:
    try:
        req = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = resp.headers.get("Content-Type", "")
            return 200 <= resp.status < 400, f"HTTP {resp.status} ({ctype})"
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code}"
    except Exception as exc:
        return False, str(exc)


def graph_post(url: str, params: dict, timeout: int = 60) -> dict:
    body = urllib.parse.urlencode(params).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Graph API POST failed ({exc.code}): {detail[:500]}")


def graph_get(url: str, params: dict, timeout: int = 60) -> dict:
    full = f"{url}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(full, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Graph API GET failed ({exc.code}): {detail[:500]}")


def main():
    ap = argparse.ArgumentParser(description="Publish a Reel to Instagram via Meta Graph API")
    ap.add_argument("--video-url", required=True)
    ap.add_argument("--cover-url", default="")
    ap.add_argument("--caption", required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--poll-timeout", type=int, default=300)
    ap.add_argument("--github-output", default="")
    args = ap.parse_args()

    if not args.video_url.startswith("https://"):
        raise SystemExit(f"Meta Graph API requires a public https:// video URL, got: {args.video_url}")

    ok, detail = check_url_reachable(args.video_url)
    print(f"Video URL check: {'OK' if ok else 'WARN'} — {detail}")
    if not ok and not args.dry_run:
        raise SystemExit(f"Video URL is not publicly reachable: {args.video_url} ({detail})")

    payload = {
        "media_type": "REELS",
        "video_url": args.video_url,
        "caption": args.caption,
        "share_to_feed": "true",
    }
    if args.cover_url and args.cover_url.startswith("https://"):
        payload["cover_url"] = args.cover_url

    if args.dry_run:
        print(json.dumps({"dry_run": True, "url_reachable": ok, "payload": payload}, indent=2, ensure_ascii=False))
        return

    ig_user_id = os.environ.get("IG_USER_ID", "").strip()
    token = os.environ.get("IG_ACCESS_TOKEN", "").strip()
    version = os.environ.get("IG_GRAPH_VERSION", "v21.0").strip() or "v21.0"
    if not ig_user_id or not token:
        raise SystemExit("Missing IG_USER_ID or IG_ACCESS_TOKEN environment variables.")

    base = f"https://graph.facebook.com/{version}"
    payload["access_token"] = token

    # Step 1: Create media container
    created = graph_post(f"{base}/{ig_user_id}/media", payload)
    creation_id = created.get("id")
    if not creation_id:
        raise RuntimeError(f"No creation_id returned: {created}")
    print(f"Created Instagram media container: {creation_id}")

    # Step 2: Poll processing status
    deadline = time.time() + args.poll_timeout
    status_code = "IN_PROGRESS"
    while time.time() < deadline:
        info = graph_get(
            f"{base}/{creation_id}",
            {"fields": "status_code,status", "access_token": token},
        )
        status_code = info.get("status_code", "UNKNOWN")
        print(f"Container status: {status_code}")
        if status_code == "FINISHED":
            break
        if status_code in {"ERROR", "EXPIRED"}:
            raise RuntimeError(f"Instagram container failed: {info}")
        time.sleep(10)
    else:
        raise RuntimeError(f"Timed out waiting for container {creation_id} (last status: {status_code})")

    # Step 3: Publish Reel
    published = graph_post(
        f"{base}/{ig_user_id}/media_publish",
        {"creation_id": creation_id, "access_token": token},
    )
    media_id = published.get("id", "")
    permalink = ""
    if media_id:
        try:
            meta = graph_get(
                f"{base}/{media_id}",
                {"fields": "permalink", "access_token": token},
            )
            permalink = meta.get("permalink", "")
        except Exception as exc:
            print(f"WARN: Could not fetch permalink: {exc}", file=sys.stderr)

    result = {"ig_media_id": media_id, "ig_permalink": permalink}
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as f:
            f.write(f"ig_media_id={media_id}\n")
            f.write(f"ig_permalink={permalink}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
