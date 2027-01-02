#!/usr/bin/env python3
"""
Serverless GPU adapter for virtual try-on (FASHN VTON 1.5 / Saree workflow)
and optional image-to-video motion generation (Wan2.2 I2V), plus FFmpeg
assembly into a 1080x1920 vertical Reel.

Expected HTTP contract for your serverless GPU endpoints (Modal / RunPod /
custom FastAPI wrapper):
  - VTON_API_URL / SAREE_API_URL:
      POST JSON: { "garment_image_b64": "...", "garment_type": "...",
                   "prompt": "...", "seed": 42 }
      Response: either raw image/* bytes OR JSON { "image_b64": "..." }
                or { "image_url": "https://..." }
  - VIDEO_API_URL (optional, e.g., Wan2.2 I2V):
      POST JSON: { "image_b64": "...", "prompt": "...", "seed": 42 }
      Response: either raw video/mp4 bytes OR JSON { "video_b64": "..." }
                or { "video_url": "https://..." }

Optional bearer token: GPU_API_TOKEN.
Exit codes:
  0 = success (output/reel.mp4, output/cover.jpg, output/caption.txt created)
  2 = quality check failed after retries (mark item needs_review; do not auto-post)
"""
import argparse
import base64
import json
import os
import subprocess
import sys
from pathlib import Path

W, H, FPS = 1080, 1920, 24


