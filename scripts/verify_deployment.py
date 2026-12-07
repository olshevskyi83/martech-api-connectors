import json
import os
import sys
import httpx

BASE_URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:3006"
AUTH = (os.getenv("ADMIN_USERNAME", ""), os.getenv("ADMIN_PASSWORD", "")) if os.getenv("ADMIN_USERNAME") else None

report = {"base_url": BASE_URL, "checks": {}}
with httpx.Client(timeout=10.0, auth=AUTH) as client:
    h = client.get(f"{BASE_URL}/health")
    report["checks"]["health"] = {"status_code": h.status_code, "body": h.json()}
    ui = client.get(f"{BASE_URL}/")
    report["checks"]["admin_ui"] = {"status_code": ui.status_code, "has_title": "MarTech API Connectors" in ui.text}
    ex = client.get(f"{BASE_URL}/api/executions")
    report["checks"]["executions"] = {"status_code": ex.status_code, "count": len(ex.json().get("executions", []))}

ok = report["checks"]["health"]["status_code"] == 200 and report["checks"]["admin_ui"]["status_code"] == 200
report["overall"] = "PASS" if ok else "FAIL"
print(json.dumps(report, indent=2))
sys.exit(0 if ok else 1)
