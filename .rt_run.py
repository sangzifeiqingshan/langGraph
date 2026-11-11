import subprocess
import sys
import pathlib

BASE = pathlib.Path("D:/software/langGraph/backend")
PY = str(BASE / ".venv/Scripts/python.exe")
for f in (".rt_apply.py", ".rt_resume.py", ".rt_common.py"):
    data = (BASE / f).read_bytes()
    if data.startswith(b"\xef\xbb\xbf"):
        (BASE / f).write_bytes(data[3:])
        print(f, "BOM removed")
# 合并脚本避免相对导入问题：apply 独立执行
r = subprocess.run([PY, str(BASE / ".rt_apply.py")], capture_output=True, text=True,
                   encoding="utf-8", errors="replace", cwd=str(BASE))
print(r.stdout[-600:] if r.stdout else "", r.stderr[-300:] if r.returncode else "")
