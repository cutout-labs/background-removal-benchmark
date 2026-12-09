"""Analyse the Nano Banana 3 outputs from run_nano_banana_3.py. Local only, no API calls.

Per photo: transparency, size and aspect ratio, how close the subject is to the original
(both the in-place method of fidelity.py and the aligned method of fidelity_aligned.py),
the share of subject pixels that are byte-identical to the input (for Nano Banana 3 only when
its output is the input's size, and for Cutout Labs on the same photos),
what is hidden under fully transparent pixels and how much it costs in file size, and the
colour of the semi-transparent edge. Also writes side-by-side previews for a visual check.
"""

import csv
import io
import json
import statistics
from pathlib import Path

import numpy as np
from PIL import Image

STUDY = Path(__file__).resolve().parent
RESULTS = STUDY / "results"
PREVIEWS = RESULTS / "nano_banana_3_preview"
PREVIEWS.mkdir(parents=True, exist_ok=True)
IDS = ["A09", "B03", "C01", "D01", "E03"]
SIZE = 512
# Gemini API Standard rates for gemini-nano-banana-3, per token (checked 9 Dec 2026)
PRICE = {"input": 1.50e-6, "text_and_thinking": 7.50e-6, "image_out": 30.00e-6}
run_logs = {v: json.loads((RESULTS / f"{v}_run.json").read_text(encoding="utf-8"))
            for v in ("nano_banana_3", "nano_banana_3_framing") if (RESULTS / f"{v}_run.json").exists()}
# Main run: all 5 photos, November prompt. Framing follow-up: spray bottle only, prompt also asks to keep framing.
JOBS = [("nano_banana_3", i) for i in IDS] + [("nano_banana_3_framing", i) for i in run_logs.get("nano_banana_3_framing", {})]


def cost(usage):
    image_out = sum(m["tokens"] for m in usage["output_tokens_by_modality"] if m["modality"] == "image")
    text_out = usage["total_output_tokens"] - image_out + usage["total_thought_tokens"]
    return usage["total_input_tokens"] * PRICE["input"] + image_out * PRICE["image_out"] + text_out * PRICE["text_and_thinking"]


def png_bytes(im: Image.Image) -> int:
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    return buf.tell()


def in_place(src, subject, out_rgba):
    h, w = src.shape[:2]
    if abs(out_rgba.width / out_rgba.height - w / h) > 0.03:
        return None
    o = np.asarray(out_rgba.resize((w, h), Image.Resampling.LANCZOS), dtype=np.int16)
    m = subject & (o[:, :, 3] > 250)
    if m.mean() < 0.005:
        return None
    d = np.abs(o[:, :, :3] - src)[m].mean(1)
    return float(d.mean()), float((d <= 20).mean())


def exact_match(src, subject, out_rgba):
    """Share of subject pixels identical to the input. Only meaningful when sizes match (no resampling)."""
    if out_rgba.size != (src.shape[1], src.shape[0]):
        return None
    o = np.asarray(out_rgba, dtype=np.int16)
    m = subject & (o[:, :, 3] > 250)
    d = np.abs(o[:, :, :3] - src)[m].max(1)
    return round(float((d == 0).mean()) * 100, 1), round(float((d <= 2).mean()) * 100, 1)


def aligned(i, out_rgba):
    cf = Image.open(RESULTS / "cutout_labs" / f"{i}.png").convert("RGBA")
    box_in = Image.fromarray((np.asarray(cf)[:, :, 3] > 128).astype(np.uint8) * 255).getbbox()
    src = Image.open(STUDY / "images" / "inputs" / f"{i}.jpg").convert("RGB").crop(box_in).resize((SIZE, SIZE))
    mask = np.asarray(cf.crop(box_in).resize((SIZE, SIZE)))[:, :, 3] > 250
    box_out = Image.fromarray((np.asarray(out_rgba)[:, :, 3] > 128).astype(np.uint8) * 255).getbbox()
    if not box_out:
        return None
    o = np.asarray(out_rgba.crop(box_out).resize((SIZE, SIZE)), dtype=np.int16)
    m = mask & (o[:, :, 3] > 250)
    if m.mean() < 0.02:
        return None
    d = np.abs(o[:, :, :3] - np.asarray(src, dtype=np.int16))[m].mean(1)
    return float(d.mean()), float((d <= 20).mean())


def on_background(rgba: Image.Image, colour, height=600):
    rgba = rgba.copy()
    rgba.thumbnail((10_000, height))
    bg = Image.new("RGBA", rgba.size, colour)
    return Image.alpha_composite(bg, rgba).convert("RGB")


