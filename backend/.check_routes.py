import sys
sys.path.insert(0, "src")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import smartsvc.main  # noqa
from smartsvc.main import create_app
app = create_app()
spec = app.openapi()
paths = sorted(spec["paths"].keys())
print("paths:", len(paths))
print([p for p in paths if p in ("/api/v1/orders", "/api/v1/kb/documents",
                                 "/api/v1/chat/conversations", "/api/v1/stats/dashboard",
                                 "/api/v1/stats/analytics", "/api/v1/admin/users")])
