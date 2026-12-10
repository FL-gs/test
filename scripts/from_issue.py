"""
Turns a "New visual" form into a picture and a catalogue entry.

    python scripts/from_issue.py --out OUT                      reads ISSUE_BODY and ISSUE_AUTHOR
    python scripts/from_issue.py --out OUT --body-file body.md --image picture.png --author name

Writes OUT/result.json, OUT/title.txt, OUT/pr.md and OUT/preview.png when it works,
OUT/comment.md with what to fix when it does not (exit code 1).
"""

import argparse
import io
import json
import os
import re
import sys
import unicodedata
import urllib.request

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CATALOGUE = os.path.join(ROOT, "catalog.json")

TARGET_WIDTH = 800
MIN_WIDTH = 400
MAX_KB = 400
MAX_DOWNLOAD = 15 * 1024 * 1024
IMAGE_HOSTS = ("https://github.com/user-attachments/", "https://user-images.githubusercontent.com/",
               "https://private-user-images.githubusercontent.com/")

LIGHT = (240, 239, 234)
DARK = (28, 28, 30)


class Problem(Exception):
    pass


# ---------- form ----------

def read_form(body):
    sections = {}
    for match in re.finditer(r"^###\s+(.+?)\s*$\n(.*?)(?=^###\s|\Z)", body, re.S | re.M):
        value = match.group(2).strip()
        sections[match.group(1).strip().lower()] = "" if value == "_No response_" else value
    return sections


def field(form, name, required=True):
    value = form.get(name.lower(), "").strip()
    if required and not value:
        raise Problem(f"**{name}** is empty.")
    return value


def image_url(text):
    for url in re.findall(r"https://[^\s)\"'>]+", text):
        if url.startswith(IMAGE_HOSTS):
            return url
    raise Problem("No picture found in **Picture**. Drag the image file into that box.")


def download(url):
    request = urllib.request.Request(url, headers={"User-Agent": "emumapper-visuals"})
    with urllib.request.urlopen(request, timeout=30) as response:
        data = response.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise Problem("The picture is larger than 15 MB.")
    return data


# ---------- names ----------

