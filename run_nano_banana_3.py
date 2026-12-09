"""Run Gemini Nano Banana 3 on a 5-photo subset of the original 50, with native transparency.

Same prompt as the November run, sent through the Gemini API Interactions endpoint with
response_format.background = "transparent". One call per photo, no automatic retries.

Dry run by default: prints the request body (image data elided) and sends nothing.
Pass --run to make the paid calls. Needs GEMINI_API_KEY in .env. With --keep-framing, re-runs
only the spray bottle with a prompt that also asks to keep the original framing.
"""

import argparse
import base64
import csv
import json
import time
from pathlib import Path

import requests

STUDY_DIR = Path(__file__).resolve().parent
INPUTS_DIR = STUDY_DIR / "images" / "inputs"
MODEL = "gemini-nano-banana-3"
URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
IDS = ["A09", "B03", "C01", "D01", "E03"]
# Follow-up: the spray bottle was reframed, and the November prompt doesn't say whether to keep the framing.
FRAMING_IDS = ["A09"]
FRAMING_SUFFIX = " Keep it in its original position, size, and framing."


def load_env():
    env = {}
    for line in (STUDY_DIR / ".env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def build_body(subject: str, img_b64: str, suffix: str = ""):
    return {
        "model": MODEL,
        "input": [
            {"type": "image", "mime_type": "image/jpeg", "data": img_b64},
            {"type": "text", "text": f"Isolate {subject} on a clean transparent background.{suffix}"},
        ],
        "response_format": {
            "type": "image",
            "background": "transparent",
            "mime_type": "image/png",
            "image_size": "2K",
        },
    }


def without_image_data(obj):
    if isinstance(obj, dict):
        return {k: (f"<{len(v)} base64 chars>" if k == "data" and isinstance(v, str) else without_image_data(v))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [without_image_data(v) for v in obj]
    return obj


def output_images(resp: dict):
    return [c for s in resp.get("steps", []) if s.get("type") == "model_output"
            for c in s.get("content", []) if c.get("type") == "image" and c.get("data")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true", help="send the paid requests (default: dry run)")
    ap.add_argument("--keep-framing", action="store_true",
                    help="re-run the spray bottle with a prompt that asks to keep the original framing")
    args = ap.parse_args()

    name = "nano_banana_3_framing" if args.keep_framing else "nano_banana_3"
    out_dir = STUDY_DIR / "results" / name
    run_log = STUDY_DIR / "results" / f"{name}_run.json"
    ids = FRAMING_IDS if args.keep_framing else IDS
    suffix = FRAMING_SUFFIX if args.keep_framing else ""

    manifest = {r["id"]: r for r in csv.DictReader(open(STUDY_DIR / "manifest.csv", encoding="utf-8"))}

    if not args.run:
        for i in ids:
            img_b64 = base64.b64encode((INPUTS_DIR / f"{i}.jpg").read_bytes()).decode()
            print(f"--- {i} ({manifest[i]['input_w']}x{manifest[i]['input_h']}) POST {URL}")
            print(json.dumps(without_image_data(build_body(manifest[i]["intended_subject"], img_b64, suffix)), indent=1))
        print(f"\nDry run only: {len(ids)} requests, nothing sent. Re-run with --run to send them.")
        return

    key = load_env()["GEMINI_API_KEY"]
    out_dir.mkdir(parents=True, exist_ok=True)
    log = json.loads(run_log.read_text(encoding="utf-8")) if run_log.exists() else {}

    for i in ids:
        if (out_dir / f"{i}.png").exists():
            print(f"{i}: already done, skipping")
            continue
        img_b64 = base64.b64encode((INPUTS_DIR / f"{i}.jpg").read_bytes()).decode()
        body = build_body(manifest[i]["intended_subject"], img_b64, suffix)
        t0 = time.perf_counter()
        try:
            resp = requests.post(URL, json=body, timeout=600,
                                 headers={"x-goog-api-key": key, "Content-Type": "application/json"})
        except Exception as e:
            log[i] = {"status": "exception", "error": str(e), "latency_ms": round((time.perf_counter() - t0) * 1000, 1)}
            print(f"{i}: exception {e}")
            continue
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        record = {"status_code": resp.status_code, "latency_ms": latency_ms}
        if resp.ok:
            data = resp.json()
            images = output_images(data)
            for n, img in enumerate(images):
                filename = f"{i}.png" if n == 0 else f"{i}_{n}.png"
                (out_dir / filename).write_bytes(base64.b64decode(img["data"]))
            record.update({"status": "success" if images else "no_image", "images_returned": len(images),
                           "response": without_image_data(data)})
        else:
            record.update({"status": "error", "error": resp.text[:2000]})
        log[i] = record
        run_log.write_text(json.dumps(log, indent=1), encoding="utf-8")
        print(f"{i}: {record['status']} ({resp.status_code}) in {latency_ms / 1000:.1f} s")


if __name__ == "__main__":
    main()
