"""Check the real VS producer plan and reviewed lock without building an image."""
import os
import sys

if __name__ == "__main__":
    os.execv(sys.argv[1], sys.argv[1:])