def slug(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def tidy(text):
    return re.sub(r"\s+", " ", text).strip()


def colour_names(colour):
    with open(os.path.join(ROOT, "scripts", "colours.json"), encoding="utf-8") as f:
        english_to_french = json.load(f)
    french_to_english = {}
    for english, french in english_to_french.items():
        french_to_english.setdefault(french.lower(), english)

    key = colour.lower()
    if key in english_to_french:
        return {"en": colour[:1].upper() + colour[1:], "fr": english_to_french[key]}
    if key in french_to_english:
        english = french_to_english[key]
        return {"en": english[:1].upper() + english[1:], "fr": colour[:1].upper() + colour[1:]}
    return {"en": colour}


def device_ids(text):
    ids = []
    for vendor, product in re.findall(r"(?i)(?:vid_)?([0-9a-f]{4})\s*[:&/ ]\s*(?:pid_)?([0-9a-f]{4})", text):
        value = f"{vendor.lower()}:{product.lower()}"
        if value not in ids:
            ids.append(value)
    return ids


# ---------- picture ----------

def prepare(data):
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception:
        raise Problem("The picture cannot be opened. Send a PNG or WebP file.")

    image = image.convert("RGBA")
    alpha = image.getchannel("A")
    width, height = image.size

    border = [alpha.getpixel((x, y)) for x in range(0, width, 4) for y in (0, height - 1)] + \
             [alpha.getpixel((x, y)) for y in range(0, height, 4) for x in (0, width - 1)]
    clear = sum(1 for a in border if a < 16) / len(border)
    if clear < 0.6:
        raise Problem("The background is not removed: the edges of the picture must be transparent. "
                      "Cut the controller out and save it as PNG or WebP.")

    box = alpha.point(lambda a: 255 if a > 8 else 0).getbbox()
    if box is None:
        raise Problem("The picture is fully transparent.")
    image = image.crop(box)

    if image.width < MIN_WIDTH:
        raise Problem(f"The controller is only {image.width} px wide once cut out, at least {MIN_WIDTH} px is needed.")
    if image.width > TARGET_WIDTH:
        height = round(image.height * TARGET_WIDTH / image.width)
        image = image.resize((TARGET_WIDTH, height), Image.LANCZOS)

    for quality in (90, 82, 74, 66):
        out = io.BytesIO()
        image.save(out, "WEBP", quality=quality, method=6)
        if out.tell() <= MAX_KB * 1024:
            return image, out.getvalue()
    raise Problem("The picture stays too heavy once converted, try a simpler one.")


def pixels_of(image):
    flattened = getattr(image, "get_flattened_data", None)
    return list(flattened() if flattened else image.getdata())


def swatches(image):
    small = image.copy()
    small.thumbnail((240, 240))
    pixels = [p[:3] for p in pixels_of(small) if p[3] > 200]
    if not pixels:
        raise Problem("The controller has no solid pixels.")

    flat = Image.new("RGB", (len(pixels), 1))
    flat.putdata(pixels)
    palette = flat.quantize(colors=8, method=Image.Quantize.MEDIANCUT)
    values = palette.getpalette()
    count, index = max(palette.getcolors())
    main = tuple(values[index * 3:index * 3 + 3])

    def distance(a, b):
        return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5

    hues = {}
    for rgb, pixel in zip(pixels, pixels_of(flat.convert("HSV"))):
        hue, sat, val = pixel
        if sat > 110 and val > 70 and distance(rgb, main) > 90:
            hues.setdefault(hue * 12 // 256, []).append(pixel)
    accent = None
    if hues:
        bucket = max(hues.values(), key=len)
        if len(bucket) >= len(pixels) * 0.002:
            middle = sorted(bucket, key=lambda p: p[1] + p[2])[len(bucket) // 2]
            candidate = Image.new("HSV", (1, 1), middle).convert("RGB").getpixel((0, 0))
            if distance(candidate, main) > 80:
                accent = candidate
    if accent is None:
        others = [(n / len(pixels), tuple(values[i * 3:i * 3 + 3])) for n, i in palette.getcolors()]
        others = [(share, c) for share, c in others if share >= 0.03 and distance(c, main) > 60]
        if others:
            accent = max(others, key=lambda item: distance(item[1], main) * item[0] ** 0.5)[1]
        elif sum(main) < 240:
            accent = tuple(int(v + (255 - v) * 0.4) for v in main)
        else:
            accent = tuple(int(v * 0.6) for v in main)

    return ["#%02X%02X%02X" % main, "#%02X%02X%02X" % tuple(accent)]


def swatch_cell(swatches):
    return " ".join(
        f"![{s}](https://placehold.co/56x28/{s[1:]}/{s[1:]}.png) `{s}`" for s in swatches
    )


def swatch_strip(swatch, width, background):
    size = 120
    scale = 4
    gap = 40
    strip = Image.new("RGB", (width, size + gap * 2), background)
    main, accent = (tuple(int(c[i:i + 2], 16) for i in (1, 3, 5)) for c in swatch)

    circle = Image.new("RGBA", (size * scale, size * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(circle)
    box = (0, 0, size * scale - 1, size * scale - 1)
    draw.pieslice(box, 135, 315, fill=main)
    draw.pieslice(box, 315, 135, fill=accent)
    circle = circle.resize((size, size), Image.LANCZOS)

    blocks = Image.new("RGBA", (size * 3, size), (0, 0, 0, 0))
    blocks.paste(Image.new("RGB", (size * 2, size), main), (0, 0))
    blocks.paste(Image.new("RGB", (size, size), accent), (size * 2, 0))

    left = (width - (size + gap + size * 3)) // 2
    strip.paste(circle, (left, gap), circle)
    strip.paste(blocks, (left + size + gap, gap), blocks)
    return strip


def preview(image, path, swatch):
    pad = 40
    width = image.width + pad * 2
    height = image.height + pad * 2
    sheet = Image.new("RGB", (width * 2, height), LIGHT)
    sheet.paste(Image.new("RGB", (width, height), DARK), (width, 0))
    sheet.paste(image, (pad, pad), image)
    sheet.paste(image, (width + pad, pad), image)
    sheet.thumbnail((1200, 600))
    strip = swatch_strip(swatch, sheet.width, LIGHT)
    full = Image.new("RGB", (sheet.width, sheet.height + strip.height), LIGHT)
    full.paste(sheet, (0, 0))
    full.paste(strip, (0, sheet.height))
    full.save(path, "PNG", optimize=True)


# ---------- catalogue ----------

def inline(value):
    if isinstance(value, dict):
        if not value:
            return "{}"
        return "{ " + ", ".join(f"{json.dumps(k)}: {inline(v)}" for k, v in value.items()) + " }"
    if isinstance(value, list):
        return "[" + ", ".join(inline(v) for v in value) + "]"
    return json.dumps(value, ensure_ascii=False)


def dump(catalogue):
    lines = ["{", f'  "schema": {catalogue["schema"]},', '  "models": [']
    models = catalogue["models"]
    for index, model in enumerate(models):
        lines.append("    {")
        keys = [k for k in model if k != "colours"]
        for key in keys:
            lines.append(f"      {json.dumps(key)}: {inline(model[key])},")
        lines.append('      "colours": [')
        colours = model["colours"]
        for c_index, colour in enumerate(colours):
            lines.append("        " + inline(colour) + ("," if c_index < len(colours) - 1 else ""))
        lines.append("      ]")
        lines.append("    }" + ("," if index < len(models) - 1 else ""))
    lines += ["  ]", "}", ""]
    return "\n".join(lines)


def add_to_catalogue(catalogue, brand, model_name, colour, android_name, ids, author, source, swatch):
    models = catalogue["models"]
    known_brand = next((m["brand"] for m in models if tidy(m["brand"]).lower() == brand.lower()), None)
    if known_brand:
        brand = known_brand
    existing = next((m for m in models
                     if m.get("type") == "controller"
                     and tidy(m["brand"]).lower() == brand.lower()
                     and tidy(m["model"]).lower() == model_name.lower()), None)

    brand_slug = slug(existing["brand"] if existing else brand)
    model_slug = slug(existing["model"] if existing else model_name)
    names = colour_names(colour)
    colour_slug = slug(names["en"])
    if not brand_slug or not model_slug or not colour_slug:
        raise Problem("Brand, model and colour need at least one letter or digit.")

    all_colour_ids = {c["id"] for m in models for c in m["colours"]}
    colour_id = f"{model_slug}_{colour_slug}"
    if existing and any(c["id"] == colour_id for c in existing["colours"]):
        raise Problem(f"{existing['brand']} {existing['model']} already has a **{colour}** colour. "
                      "To replace its picture, open a pull request instead.")
    if colour_id in all_colour_ids:
        colour_id = f"{brand_slug}_{colour_id}"
    if colour_id in all_colour_ids:
        raise Problem(f"The id {colour_id} is already used.")

    image_path = f"images/{brand_slug}/{colour_id}.webp"
    entry = {
        "id": colour_id,
        "revision": 1,
        "name": names,
        "swatches": swatch,
        "image": image_path,
        "author": author,
    }
    if source:
        entry["source"] = source

    used_names = {n for m in models for n in m.get("match", {}).get("names", [])}
    used_ids = {i for m in models for i in m.get("match", {}).get("ids", [])}
    name_key = android_name.lower()

    if existing:
        match = existing.setdefault("match", {"names": [], "ids": []})
        if name_key and name_key not in used_names:
            match.setdefault("names", []).append(name_key)
        for device_id in ids:
            if device_id not in used_ids:
                match.setdefault("ids", []).append(device_id)
        existing["colours"].append(entry)
        model_id = existing["id"]
        new_model = False
        brand, model_name = existing["brand"], existing["model"]
    else:
        model_id = f"{brand_slug}_{model_slug}"
        if any(m["id"] == model_id for m in models):
            model_id = f"{model_id}_controller"
        if name_key in used_names:
            raise Problem(f'The controller name "{android_name}" is already used by another model.')
        taken = [i for i in ids if i in used_ids]
        if taken:
            raise Problem(f"The id {taken[0]} is already used by another model.")
        models.append({
            "id": model_id,
            "type": "controller",
            "brand": brand,
            "model": model_name,
            "match": {"names": [name_key] if name_key else [], "ids": ids},
            "colours": [entry],
        })
        new_model = True

    return entry, model_id, new_model, brand, model_name


# ---------- main ----------

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--body-file")
    parser.add_argument("--image")
    parser.add_argument("--author")
    args = parser.parse_args()
    os.makedirs(args.out, exist_ok=True)

    body = open(args.body_file, encoding="utf-8").read() if args.body_file else os.environ.get("ISSUE_BODY", "")
    author = args.author or os.environ.get("ISSUE_AUTHOR", "unknown")

    try:
        form = read_form(body)
        brand = tidy(field(form, "Brand"))
        model_name = tidy(field(form, "Model"))
        colour = tidy(field(form, "Colour"))
        android_name = tidy(field(form, "Name shown in EmuMapper", required=False))
        ids = device_ids(field(form, "Controller id", required=False))
        source = tidy(field(form, "Where the picture comes from", required=False))
        chosen = re.findall(r"#[0-9a-fA-F]{6}", field(form, "Swatches", required=False))

        if args.image:
            data = open(args.image, "rb").read()
        else:
            data = download(image_url(field(form, "Picture")))
        image, webp = prepare(data)
        swatch = [c.upper() for c in chosen[:2]] if len(chosen) >= 2 else swatches(image)

        with open(CATALOGUE, encoding="utf-8") as f:
            catalogue = json.load(f)
        entry, model_id, new_model, brand, model_name = add_to_catalogue(
            catalogue, brand, model_name, colour, android_name, ids, author, source, swatch)
    except Problem as problem:
        with open(os.path.join(args.out, "comment.md"), "w", encoding="utf-8") as f:
            f.write(f"Something needs fixing before this visual can be added:\n\n{problem}\n\n"
                    "Edit this issue and it will be checked again.\n")
        print(problem)
        return 1

    target = os.path.join(ROOT, entry["image"])
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "wb") as f:
        f.write(webp)
    with open(CATALOGUE, "w", encoding="utf-8", newline="\n") as f:
        f.write(dump(catalogue))
    preview(image, os.path.join(args.out, "preview.png"), entry["swatches"])

    names = ", ".join(f"{k}: {v}" for k, v in entry["name"].items())
    with open(os.path.join(args.out, "title.txt"), "w", encoding="utf-8") as f:
        f.write(f"Add {brand} {model_name} {entry['name']['en']}")
    with open(os.path.join(args.out, "pr.md"), "w", encoding="utf-8") as f:
        f.write(
            f"| | |\n|---|---|\n"
            f"| Model | {brand} {model_name}{' (new)' if new_model else ''} |\n"
            f"| Colour | {names} |\n"
            f"| Swatches | {swatch_cell(entry['swatches'])} |\n"
            f"| Picture | `{entry['image']}` ({len(webp) // 1024} KB, {image.width}×{image.height}) |\n"
            f"| Author | @{author} |\n"
            + (f"| Source | {source} |\n" if source else "")
        )
    with open(os.path.join(args.out, "result.json"), "w", encoding="utf-8") as f:
        json.dump({"colour": entry["id"], "model": model_id, "new_model": new_model}, f)
    print(f"Added {entry['id']} to {model_id} ({entry['image']}, swatches {entry['swatches']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
