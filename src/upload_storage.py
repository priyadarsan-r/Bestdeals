#!/usr/bin/env python3
"""
Upload reel.mp4 and cover.jpg to S3-compatible public object storage
(Cloudflare R2 recommended, AWS S3, Backblaze B2).

Required env vars (unless --dry-run):
  S3_ENDPOINT_URL       e.g. https://<account_id>.r2.cloudflarestorage.com
  S3_BUCKET             bucket name
  S3_ACCESS_KEY_ID      access key
  S3_SECRET_ACCESS_KEY  secret key
  S3_PUBLIC_BASE_URL    public HTTPS base URL mapped to the bucket
                        e.g. https://cdn.yourdomain.com or https://pub-xxx.r2.dev

Optional env vars:
  S3_REGION             default: auto
"""
import argparse
import json
import os
import sys
from pathlib import Path


def main():
    ap = argparse.ArgumentParser(description="Upload reel artifacts to public R2/S3 storage")
    ap.add_argument("--slug", required=True)
    ap.add_argument("--video", default="output/reel.mp4")
    ap.add_argument("--cover", default="output/cover.jpg")
    ap.add_argument("--prefix", default="reels")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--github-output", default="")
    args = ap.parse_args()

    video_path = Path(args.video)
    cover_path = Path(args.cover)
    if not video_path.exists():
        raise SystemExit(f"Video file not found: {video_path}")

    prefix = args.prefix.strip("/")
    video_key = f"{prefix}/{args.slug}/reel.mp4"
    cover_key = f"{prefix}/{args.slug}/cover.jpg"

    base_url = os.environ.get("S3_PUBLIC_BASE_URL", "https://example-bucket.r2.dev").rstrip("/")
    video_url = f"{base_url}/{video_key}"
    cover_url = f"{base_url}/{cover_key}" if cover_path.exists() else ""

    if args.dry_run:
        print(json.dumps({"dry_run": True, "video_url": video_url, "cover_url": cover_url}, indent=2))
        return

    endpoint = os.environ.get("S3_ENDPOINT_URL", "").strip()
    bucket = os.environ.get("S3_BUCKET", "").strip()
    access_key = os.environ.get("S3_ACCESS_KEY_ID", "").strip()
    secret_key = os.environ.get("S3_SECRET_ACCESS_KEY", "").strip()
    region = os.environ.get("S3_REGION", "auto").strip() or "auto"

    missing = [
        name for name, val in (
            ("S3_ENDPOINT_URL", endpoint),
            ("S3_BUCKET", bucket),
            ("S3_ACCESS_KEY_ID", access_key),
            ("S3_SECRET_ACCESS_KEY", secret_key),
            ("S3_PUBLIC_BASE_URL", os.environ.get("S3_PUBLIC_BASE_URL", "").strip()),
        )
        if not val
    ]
    if missing:
        raise SystemExit(f"Missing storage environment variables: {', '.join(missing)}")

    import boto3

    client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        region_name=region,
    )

    print(f"Uploading {video_path} -> s3://{bucket}/{video_key}")
    client.upload_file(
        str(video_path),
        bucket,
        video_key,
        ExtraArgs={"ContentType": "video/mp4", "CacheControl": "public, max-age=31536000"},
    )
    if cover_path.exists():
        print(f"Uploading {cover_path} -> s3://{bucket}/{cover_key}")
        client.upload_file(
            str(cover_path),
            bucket,
            cover_key,
            ExtraArgs={"ContentType": "image/jpeg", "CacheControl": "public, max-age=31536000"},
        )

    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as f:
            f.write(f"video_url={video_url}\n")
            f.write(f"cover_url={cover_url}\n")

    print(json.dumps({"video_url": video_url, "cover_url": cover_url}, indent=2))


if __name__ == "__main__":
    main()
