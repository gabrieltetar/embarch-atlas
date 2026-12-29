"""A fake of the usage script the harness asks: STUB_WEEK percent of the week used, or nothing it can read."""
import json
import os
import sys

if os.environ.get("STUB_WEEK_LOG"):
    with open(os.environ["STUB_WEEK_LOG"], "a") as f:
        f.write(" ".join(sys.argv[1:]) + "\n")
week = os.environ.get("STUB_WEEK", "20")
print("no usage here" if week == "unreadable" else json.dumps({"rate_limits": {"seven_day": {"used_percentage": float(week)}}}))
