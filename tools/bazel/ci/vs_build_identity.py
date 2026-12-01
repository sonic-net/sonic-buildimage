"""Write the declared build identity used by the VS host and installer tests."""

import datetime
import getpass
import json
import os
from pathlib import Path
import socket
import subprocess
import sys


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def main(output):
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    now = (datetime.datetime.fromtimestamp(int(epoch), datetime.timezone.utc)
           if epoch else datetime.datetime.now(datetime.timezone.utc))
    identity = {
        "commit_id": git("rev-parse", "--short", "HEAD"),
        "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
        "build_date": now.strftime("%a %b %d %H:%M:%S UTC %Y"),
        "build_number": os.environ.get("BUILD_NUMBER") or "0",
        "built_by": getpass.getuser() + "@" + (os.environ.get("BUILD_HOSTNAME") or socket.gethostname()),
        "lastchg_day": int(now.timestamp()) // 86400,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(identity, indent=2) + "\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