rows = []
for variant, i in JOBS:
    run_log = run_logs[variant]
    path = RESULTS / variant / f"{i}.png"
    im = Image.open(path)
    rgba = im.convert("RGBA")
    a = np.asarray(rgba)
    alpha, rgb = a[:, :, 3], a[:, :, :3].astype(np.int32)
    src_img = Image.open(STUDY / "images" / "inputs" / f"{i}.jpg").convert("RGB")
    src = np.asarray(src_img, dtype=np.int16)
    subject = np.asarray(Image.open(RESULTS / "cutout_labs" / f"{i}.png").convert("RGBA"))[:, :, 3] > 250

    clear = alpha == 0
    opaque = alpha >= 240
    edge = (alpha >= 16) & (alpha <= 239)
    hidden = rgb[clear]
    zeroed = a.copy()
    zeroed[clear] = 0

    as_is_bytes = png_bytes(rgba)
    zeroed_bytes = png_bytes(Image.fromarray(zeroed, "RGBA"))
    ip = in_place(src, subject, rgba)
    al = aligned(i, rgba)
    ex = exact_match(src, subject, rgba)
    ex_cf = exact_match(src, subject, Image.open(RESULTS / "cutout_labs" / f"{i}.png").convert("RGBA"))

    rows.append({
        "variant": variant,
        "id": i,
        "mode": im.mode,
        "width": im.width,
        "height": im.height,
        "input_w": src_img.width,
        "input_h": src_img.height,
        "aspect_kept": abs(im.width / im.height - src_img.width / src_img.height) <= 0.03,
        "latency_s": round(run_log[i]["latency_ms"] / 1000, 1),
        "thought_tokens": run_log[i]["response"]["usage"]["total_thought_tokens"],
        "output_tokens": run_log[i]["response"]["usage"]["total_output_tokens"],
        "input_tokens": run_log[i]["response"]["usage"]["total_input_tokens"],
        "cost_usd": round(cost(run_log[i]["response"]["usage"]), 4),
        "pct_alpha_0": round(clear.mean() * 100, 2),
        "pct_opaque": round(opaque.mean() * 100, 2),
        "pct_edge": round(edge.mean() * 100, 2),
        "pct_hidden_rgb_nonzero": round(((hidden != 0).any(1)).mean() * 100, 2) if hidden.size else 0.0,
        "hidden_mean_rgb": [round(float(x), 1) for x in hidden.mean(0)] if hidden.size else None,
        "bytes_as_exported": path.stat().st_size,
        "bytes_reencoded_as_is": as_is_bytes,
        "bytes_reencoded_zeroed": zeroed_bytes,
        "bloat_vs_zeroed": round(path.stat().st_size / zeroed_bytes, 2),
        "opaque_mean_rgb": [round(float(x), 1) for x in rgb[opaque].mean(0)],
        "edge_mean_rgb": [round(float(x), 1) for x in rgb[edge].mean(0)] if edge.any() else None,
        "inplace_mean_abs_diff": round(ip[0], 1) if ip else None,
        "inplace_pct_within_20": round(ip[1] * 100, 1) if ip else None,
        "aligned_mean_abs_diff": round(al[0], 1) if al else None,
        "aligned_pct_within_20": round(al[1] * 100, 1) if al else None,
        "pct_exact": ex[0] if ex else None,
        "pct_within_2": ex[1] if ex else None,
        "cutout_labs_pct_exact": ex_cf[0],
        "cutout_labs_pct_within_2": ex_cf[1],
    })

    cf = Image.open(RESULTS / "cutout_labs" / f"{i}.png").convert("RGBA")
    panels = [src_img.copy(), on_background(cf, (17, 17, 17, 255)),
              on_background(rgba, (17, 17, 17, 255)), on_background(rgba, (255, 255, 255, 255))]
    panels[0].thumbnail((10_000, 600))
    sheet = Image.new("RGB", (sum(p.width for p in panels) + 10 * (len(panels) - 1), 600), (128, 128, 128))
    x = 0
    for p in panels:
        sheet.paste(p, (x, 0))
        x += p.width + 10
    sheet.save(PREVIEWS / (f"{i}.jpg" if variant == "nano_banana_3" else f"{i}_{variant}.jpg"), quality=90)


main_rows = [r for r in rows if r["variant"] == "nano_banana_3"]


def med(key):
    vals = [r[key] for r in main_rows if r[key] is not None]
    return round(statistics.median(vals), 1) if vals else None


summary = {
    "photos": len(main_rows),
    "real_alpha": int(sum(bool(r["mode"] in ("RGBA", "LA") and r["pct_alpha_0"] > 0) for r in main_rows)),
    "aspect_kept": int(sum(bool(r["aspect_kept"]) for r in main_rows)),
    "median_latency_s": med("latency_s"),
    "median_inplace_pct_within_20": med("inplace_pct_within_20"),
    "median_aligned_pct_within_20": med("aligned_pct_within_20"),
    "median_bloat_vs_zeroed": med("bloat_vs_zeroed"),
    "total_cost_usd": round(sum(r["cost_usd"] for r in main_rows), 4),
    "cost_per_1000_usd": round(sum(r["cost_usd"] for r in main_rows) / len(main_rows) * 1000, 1),
    "framing_follow_up_cost_usd": round(sum(r["cost_usd"] for r in rows if r["variant"] != "nano_banana_3"), 4),
}

with open(RESULTS / "nano_banana_3_per_image.csv", "w", newline="", encoding="utf-8") as fh:
    wr = csv.DictWriter(fh, fieldnames=list(rows[0]))
    wr.writeheader()
    wr.writerows(rows)
(RESULTS / "nano_banana_3_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
for r in rows:
    print(json.dumps(r))
print(json.dumps(summary, indent=1))
