import argparse
from pathlib import Path


source_project = Path(__file__).resolve().parent.parent
parser = argparse.ArgumentParser()
parser.add_argument("--project-dir", type=Path, default=source_project)
args = parser.parse_args()
project = args.project_dir.resolve()
template = source_project / "deploy" / "launchd" / "ru.itmo.studybot.plist.template"
output = source_project / "data" / "ru.itmo.studybot.plist"
output.parent.mkdir(parents=True, exist_ok=True)
output.write_text(
    template.read_text(encoding="utf-8").replace("__PROJECT_DIR__", str(project)),
    encoding="utf-8",
)
print(output)
