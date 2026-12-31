#!/usr/bin/env python3
"""
Product reel maker — free route, runs in GitHub Actions.

Format (modelled on the reference reel):
  Scene 1 (hook)   : product package photo + anime model cutout + big title
  Scene 2 (detail) : close-up photo, slow zoom, detail bullets
  Scene 3 (look)   : flat-lay / second photo, slow zoom
  Scene 4 (CTA)    : try-on photo (or package) + anime model + "COMMENT LINK"

Anime model providers (--provider):
  auto        anime.png in the product folder if present,
              else Cloudflare Workers AI if its secrets are set,
              else Pollinations (free, no key, approximate design)
  cloudflare  FLUX.2 [klein] 4B on Workers AI, using your product photo as a
              reference image, so the outfit design stays close to the real
              product. Free daily allowance; needs CLOUDFLARE_ACCOUNT_ID and
              CLOUDFLARE_API_TOKEN secrets.
  pollinations Free, no key, text-to-image only. It cannot see your product,
              so colours/design are approximate and a small logo is baked in.
  manual      Use anime.png you generated yourself (e.g. free in the Gemini
              app from the product photo) and committed to the product folder.
              Best exact-design quality at zero cost.

Everything else is Pillow + rembg (background removal) + FFmpeg. No paid API.
"""
import argparse
import base64
import io
import json
import math
import os
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H, FPS = 1080, 1920, 24
SCENE_SECONDS = [3.0, 3.0, 3.0, 3.0]
FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
]


def font(size):
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def find_image(folder, *names):
    for name in names:
        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            p = folder / f"{name}{ext}"
            if p.exists():
                return p
    return None


# ---------------------------------------------------------------- anime model
def anime_prompt(product):
    desc = product.get("description", product.get("product_name", "the outfit"))
    return (
        "Create a full-body anime illustration of a young woman with long wavy "
        "black hair wearing EXACTLY the outfit shown in image 0: "
        f"{desc}. Keep the same colours, neckline, sleeve length, embroidery "
        "pattern and placement, and the same bottom garment as the reference "
        "product. Standing pose, head to shoes fully visible, plain pure "
        "white background, clean anime style, no text, no logo, no watermark, "
        "no other people, no package, no hands holding anything."
    )


def gen_cloudflare(product, reference_path, out_path):
    account = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    if not account or not token:
        raise SystemExit(
            "Cloudflare provider needs CLOUDFLARE_ACCOUNT_ID and "
            "CLOUDFLARE_API_TOKEN secrets (see README)."
        )
    # FLUX.2 klein reference images must be smaller than 512x512.
    ref = Image.open(reference_path).convert("RGB")
    ref.thumbnail((500, 500))
    buf = io.BytesIO()
    ref.save(buf, "JPEG", quality=90)
    buf.seek(0)
    url = (
        f"https://api.cloudflare.com/client/v4/accounts/{account}"
        "/ai/run/@cf/black-forest-labs/flux-2-klein-4b"
    )
    resp = requests.post(
        url,
        headers={"Authorization": f"Bearer {token}"},
        files={"input_image_0": ("reference.jpg", buf, "image/jpeg")},
        data={
            "prompt": anime_prompt(product),
            "width": "768",
            "height": "1024",
        },
        timeout=180,
    )
    if resp.status_code != 200:
        raise SystemExit(f"Cloudflare Workers AI failed ({resp.status_code}): {resp.text[:400]}")
    ctype = resp.headers.get("content-type", "")
    if ctype.startswith("image/"):
        out_path.write_bytes(resp.content)
        return
    data = resp.json()
    b64 = (data.get("result") or {}).get("image")
    if not b64:
        raise SystemExit(f"Cloudflare returned no image: {str(data)[:400]}")
    out_path.write_bytes(base64.b64decode(b64))


def gen_pollinations(product, out_path):
    desc = product.get("description", product.get("product_name", "an elegant outfit"))
    prompt = (
        "full body anime girl standing, long wavy black hair, wearing "
        f"{desc}, plain pure white background, clean anime illustration, "
        "head to shoes visible, no text"
    )
    url = (
        "https://image.pollinations.ai/prompt/"
        + urllib.parse.quote(prompt)
        + "?width=576&height=768&seed=7"
    )
    # Free tier: one image at a time, at least ~45s apart per IP.
    for attempt in range(4):
        resp = requests.get(url, timeout=180, headers={"User-Agent": "Mozilla/5.0"})
        if resp.status_code == 200 and resp.headers.get("content-type", "").startswith("image/"):
            out_path.write_bytes(resp.content)
            return
        wait = int(resp.headers.get("Retry-After", "50"))
        print(f"Pollinations busy ({resp.status_code}), waiting {wait}s (attempt {attempt + 1}/4)")
        time.sleep(min(wait, 90))
    raise SystemExit("Pollinations did not return an image after retries.")


