"""Send a log file to a running service and wait until it is grouped. Needs no packages.

CRASH_DEDUPE_ADMIN_TOKEN=... python examples/send.py examples/app.log
"""

import json
import os
import re
import sys
import time
import urllib.request

URL = os.environ.get("CRASH_DEDUPE_URL", "http://127.0.0.1:8000") + "/api/v1"


def call(method, path, token, body=None):
    request = urllib.request.Request(
        URL + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request) as reply:
        return json.load(reply)


admin = os.environ["CRASH_DEDUPE_ADMIN_TOKEN"]
project = call("POST", "/projects", admin, {"name": f"example-{int(time.time())}"})
with open(sys.argv[1]) as log:
    blocks = re.split(r"\n(?=\d{4}-\d\d-\d\d )", log.read())
events = [{"trace": b, "release": "1.4.0"} for b in blocks if "Traceback" in b or "\tat " in b]
call("POST", "/events", project["key"], {"events": events})

for _ in range(100):
    found = call("GET", f"/projects/{project['id']}/groups?sort=events", admin)["groups"]
    if sum(g["events"] for g in found) == len(events):
        break
    time.sleep(0.2)
else:
    sys.exit("the worker did not store the events within 20 seconds")
print(f"{len(events)} reports, {len(found)} bugs")
for g in found:
    print(f"{g['events']:5}x {g['type']}: {g['message']}")