def load_json(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def find_image(folder: Path, *names):
    for name in names:
        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            p = folder / f"{name}{ext}"
            if p.exists():
                return p
    return None


def b64_file(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode("ascii")


def route_endpoint(garment_type: str):
    """Route sarees to a dedicated drape/editing endpoint; others to VTON."""
    gt = (garment_type or "").lower()
    if gt == "saree":
        return "saree", os.environ.get("SAREE_API_URL", "").strip()
    return "vton", os.environ.get("VTON_API_URL", "").strip()


def call_gpu_json(url: str, payload: dict, out_path: Path, expect_kind: str, timeout: int = 300):
    import requests

    headers = {"Content-Type": "application/json"}
    token = os.environ.get("GPU_API_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    resp = requests.post(url, json=payload, headers=headers, timeout=timeout)
    if resp.status_code >= 400:
        raise RuntimeError(f"GPU endpoint HTTP {resp.status_code}: {resp.text[:400]}")

    ctype = resp.headers.get("content-type", "").lower()
    if (expect_kind == "image" and ctype.startswith("image/")) or (
        expect_kind == "video" and ctype.startswith("video/")
    ):
        out_path.write_bytes(resp.content)
        return

    data = resp.json()
    b64_key = f"{expect_kind}_b64"
    url_key = f"{expect_kind}_url"
    if data.get(b64_key):
        out_path.write_bytes(base64.b64decode(data[b64_key]))
        return
    if data.get(url_key):
        dl = requests.get(data[url_key], timeout=180)
        dl.raise_for_status()
        out_path.write_bytes(dl.content)
        return
    raise RuntimeError(f"Unexpected response payload from {url}: {str(data)[:400]}")


def check_image_quality(path: Path) -> tuple[bool, str]:
    """
    Lightweight automated sanity checks before spending GPU budget on video.
    Plug in face/identity (InsightFace/ArcFace) or CLIP garment similarity
    checks on your GPU worker if desired.
    """
    if not path.exists() or path.stat().st_size < 10_000:
        return False, "output image missing or unexpectedly small"
    try:
        from PIL import Image, ImageStat

        img = Image.open(path).convert("RGB")
        w, h = img.size
        if w < 384 or h < 512:
            return False, f"resolution too low ({w}x{h})"
        ratio = h / max(w, 1)
        if ratio < 0.9 or ratio > 2.4:
            return False, f"unexpected aspect ratio ({w}x{h})"
        stat = ImageStat.Stat(img)
        avg_std = sum(stat.stddev) / 3.0
        if avg_std < 12.0:
            return False, f"image looks flat/blank (stddev={avg_std:.1f})"
    except ImportError:
        return True, "ok (Pillow not installed, size check only)"
    except Exception as exc:
        return False, f"image decode failed: {exc}"
    return True, "ok"


def assemble_from_motion_clip(clip_path: Path, out_mp4: Path, cover_path: Path, music_path):
    """Normalize a raw Wan2.2 motion clip to 1080x1920 H.264/AAC for Reels/Shorts."""
    vf = (
        f"scale={W}:{H}:force_original_aspect_ratio=increase,"
        f"crop={W}:{H},fps={FPS},format=yuv420p"
    )
    cmd = ["ffmpeg", "-y", "-i", str(clip_path)]
    if music_path and Path(music_path).exists():
        cmd += ["-stream_loop", "-1", "-i", str(music_path)]
        audio = ["-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "160k", "-shortest"]
    else:
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
        audio = ["-map", "0:v", "-map", "1:a", "-c:a", "aac", "-shortest"]
    cmd += [
        "-vf", vf,
        "-c:v", "libx264", "-crf", "19", "-preset", "medium",
        "-movflags", "+faststart",
        *audio,
        str(out_mp4),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg video assembly failed:\n{res.stderr[-2000:]}")

    cov = subprocess.run(
        ["ffmpeg", "-y", "-i", str(out_mp4), "-frames:v", "1", "-q:v", "2", str(cover_path)],
        capture_output=True, text=True,
    )
    if cov.returncode != 0:
        print(f"WARN: Cover extraction failed: {cov.stderr[-500:]}", file=sys.stderr)


def assemble_from_tryon_image(tryon_path: Path, out_mp4: Path, cover_path: Path, music_path):
    """Build a crisp 10s Ken Burns vertical Reel from a single try-on image when VIDEO_API_URL is unset."""
    frames = FPS * 10
    vf = (
        f"scale={W * 2}:{H * 2}:force_original_aspect_ratio=increase,"
        f"crop={W * 2}:{H * 2},"
        f"zoompan=z='min(zoom+0.0008,1.10)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={W}x{H}:fps={FPS},"
        "format=yuv420p"
    )
    cmd = ["ffmpeg", "-y", "-loop", "1", "-i", str(tryon_path)]
    if music_path and Path(music_path).exists():
        cmd += ["-stream_loop", "-1", "-i", str(music_path)]
        audio = ["-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "160k", "-shortest"]
    else:
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
        audio = ["-map", "0:v", "-map", "1:a", "-c:a", "aac", "-shortest"]
    cmd += [
        "-t", "10",
        "-vf", vf,
        "-c:v", "libx264", "-crf", "19", "-preset", "medium",
        "-movflags", "+faststart",
        *audio,
        str(out_mp4),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg image-to-reel failed:\n{res.stderr[-2000:]}")
    from PIL import Image
    Image.open(tryon_path).convert("RGB").save(cover_path, "JPEG", quality=92)


def main():
    ap = argparse.ArgumentParser(description="Call serverless GPU endpoints for VTON / Saree / Wan2.2")
    ap.add_argument("--product-dir", required=True)
    ap.add_argument("--out-dir", default="output")
    ap.add_argument("--garment-type", default="")
    ap.add_argument("--max-retries", type=int, default=2)
    args = ap.parse_args()

    folder = Path(args.product_dir)
    product = load_json(folder / "product.json")
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    garment_type = args.garment_type or product.get("garment_type", "dress")
    route_name, endpoint_url = route_endpoint(garment_type)
    print(f"Garment type: '{garment_type}' -> workflow route: '{route_name}'")

    if not endpoint_url:
        raise SystemExit(
            f"Missing GPU endpoint secret for route '{route_name}' "
            f"(set {'SAREE_API_URL' if route_name == 'saree' else 'VTON_API_URL'})."
        )

    garment_img = find_image(folder, "flatlay", "package", "product", "main")
    if garment_img is None:
        raise SystemExit(f"No product image found in {folder}")

    tryon_path = out_dir / "tryon-gpu.png"
    passed = False
    last_reason = ""
    for attempt in range(1, args.max_retries + 2):
        seed = 40 + attempt * 7
        print(f"Running {route_name} attempt {attempt} (seed={seed})...")
        payload = {
            "garment_image_b64": b64_file(garment_img),
            "garment_type": garment_type,
            "prompt": product.get("description", product.get("product_name", "")),
            "seed": seed,
        }
        call_gpu_json(endpoint_url, payload, tryon_path, expect_kind="image")
        ok, reason = check_image_quality(tryon_path)
        print(f"Quality check: {'PASS' if ok else 'FAIL'} ({reason})")
        if ok:
            passed = True
            break
        last_reason = reason

    if not passed:
        print(f"QC failed after retries: {last_reason}", file=sys.stderr)
        raise SystemExit(2)

    music_path = next((p for p in (folder / "music.mp3", Path("assets/music.mp3")) if p.exists()), None)
    out_mp4 = out_dir / "reel.mp4"
    cover_path = out_dir / "cover.jpg"

    video_url = os.environ.get("VIDEO_API_URL", "").strip()
    if video_url:
        motion_path = out_dir / "motion.mp4"
        print("Calling Wan2.2 / video endpoint...")
        call_gpu_json(
            video_url,
            {
                "image_b64": b64_file(tryon_path),
                "prompt": (
                    f"Natural fashion catalog motion, subtle fabric movement and slow camera push-in, "
                    f"model wearing {product.get('description', product.get('product_name', 'the outfit'))}"
                ),
                "seed": 42,
            },
            motion_path,
            expect_kind="video",
            timeout=600,
        )
        assemble_from_motion_clip(motion_path, out_mp4, cover_path, music_path)
    else:
        print("VIDEO_API_URL not set; assembling 1080x1920 Ken Burns reel from try-on image.")
        assemble_from_tryon_image(tryon_path, out_mp4, cover_path, music_path)

    caption = product.get("caption", product.get("product_name", ""))
    hashtags = product.get("hashtags", "")
    (out_dir / "caption.txt").write_text(
        (caption + ("\n\n" + hashtags if hashtags else "")).strip() + "\n",
        encoding="utf-8",
    )
    print(f"Done: {out_mp4} ({out_mp4.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