def cutout(anime_path):
    """Remove the background -> transparent PNG of the model."""
    img = Image.open(anime_path).convert("RGB")
    try:
        from rembg import new_session, remove

        # Lightweight human-segmentation model on purpose: rembg's default
        # model is ~977 MB and can OOM small runners. This one is ~170 MB.
        session = new_session("u2net_human_seg")
        out = remove(img, session=session)
        print("Background removed with rembg (u2net_human_seg)")
    except Exception as exc:  # rembg missing/failed: white-chroma fallback
        print(f"rembg unavailable ({exc}); using white-background chroma fallback")
        rgba = img.convert("RGBA")
        px = rgba.load()
        for y in range(rgba.height):
            for x in range(rgba.width):
                r, g, b, _ = px[x, y]
                if r > 235 and g > 235 and b > 235:
                    px[x, y] = (r, g, b, 0)
        out = rgba
    bbox = out.getbbox()
    return out.crop(bbox) if bbox else out


# ------------------------------------------------------------------- scenes
def cover(img, w=W, h=H):
    scale = max(w / img.width, h / img.height)
    resized = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
    x = (resized.width - w) // 2
    y = (resized.height - h) // 2
    return resized.crop((x, y, x + w, y + h))


def zoom_frame(big_bg, t):
    """big_bg is cover() at 1.1x; crop a slowly shrinking window."""
    scale = 1.10 - 0.08 * t  # 1.10 -> 1.02 over the scene
    cw, ch = round(W * scale), round(H * scale)
    x = (big_bg.width - cw) // 2
    y = (big_bg.height - ch) // 2
    return big_bg.crop((x, y, x + cw, y + ch)).resize((W, H), Image.LANCZOS)


def text_overlay(lines, y=110):
    """lines: [(text, size, colour)] centred, with a soft dark band behind."""
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    band_h = sum(size + 26 for _, size, _ in lines) + 40
    band = Image.new("RGBA", (W, band_h), (0, 0, 0, 90))
    band = band.filter(ImageFilter.GaussianBlur(30))
    overlay.alpha_composite(band, (0, y - 30))
    cy = y
    for text, size, colour in lines:
        f = font(size)
        bbox = draw.textbbox((0, 0), text, font=f, stroke_width=3)
        tw = bbox[2] - bbox[0]
        draw.text(((W - tw) / 2 - bbox[0], cy), text, font=f, fill=colour,
                  stroke_width=3, stroke_fill=(60, 30, 60, 255))
        cy += size + 26
    return overlay


def pill_overlay(text, y=1620, size=64):
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    f = font(size)
    bbox = draw.textbbox((0, 0), text, font=f)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    pad_x, pad_y = 56, 30
    x0 = (W - tw) / 2 - pad_x
    draw.rounded_rectangle(
        [x0, y, x0 + tw + pad_x * 2, y + th + pad_y * 2],
        radius=60, fill=(255, 209, 26, 255),
    )
    draw.text(((W - tw) / 2 - bbox[0], y + pad_y - bbox[1]), text, font=f,
              fill=(40, 20, 40, 255))
    return overlay


def fade(overlay, alpha):
    if alpha >= 1:
        return overlay
    out = overlay.copy()
    out.putalpha(out.getchannel("A").point(lambda a: int(a * alpha)))
    return out


def ease_out(t):
    return 1 - (1 - t) ** 3


