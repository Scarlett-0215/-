"""构建 CloudBase 免费 HTTP 云函数代码包，需 Python 和 Node.js/npm。"""
import pathlib
import shutil
import subprocess
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent
TARGET = ROOT / "build" / "cloudbase"
TARGET.mkdir(exist_ok=True, parents=True)
for relative in ("index.js", "dispatch.py", "scf_bootstrap", "package.json", "package-lock.json"):
    shutil.copy2(ROOT / "cloudbase" / relative, TARGET / relative)
for relative in ("engine.py", "reference.py", "report.py", "dialogue.py",
                 "test_report.json", "acceptance_report.json", "web/index.html"):
    (TARGET / relative).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / relative, TARGET / relative)
npm = shutil.which("npm.cmd") or shutil.which("npm")
if not npm:
    raise SystemExit("请先安装 Node.js 24。")
subprocess.run([npm, "ci", "--ignore-scripts", "--registry", "https://registry.npmmirror.com",
                "--cache", str(ROOT / "build" / "npm-cache"), "--no-audit", "--no-fund"],
               cwd=TARGET, check=True)
destination = ROOT / "build" / "option-lab-cloudbase.zip"
with zipfile.ZipFile(destination, "w") as archive:
    for file in sorted(TARGET.rglob("*")):
        if file.is_file() and "__pycache__" not in file.parts:
            name = file.relative_to(TARGET).as_posix()
            item = zipfile.ZipInfo(name)
            item.create_system = 3
            item.external_attr = ((0o100755 if name == "scf_bootstrap" else 0o100644) << 16)
            item.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(item, file.read_bytes())
print(destination)
