import sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import pathlib
p = "D:/software/langGraph/.gen_golden.py"
s = open(p, encoding="utf-8").read()
if "import pathlib" not in s.split("script =")[0]:
    s = s.replace("import sys", "import sys\nimport pathlib", 1)
open(p, "w", encoding="utf-8", newline="\n").write(s)
print("pathlib import added")
