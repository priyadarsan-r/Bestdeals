# Bestdeals — GitHub-First Affiliate Reel Pipeline

Everything lives in Git + GitHub Actions, with **no always-on backend servers** (no FastAPI, PostgreSQL, Redis, or MinIO required). Heavy GPU inference (FASHN VTON 1.5, saree editing, Wan2.2 image-to-video) is optionally called via **pay-per-second serverless GPU endpoints**, and final MP4s are hosted on public object storage (Cloudflare R2 / S3) so Meta's Graph API can fetch and publish Reels on schedule.

## Architecture

1. **Ingest & Generate ([`ingest-and-generate.yml`](.github/workflows/ingest-and-generate.yml))**
   - Triggered by opening/labeling a **GitHub Issue** with the [`Add Product to Reel Queue`](.github/ISSUE_TEMPLATE/add-product.yml) form, or manually via `workflow_dispatch`.
   - [`src/ingest_product.py`](src/ingest_product.py) fetches OpenGraph metadata (gracefully falling back to supplied direct image URLs if a marketplace blocks scraping), downloads up to 4 images into `products/<slug>/`, classifies garment type (`saree` vs `kurti`/`dress`/`top`), adds affiliate disclosure, and enrolls the product in [`queue.json`](queue.json).
   - Generates the vertical `1080×1920` Reel:
     - **`free-reel` mode (default):** uses [`src/make_reel.py`](src/make_reel.py) (Pillow + `rembg` + FFmpeg, anime model via `anime.png`, Cloudflare Workers AI, or Pollinations).
     - **`serverless-gpu` mode:** uses [`src/gpu_vton.py`](src/gpu_vton.py) to route `saree` → `SAREE_API_URL` and other garments → `VTON_API_URL` (e.g., FASHN VTON 1.5), runs basic automated quality checks with retries, optionally calls `VIDEO_API_URL` (e.g., Wan2.2 I2V), and normalizes to `1080×1920` H.264/AAC via FFmpeg.
   - Uploads `reel.mp4` and `cover.jpg` to public R2/S3 via [`src/upload_storage.py`](src/upload_storage.py) (when storage secrets are configured).
   - Updates `queue.json` (`needs_review` by default so broken AI outputs are never auto-posted; `ready` if `auto_approve=true` and upload succeeded) and refreshes [`docs/catalog.json`](docs/catalog.json).

2. **Scheduled Publisher ([`publish-scheduled.yml`](.github/workflows/publish-scheduled.yml))**
   - Picks the next `ready` item from `queue.json` (exits cleanly if empty).
   - [`src/publish_social.py`](src/publish_social.py) verifies the public HTTPS MP4 URL and executes the 3-step Meta Graph API Reels publish flow (`media` → poll status → `media_publish`).
   - Marks the item `posted` (storing `ig_media_id`, `ig_permalink`, `posted_at`) or `failed` with `last_error`, and refreshes `docs/catalog.json`.
   - `schedule:` is commented out on purpose until you configure secrets and verify a manual run.

3. **Optional Bio-Link Showroom ([`docs/index.html`](docs/index.html))**
   - Enable **GitHub Pages → Deploy from branch `main`, folder `/docs`** for a zero-backend affiliate link catalog driven by `docs/catalog.json`.

The original manual workflow ([`product-reel.yml`](.github/workflows/product-reel.yml)) is kept intact for quick single-product renders.

## Repository Secrets

Add secrets under **Settings → Secrets and variables → Actions** as you enable each layer:

| Layer | Secrets | Notes |
|---|---|---|
| Free reel generation | `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` | Optional — free daily allowance for FLUX.2 klein 4B |
| Public video storage (required for IG posting) | `S3_ENDPOINT_URL`, `S3_BUCKET`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `S3_PUBLIC_BASE_URL`, `S3_REGION` (optional, default `auto`) | Cloudflare R2 recommended (public HTTPS URL for Meta Graph API) |
| Instagram auto-posting | `IG_USER_ID`, `IG_ACCESS_TOKEN`, `IG_GRAPH_VERSION` (optional, default `v21.0`) | Business/Creator account + `instagram_content_publish` permission |
| Serverless GPU (optional) | `VTON_API_URL`, `SAREE_API_URL`, `VIDEO_API_URL`, `GPU_API_TOKEN` | HTTP wrappers around FASHN VTON 1.5 / saree workflow / Wan2.2 I2V |

### Serverless GPU endpoint contract (`src/gpu_vton.py`)

- `VTON_API_URL` / `SAREE_API_URL`: `POST` JSON `{ "garment_image_b64", "garment_type", "prompt", "seed" }` → return raw `image/*` bytes **or** JSON `{ "image_b64": "..." }` / `{ "image_url": "https://..." }`.
- `VIDEO_API_URL` (optional): `POST` JSON `{ "image_b64", "prompt", "seed" }` → return raw `video/mp4` bytes **or** JSON `{ "video_b64": "..." }` / `{ "video_url": "https://..." }`.

## Queue Lifecycle (`queue.json`)

`pending` → `needs_review` (inspect artifact / URL) → change to `ready` → `posted` (or `failed`).

```sh
python src/queue_manager.py validate
python src/queue_manager.py next --status ready
python src/queue_manager.py update --slug black-bodycon-dress --status ready
python src/queue_manager.py export-catalog --out docs/catalog.json
```

## Run Locally

```sh
pip install -r requirements.txt   # plus ffmpeg on PATH

# 1. Ingest a product link / direct image URLs
python src/ingest_product.py \
  --product-name "Maroon Banarasi Silk Saree" \
  --image-urls "https://example.com/saree.jpg" \
  --affiliate-url "https://example.com/aff" \
  --price "Rs 799" \
  --enqueue

# 2. Generate a free reel (existing pipeline)
python src/make_reel.py --product-dir products/maroon-banarasi-silk-saree --provider auto

# 3. Dry-run storage upload and Instagram publish
python src/upload_storage.py --slug maroon-banarasi-silk-saree --dry-run
python src/publish_social.py --video-url https://example-bucket.r2.dev/reels/maroon-banarasi-silk-saree/reel.mp4 --caption "Test" --dry-run
```

## Licensing & Compliance Notes

- **FASHN VTON 1.5 & Wan2.2** weights are Apache-2.0 (commercial OK), **but** `fashn-human-parser` inherits the NVIDIA Source Code License (research/non-commercial leaning). For commercial affiliate marketing, keep FASHN in maskless mode without `fashn-human-parser` or use an MIT-licensed parser (e.g., `segformer_b2_clothes`).
- `ingest_product.py` automatically adds an affiliate disclosure when `affiliate_url` is set and defaults CTAs to `LINK IN BIO` (only switch to `COMMENT LINK` once DM automation is live).
- Only use product images you have the right to post.
- Do not commit licensed/trending music; add trending audio in the Instagram app or commit a royalty-free `assets/music.mp3`.