class Scene:
    def __init__(self, bg_path, overlay, model=None, model_side="left",
                 model_height=1250):
        self.big_bg = cover(Image.open(bg_path).convert("RGB"),
                            round(W * 1.12), round(H * 1.12))
        self.overlay = overlay
        self.model = None
        if model is not None:
            scale = model_height / model.height
            self.model = model.resize(
                (round(model.width * scale), model_height), Image.LANCZOS)
        self.model_side = model_side

    def frame(self, t):
        """t: 0..1 progress through this scene."""
        img = zoom_frame(self.big_bg, t).convert("RGBA")
        if self.model is not None:
            slide = ease_out(min(t / 0.22, 1.0))  # slide in over ~0.65s
            bob = round(math.sin(t * math.pi * 4) * 8)
            target_x = 10 if self.model_side == "left" else W - self.model.width - 10
            start_x = -self.model.width if self.model_side == "left" else W
            x = round(start_x + (target_x - start_x) * slide)
            y = H - self.model.height - 210 + bob
            # soft shadow
            shadow = Image.new("RGBA", self.model.size, (0, 0, 0, 0))
            shadow.putalpha(self.model.getchannel("A").point(lambda a: a // 3))
            shadow = shadow.filter(ImageFilter.GaussianBlur(12))
            img.alpha_composite(shadow, (x + 14, y + 18))
            img.alpha_composite(self.model, (x, y))
        img.alpha_composite(fade(self.overlay, min(t / 0.15, 1.0)))
        return img.convert("RGB")


def build_scenes(product, folder, model):
    package = find_image(folder, "package", "product", "main")
    if package is None:
        raise SystemExit(f"No package.jpg/product.jpg found in {folder}")
    detail = find_image(folder, "detail", "closeup") or package
    flatlay = find_image(folder, "flatlay", "look", "second") or detail
    tryon = find_image(folder, "tryon", "model", "worn") or package

    title1 = product.get("title_line1", "New Find")
    title2 = product.get("title_line2", product.get("product_name", ""))
    details = product.get("details", [])[:3]
    cta = product.get("cta", "COMMENT LINK")

    scenes = [
        Scene(package,
              text_overlay([(title1, 92, (255, 224, 84, 255)),
                            (title2, 76, (255, 214, 232, 255))]),
              model=model, model_side="left", model_height=1180),
        Scene(detail,
              text_overlay([(d, 58, (255, 255, 255, 255)) for d in details]
                           or [("Look at the details", 64, (255, 255, 255, 255))],
                           y=140)),
        Scene(flatlay,
              text_overlay([(product.get("look_text", "The full look"), 76,
                             (255, 224, 84, 255))], y=140)),
        Scene(tryon,
              pill_overlay(cta),
              model=model, model_side="right", model_height=1100),
    ]
    return scenes


# ------------------------------------------------------------------- render
def render(scenes, out_path, music_path):
    total_frames = int(sum(SCENE_SECONDS) * FPS)
    fade_frames = int(0.35 * FPS)
    cmd = [
        "ffmpeg", "-y",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
        "-r", str(FPS), "-i", "-",
    ]
    if music_path and Path(music_path).exists():
        cmd += ["-stream_loop", "-1", "-i", str(music_path)]
        audio = ["-map", "0:v", "-map", "1:a", "-af",
                 f"volume=0.85,afade=t=out:st={sum(SCENE_SECONDS) - 1}:d=1",
                 "-c:a", "aac", "-b:a", "160k", "-shortest"]
    else:
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
        audio = ["-map", "0:v", "-map", "1:a", "-c:a", "aac", "-shortest"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "19",
            "-preset", "medium", "-movflags", "+faststart", *audio, str(out_path)]

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    starts, acc = [], 0
    for secs in SCENE_SECONDS:
        starts.append(acc)
        acc += int(secs * FPS)

    def scene_frame(idx, local_frame):
        frames = int(SCENE_SECONDS[idx] * FPS)
        return scenes[idx].frame(min(local_frame / max(frames - 1, 1), 1.0))

    cover_frame = None
    for n in range(total_frames):
        idx = max(i for i, s in enumerate(starts) if n >= s)
        local = n - starts[idx]
        frame = scene_frame(idx, local)
        # crossfade into the next scene
        frames_here = int(SCENE_SECONDS[idx] * FPS)
        if idx + 1 < len(scenes) and local >= frames_here - fade_frames:
            nxt = scene_frame(idx + 1, local - (frames_here - fade_frames))
            alpha = (local - (frames_here - fade_frames)) / fade_frames
            frame = Image.blend(frame, nxt, alpha)
        if n == int(1.2 * FPS):
            cover_frame = frame.copy()
        proc.stdin.write(frame.tobytes())
    proc.stdin.close()
    err = proc.stderr.read().decode(errors="replace")
    if proc.wait() != 0:
        raise SystemExit(f"FFmpeg failed:\n{err[-2000:]}")
    return cover_frame


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--product-dir", default="products/example")
    ap.add_argument("--out-dir", default="output")
    ap.add_argument("--provider", default="auto",
                    choices=["auto", "cloudflare", "pollinations", "manual"])
    args = ap.parse_args()

    folder = Path(args.product_dir)
    product = load_json(folder / "product.json")
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    anime_path = find_image(folder, "anime")
    provider = args.provider
    if provider == "auto":
        if anime_path:
            provider = "manual"
        elif os.environ.get("CLOUDFLARE_ACCOUNT_ID") and os.environ.get("CLOUDFLARE_API_TOKEN"):
            provider = "cloudflare"
        else:
            provider = "pollinations"
    print(f"Anime model provider: {provider}")

    generated = out_dir / "anime-generated.png"
    if provider == "manual":
        if not anime_path:
            raise SystemExit("Manual provider needs anime.png in the product folder.")
        model_img_path = anime_path
    elif provider == "cloudflare":
        reference = find_image(folder, "flatlay", "package", "product", "main")
        gen_cloudflare(product, reference, generated)
        model_img_path = generated
    else:
        gen_pollinations(product, generated)
        model_img_path = generated

    model = cutout(model_img_path)
    model.save(out_dir / "anime-cutout.png")

    scenes = build_scenes(product, folder, model)
    music_path = None
    for candidate in (folder / "music.mp3", Path("assets/music.mp3")):
        if candidate.exists():
            music_path = candidate
            break
    print("Music:", music_path or "silent (add a trending sound in the Instagram app)")

    out_path = out_dir / "reel.mp4"
    cover_frame = render(scenes, out_path, music_path)
    if cover_frame is not None:
        cover_frame.save(out_dir / "cover.jpg", quality=92)

    caption = product.get("caption", product.get("product_name", ""))
    hashtags = product.get("hashtags", "")
    (out_dir / "caption.txt").write_text(
        (caption + ("\n\n" + hashtags if hashtags else "")).strip() + "\n",
        encoding="utf-8")
    print(f"Done: {out_path} ({out_path.stat().st_size // 1024} KB), "
          f"cover.jpg, caption.txt in {out_dir}/")


if __name__ == "__main__":
    main()
