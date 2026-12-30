"""Install a temporary, digest-verified pip wheelhouse in the stock VS seed."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from tools.bazel.ci.https_download import open_https
from scripts.python_lock_pins import pins as lock_pins

LOCK = Path(__file__).with_suffix(".lock")
CONSTRAINTS = Path("files/build/versions/host-image/versions-py3")
# The host's Python lock; its versions replace the frozen ones (scripts/prepare_debian_image_buildinfo.sh).
HOST_LOCK = Path(__file__).resolve().parents[3] / "files/host-python/requirements_lock.txt"
STOCK_CONFIG = Path("files/image_config/pip/pip.conf")
STAGING = Path("var/lib/sonic-configured-host-pip")


def host_pins(constraints, host_lock):
    """The host's versions: the lock's pins, and the frozen versions of everything else."""
    norm = lambda pin: re.sub(r"[-_.]+", "-", pin.partition("==")[0]).lower()
    locked = set(lock_pins(host_lock.read_text(), "amd64"))
    names = {norm(pin) for pin in locked}
    return locked | {pin for pin in constraints.read_text().splitlines() if norm(pin) not in names}


def rank(filename):
    """Order a release's files: CPython 3.13 x86-64 wheel, abi3 wheel, pure wheel, source."""
    if filename.endswith(".whl"):
        python, abi, platform = filename[:-4].split("-")[-3:]
        linux = re.search(r"manylinux.*x86_64", platform)
        if "cp313" in python.split(".") and abi == "cp313" and linux:
            return 0
        if abi == "abi3" and linux:
            return 1
        if platform == "any" and abi == "none" and "py3" in python.split("."):
            return 2
        return None
    return 3 if filename.endswith((".tar.gz", ".zip")) else None


def locked_archive(pin, text):
    """The host lock's archive for one pin: a requirement, SHA-256 and URL line."""
    name, _, version = pin.partition("==")
    entry = re.search(rf"^{re.escape(name)}=={re.escape(version)}(?=[\s;\\]).*?(?=^\S|\Z)", text, re.M | re.S | re.I)
    hashes = set(re.findall(r"--hash=sha256:([0-9a-f]{64})", entry.group(0) if entry else ""))
    for attempt in range(3):
        try:
            with open_https(f"https://pypi.org/pypi/{name}/{version}/json", "pypi.org", timeout=60) as response:
                files = [item for item in json.load(response)["urls"] if item["digests"]["sha256"] in hashes]
            break
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)
    ranked = sorted((rank(item["filename"]), item["filename"], item) for item in files
                    if rank(item["filename"]) is not None)
    if not ranked:
        raise ValueError(f"no CPython 3.13 x86-64 archive in the host lock for {pin}")
    best = ranked[0][2]
    return f"{pin} {best['digests']['sha256']} {best['url']}"


def archives(lock, constraints, host_lock=HOST_LOCK):
    """The wheelhouse: the host lock's pins, and the frozen ones listed in the VS lock."""
    pins = host_pins(constraints, host_lock)
    text = host_lock.read_text()
    with ThreadPoolExecutor(max_workers=6) as pool:
        locked = list(pool.map(lambda pin: locked_archive(pin, text), sorted(lock_pins(text, "amd64"))))
    seen = set()
    for line in lock.read_text().splitlines() + locked:
        if not line or line.startswith("#"):
            continue
        requirement, digest, url = line.split()
        parsed = urlsplit(url)
        filename = parsed.path.rsplit("/", 1)[-1]
        if (requirement not in pins or requirement in seen or parsed.scheme != "https"
                or parsed.netloc != "files.pythonhosted.org" or parsed.query or parsed.fragment
                or not re.fullmatch(r"[0-9a-f]{64}", digest)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]*\.(whl|tar\.gz|zip)", filename)):
            raise ValueError(f"invalid or stale configured-host Python lock: {requirement}")
        seen.add(requirement)
        yield filename, digest, url


def download(directory, archive):
    filename, expected, url = archive
    target_path = directory / filename
    for attempt in range(3):
        digest = hashlib.sha256()
        try:
            with open_https(url, "files.pythonhosted.org", timeout=60) as source, target_path.open("wb") as target:
                for block in iter(lambda: source.read(1024 * 1024), b""):
                    digest.update(block)
                    target.write(block)
            break
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)
    if digest.hexdigest() != expected:
        raise ValueError(f"configured-host Python archive digest mismatch: {filename}")


def install(root):
    config = root / "etc/pip.conf"
    if config.is_symlink() or config.read_bytes() != STOCK_CONFIG.read_bytes():
        raise ValueError("expected the stock pip configuration in the unpersonalized VS host")
    sources = list(archives(LOCK, CONSTRAINTS))
    directory = root / STAGING
    directory.mkdir(mode=0o755)
    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(lambda item: download(directory, item), sources))
        # Keep the original inode and its metadata for removal before sealing.
        staged_config = directory / "pip.conf"
        staged_config.write_bytes(config.read_bytes().rstrip() + (
            f"\nno-index = true\nfind-links = file:///{STAGING}\nno-cache-dir = true\n"
        ).encode())
        os.link(config, directory / "original-pip.conf")
        os.replace(staged_config, config)
    except BaseException:
        shutil.rmtree(directory)
        raise


def remove(root):
    directory = root / STAGING
    os.replace(directory / "original-pip.conf", root / "etc/pip.conf")
    shutil.rmtree(directory)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--remove", action="store_true")
    args = parser.parse_args()
    (remove if args.remove else install)(args.root)
