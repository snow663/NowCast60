"""Make a portable source ZIP that is also runnable with Python."""

import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parent.parent


def build(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    files = [
        "SKILL.md",
        "LICENSE",
        "README.md",
        "docs/chat.md",
        "docs/agents.md",
        "docs/data.md",
        "docs/methods.md",
        "docs/field-guide.md",
        "docs/newell.md",
        "nowcast60/data/newell-sd.json",
        "community/README.md",
        "CONTRIBUTING.md",
        "examples/observations.csv",
        "examples/observations-us.csv",
    ]
    files += sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "nowcast60").glob("*.py"))
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as z:

        def put(name, data):
            z.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)

        guide = (ROOT / "docs" / "chat.md").read_text(encoding="utf-8")
        if path.name == "NowCast60-Newell.zip":
            guide = guide.replace("NowCast60-Chat.zip", path.name)
        put("START_HERE.md", guide.replace("](newell.md)", "](docs/newell.md)"))
        put("__main__.py", "from nowcast60.__main__ import main\nraise SystemExit(main())\n")
        for name in files:
            put(name, (ROOT / name).read_bytes())
    print(path)


if __name__ == "__main__":
    build(sys.argv[1] if len(sys.argv) > 1 else "dist/NowCast60-Chat.zip")
