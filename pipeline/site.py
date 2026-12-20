import json
import shutil
from pathlib import Path

TEMPLATE = Path(__file__).with_name("template.html")


def render(site_dir: Path) -> Path:
    data = site_dir / "data"
    index = json.loads((data / "index.json").read_text())
    latest = (data / f"{index[-1]}.json").read_text()
    html = TEMPLATE.read_text(encoding="utf-8").replace(
        "__LATEST__", latest.replace("</", "<\\/"))
    shutil.copytree(TEMPLATE.parent / "assets", site_dir / "assets", dirs_exist_ok=True)
    out = site_dir / "index.html"
    out.write_text(html, encoding="utf-8")
    return out
