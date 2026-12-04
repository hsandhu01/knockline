import shutil
from pathlib import Path

if not Path("web/demo.json").is_file():
    raise SystemExit("Generate replay data first: python3 -m knockline export-demo")
if Path("dist").exists():
    shutil.rmtree("dist")
shutil.copytree("web", "dist")
print("Built static inspector. Device recording remains local.")
