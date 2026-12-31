# Product Reel — free, in GitHub Actions

Makes a 12-second vertical product reel in the reference format:

1. **Hook** — product package photo, anime model wearing the outfit slides in, big two-line title
2. **Detail** — close-up photo with a slow zoom and detail bullets
3. **Full look** — flat-lay photo, slow zoom
4. **CTA** — try-on/package photo, anime model, `COMMENT LINK` pill

Output: `output/reel.mp4` (1080×1920), `output/cover.jpg`, `output/caption.txt`.
In Actions these are uploaded as a workflow artifact you can download.

## The honest part: the anime model

The reference reel's anime girl wears the *exact* kurti — same embroidery,
same skirt. That needs an **image-editing** model that can see your product
photo. Your free options, best first:

| Route | Cost | Exact design? | How |
|---|---|---|---|
| **Cloudflare Workers AI** (FLUX.2 klein 4B) | Free daily allowance (10,000 neurons/day; roughly 90 edits/day at 1024px by published rates) | Close — it uses your product photo as a reference | Fully automatic in Actions. Needs a free Cloudflare account + API token in GitHub Secrets |
| **Manual anime.png** | Free | Best | Generate the anime girl yourself in the Gemini app (free with limits) from the product photo, save as `anime.png` in the product folder. Actions does everything else |
| **Pollinations** | Free, no key | No — text-to-image only, design is invented, small logo baked in, ~45s between images | Fully automatic fallback, no secrets |
| Gemini image API | ~$0.034/image, **no free API tier** | Best | Only if you later want full automation at top quality |

Default (`--provider auto`): `anime.png` if present → Cloudflare if its
secrets exist → Pollinations.

### Prompt for the manual / Gemini route

Upload the product photo and use:

> Create a full-body anime illustration of a young woman with long wavy black
> hair wearing EXACTLY the outfit in this photo. Keep the same colours,
> neckline, sleeve length, embroidery pattern and placement, and the same
> bottom garment. Standing pose, head to shoes fully visible, plain pure
> white background, clean anime style, no text, no logo, no package.

Save the result as `products/<name>/anime.png`. The pipeline removes the
white background itself (rembg), so you do not need a transparent PNG.

## Setup

1. Create a GitHub repo and push this folder's contents to it.
2. For the Cloudflare route: create a free Cloudflare account →
   Workers AI → create an API token with Workers AI permissions →
   add repo secrets (Settings → Secrets and variables → Actions):
   - `CLOUDFLARE_ACCOUNT_ID`
   - `CLOUDFLARE_API_TOKEN`
   Never put tokens in code or chat.
3. Add a product: copy `products/example/` to `products/<your-product>/`,
   replace the photos and edit `product.json`:
   - `package.jpg` — outfit in packet / main product shot (required)
   - `detail.jpg` — embroidery/fabric close-up (optional)
   - `flatlay.jpg` — full outfit laid out (optional, also used as the
     Cloudflare reference image, so make this the clearest full-outfit shot)
   - `tryon.jpg` — worn/mirror shot (optional)
   - `anime.png` — only for the manual route (optional)
   - `music.mp3` — optional royalty-free track. Licensed/trending audio
     cannot be baked in by Actions; either commit a royalty-free track or
     add the trending sound in the Instagram app before posting.
4. Actions tab → **Product Reel** → Run workflow → product folder name →
   download the artifact when it finishes.

Test without real photos first: `python src/make_placeholders.py` draws
placeholder product images into `products/example/`.

## Run locally

```sh
pip install -r requirements.txt   # plus ffmpeg on your PATH
python src/make_reel.py --product-dir products/example --provider auto
```

## Going daily + auto-posting (next step, not included)

- Add a queue file listing product folders, pick the next unposted one per
  run, and only then uncomment the `schedule:` in the workflow. Do not arm
  a schedule before the queue and secrets exist.
- Auto-posting needs your Meta app token (`IG_USER_ID` / `IG_ACCESS_TOKEN`
  secrets), a public URL for the MP4 (Meta fetches it), and the Graph API
  publish sequence. That is the same pattern as an existing Instagram
  pipeline — reuse it rather than adding a second posting path.
- `COMMENT LINK` only works if a comment-to-DM automation is actually live
  for that post. Until it is, use a bio-link CTA instead of promising a DM.

## Notes

- Reference images sent to Cloudflare are resized below 512×512, as that
  model requires; fine embroidery detail can soften. The manual route keeps
  full detail.
- Check the first render frame by frame before trusting the format: title
  clear of Instagram's top/bottom UI, model not covering the product,
  CTA pill above the caption area.
- Only use product photos you have the right to post, and do not copy
  another creator's reel, caption or model image.
