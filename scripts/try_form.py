"""
Tries the submission form on your computer, without GitHub.

Copies the catalogue, the images and the scripts to a temporary folder, fills the
form with what you give here and runs the same steps as the GitHub workflow there.
The repository itself is never changed. Shows the preview at the end.

    python scripts/try_form.py                    asks each field one by one
    python scripts/try_form.py --image pink.png --brand 8BitDo --model "Ultimate 2C BT" --colour Pink
    python scripts/try_form.py --image pad.webp --brand GuliKit --model "KK3" --colour Black --name "KK3 MAX" --id 045e:028e
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def field(value):
    return value if value else "_No response_"


def ask(label, optional=False):
    suffix = " (optional, Enter to skip)" if optional else ""
    while True:
        value = input(f"{label}{suffix}: ").strip().strip('"').strip("'")
        if value or optional:
            return value


def main():
    parser = argparse.ArgumentParser(description="Try the submission form locally.")
    parser.add_argument("--image", help="picture of the controller (png, webp or jpg)")
    parser.add_argument("--brand")
    parser.add_argument("--model")
    parser.add_argument("--colour")
    parser.add_argument("--name", default="", help="name shown in EmuMapper (optional)")
    parser.add_argument("--id", default="", help="controller id such as 2dc8:301b (optional)")
    parser.add_argument("--source", default="", help="where the picture comes from (optional)")
    parser.add_argument("--swatches", default="", help='main and accent colours such as "#EF86A5 #C53C70" (optional)')
    parser.add_argument("--author", default="local-test")
    parser.add_argument("--no-open", action="store_true", help="do not open the preview")
    args = parser.parse_args()

    interactive = not (args.image and args.brand and args.model and args.colour)
    if interactive:
        print("Fill the form (you can drag the picture into this window for its path).\n")
        args.image = args.image or ask("Picture")
        args.brand = args.brand or ask("Brand")
        args.model = args.model or ask("Model")
        args.colour = args.colour or ask("Colour")
        args.name = args.name or ask("Name shown in EmuMapper", optional=True)
        args.id = args.id or ask("Controller id", optional=True)
        print()

    image = os.path.abspath(args.image)
    if not os.path.isfile(image):
        print(f"Picture not found: {image}")
        return 1

    work = tempfile.mkdtemp(prefix="emumapper-form-")
    copy = os.path.join(work, "repo")
    out = os.path.join(work, "result")
    os.makedirs(copy)
    shutil.copy2(os.path.join(ROOT, "catalog.json"), copy)
    shutil.copytree(os.path.join(ROOT, "images"), os.path.join(copy, "images"))
    shutil.copytree(os.path.join(ROOT, "scripts"), os.path.join(copy, "scripts"),
                    ignore=shutil.ignore_patterns("__pycache__"))

    body = "\n\n".join([
        f"### Brand\n\n{args.brand}",
        f"### Model\n\n{args.model}",
        f"### Colour\n\n{args.colour}",
        "### Picture\n\n(local file)",
        f"### Name shown in EmuMapper\n\n{field(args.name)}",
        f"### Controller id\n\n{field(args.id)}",
        f"### Where the picture comes from\n\n{field(args.source)}",
        f"### Swatches\n\n{field(args.swatches)}",
    ]) + "\n"
    body_file = os.path.join(work, "issue.md")
    with open(body_file, "w", encoding="utf-8") as f:
        f.write(body)

    scripts = os.path.join(copy, "scripts")
    built = subprocess.run([sys.executable, os.path.join(scripts, "from_issue.py"),
                            "--out", out, "--body-file", body_file,
                            "--image", image, "--author", args.author])
    if built.returncode != 0:
        comment = os.path.join(out, "comment.md")
        if os.path.exists(comment):
            print("\nThe bot would answer on the issue:\n")
            print(open(comment, encoding="utf-8").read())
        print(f"Files: {work}")
        return 1

    checked = subprocess.run([sys.executable, os.path.join(scripts, "validate.py"), "--root", copy])

    print("\nThe pull request would say:\n")
    print(open(os.path.join(out, "pr.md"), encoding="utf-8").read())
    print(f"Files: {work}")
    print(f"Preview: {os.path.join(out, 'preview.png')}")
    if checked.returncode != 0:
        print("\nThe catalogue check failed, the pull request would not be opened.")

    if not args.no_open and hasattr(os, "startfile"):
        os.startfile(os.path.join(out, "preview.png"))
    return checked.returncode


if __name__ == "__main__":
    sys.exit(main())
