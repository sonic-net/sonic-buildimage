import json
import sys

out = None
seen_keys = set()
for path in sys.argv[1:-1]:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if out is None:
        out = data
        seen_keys = {item["key"] for item in out.get("selected", [])}
    else:
        for item in data.get("selected", []):
            if item["key"] not in seen_keys:
                out["selected"].append(item)
                seen_keys.add(item["key"])
        # Merge dependency_check.packages as well so inventory_digest matches!
        dc_out = out.setdefault("dependency_check", {}).setdefault("packages", {})
        for pkg_name, pkg_info in data.get("dependency_check", {}).get("packages", {}).items():
            dc_out.setdefault(pkg_name, pkg_info)
with open(sys.argv[-1], "w", encoding="utf-8") as fh:
    json.dump(out, fh, indent=2)
