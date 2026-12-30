#!/usr/bin/env python3
"""
sbom_resolve_licenses.py — extract SPDX license expressions from
/usr/share/doc/<pkg>/copyright files captured during the build.

Inputs:
    --copyrights TARBALL    A copyrights.tar.gz produced by either
                            build_debian.sh (host rootfs) or by the
                            per-container collect_version_files hook.
                            May be passed multiple times.
    --output FILE           Write a JSON map { pkg: spdx_expr } here.
    --license-map FILE      Override default scripts/sbom_license_map.json
    --quiet                 Suppress per-package warnings.

The tarball entries are expected to look like
    usr/share/doc/<pkg>/copyright
We extract the package name from the directory and parse the file:

  1. If it has 'Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/'
     header, it is DEP-5. Translate each Files: stanza's License: to
     SPDX via the license map, keeping its "or", and AND the stanzas.

  2. Otherwise, attempt a heuristic pass via `licensecheck` (from the
     devscripts Debian package) if available. It reports several
     licenses as "A and/or B" without saying which; they are ANDed.

  3. Otherwise emit 'NOASSERTION' and surface a warning so the operator
     can decide whether to add a per-recipe LICENSE override.

The resolver is read-only and stateless — runs once per build inside
the aggregator (scripts/build_sbom.py).
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from typing import Optional


# ---------------------------------------------------------------------------
# License-map loading + lookup
# ---------------------------------------------------------------------------

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_LICENSE_MAP = os.path.join(_SCRIPT_DIR, "sbom_license_map.json")


def normalize_license_key(s: str) -> str:
    """Collapse whitespace and trim. Case-sensitive lookup first, then
    case-insensitive fallback is done by the caller via two map copies."""
    return re.sub(r"\s+", " ", s.strip())


class LicenseMap:
    def __init__(self, path: str):
        with open(path) as f:
            raw = json.load(f)
        # Skip the _comment key.
        self._exact = {
            normalize_license_key(k): v
            for k, v in raw.items() if not k.startswith("_")
        }
        self._lower = {k.lower(): v for k, v in self._exact.items()}

    def lookup(self, raw_id: str) -> Optional[str]:
        k = normalize_license_key(raw_id)
        if k in self._exact:
            return self._exact[k]
        kl = k.lower()
        if kl in self._lower:
            return self._lower[kl]
        return None


# ---------------------------------------------------------------------------
# DEP-5 parser (machine-readable copyright format 1.0)
# ---------------------------------------------------------------------------

_DEP5_HEADER_RE = re.compile(
    r"^Format:\s*https?://(?:www\.)?debian\.org/doc/"
    r"packaging-manuals/copyright-format/1\.0/?",
    re.IGNORECASE | re.MULTILINE,
)


def _split_paragraphs(text: str) -> list:
    """Split RFC822-ish copyright file into paragraphs."""
    paragraphs = []
    current: list = []
    for line in text.splitlines():
        if not line.strip():
            if current:
                paragraphs.append("\n".join(current))
                current = []
        else:
            current.append(line)
    if current:
        paragraphs.append("\n".join(current))
    return paragraphs


def _paragraph_fields(paragraph: str) -> dict:
    """Parse a DEP-5 paragraph into a {field: value} dict (multi-line
    values joined; leading-space continuations are folded). A value whose
    first line is empty starts with a newline."""
    fields: dict = {}
    current_key: Optional[str] = None
    current_val: list = []
    for line in paragraph.splitlines():
        if line.startswith((" ", "\t")):
            if current_key is not None:
                current_val.append(line.strip())
        else:
            if current_key is not None:
                fields[current_key] = "\n".join(current_val)
            if ":" in line:
                k, _, v = line.partition(":")
                current_key = k.strip()
                current_val = [v.strip()]
    if current_key is not None:
        fields[current_key] = "\n".join(current_val)
    return fields


def _license_id(name: str, lmap: LicenseMap) -> str:
    """The SPDX id or expression for one license name, else a LicenseRef,
    whose only legal characters are letters, digits, `.` and `-`."""
    mapped = lmap.lookup(name)
    if mapped:
        return mapped
    ref = re.sub(r"\+", "-or-later", re.sub("^LicenseRef-", "", name))
    ref = re.sub(r"[^A-Za-z0-9.]+", "-", ref).strip("-.")
    return f"LicenseRef-{ref or 'unnamed'}"


def _split(expr: str, op: str) -> list:
    """The operands of ``op`` outside any parentheses in ``expr``."""
    parts: list = [[]]
    depth = 0
    for word in expr.split():
        if word == op and not depth:
            parts.append([])
            continue
        depth += word.count("(") - word.count(")")
        parts[-1].append(word)
    return [" ".join(p) for p in parts]


def _join(op: str, exprs: list) -> str:
    """``exprs`` joined by AND / OR, without repeats."""
    other = "OR" if op == "AND" else "AND"
    terms: dict = {}
    for e in exprs:
        mixed = len(_split(e, other)) > 1
        terms.update(dict.fromkeys([f"({e})"] if mixed else _split(e, op)))
    if len(terms) == 1:
        only = next(iter(terms))
        return only[1:-1] if only.startswith("(") else only
    return f" {op} ".join(terms)


def spdx_expression(names: str, lmap: LicenseMap) -> str:
    """SPDX for a DEP-5 license synopsis or a licensecheck verdict.

    "and" binds tighter than "or" unless a comma comes first: "A or B,
    and C" is (A or B) and C. A bare comma lists licenses that all apply,
    or the choices of the "or" that ends the list. DEP-5 has no
    parentheses, so a choice written with them is not offered as one.
    """
    mapped = lmap.lookup(names)
    if mapped:
        return mapped
    names = re.sub(r"\s+or\s+(any\s+)?later(\s+version)?\b", "+", names,
                   flags=re.IGNORECASE).replace("and/or", "and")
    if "(" in names:
        names = re.sub(r"\s+or\s+", " and ", re.sub(r"[()]", " ", names),
                       flags=re.IGNORECASE)
    pieces = []
    for piece in re.split(r"(?:\s*,)+\s+", names.strip(", ")):
        lead = re.match(r"(and|or)\s+", piece, re.IGNORECASE)
        choices = [
            _join("AND", [_license_id(n, lmap) for n in
                          re.split(r"\s+and\s+", c, flags=re.IGNORECASE)])
            for c in re.split(r"\s+or\s+", piece[lead.end():] if lead
                              else piece, flags=re.IGNORECASE)
        ]
        pieces.append((lead.group(1).upper() if lead else "",
                       _join("OR", choices), len(choices) > 1))
    ops = {op for op, _, _ in pieces if op}
    if ops == {"OR"} or (not ops and pieces[-1][2]):
        return _join("OR", [e for _, e, _ in pieces])
    out = pieces[0][1]
    for op, e, _ in pieces[1:]:
        out = _join(op or "AND", [out, e])
    return out


def parse_dep5(text: str, lmap: LicenseMap) -> Optional[str]:
    """Returns an SPDX expression, or None if DEP-5 parse failed."""
    if not _DEP5_HEADER_RE.search(text[:500]):
        return None
    paragraphs = _split_paragraphs(text)
    licenses = []
    for p in paragraphs:
        fields = _paragraph_fields(p)
        if "License" not in fields or "Files" not in fields:
            continue
        # Take just the first line of the License: field — it's the
        # short identifier. The rest is the license text body.
        licenses.append(
            spdx_expression(fields["License"].partition("\n")[0], lmap))
    return _join("AND", licenses) if licenses else None


# ---------------------------------------------------------------------------
# licensecheck fallback
# ---------------------------------------------------------------------------


def _run_licensecheck(path: str) -> Optional[str]:
    """The licenses licensecheck names ('GPL-2+ and/or Zlib'), or None."""
    try:
        r = subprocess.run(
            ["licensecheck", "--shortname-scheme=debian,spdx",
             "--lines=0", path],
            capture_output=True, text=True, timeout=15, check=False,
        )
    except Exception:
        return None
    if r.returncode != 0:
        return None
    for line in r.stdout.splitlines():
        # "<path>: [*No copyright*] <license> [<remark>]"
        if line.startswith(path + ":"):
            lic = re.sub(r"\*No copyright\*|\[[^]]*\]", "",
                         line[len(path) + 1:]).strip()
            if lic and lic.upper() != "UNKNOWN":
                return lic
    return None


def parse_licensecheck(path: str, lmap: LicenseMap) -> Optional[str]:
    raw = _run_licensecheck(path)
    if not raw:
        return None
    # An exception after a list does not say which license it modifies.
    raw = re.sub(r"^\((.*)\) with \S+ exception$", r"\1", raw)
    return spdx_expression(raw, lmap)


def resolve_copyright(text: str, lmap: LicenseMap) -> Optional[str]:
    """SPDX for the text of a copyright file, or None."""
    spdx = parse_dep5(text, lmap)
    if spdx:
        return spdx
    with tempfile.NamedTemporaryFile("w", prefix="sbom-cp-",
                                     suffix=".txt") as f:
        f.write(text)
        f.flush()
        return parse_licensecheck(f.name, lmap)


# ---------------------------------------------------------------------------
# Tarball iteration
# ---------------------------------------------------------------------------


_PKG_PATH_RE = re.compile(r"(?:^|/)usr/share/doc/([^/]+)/copyright$")


def resolve_from_tarball(
    tarball: str, lmap: LicenseMap, results: dict,
    noassertions: list, quiet: bool = False,
) -> None:
    """Walk a copyrights.tar.gz and populate results[pkg] = spdx_expr."""
    if not os.path.isfile(tarball):
        if not quiet:
            sys.stderr.write(
                f"[sbom_resolve_licenses.py] tarball not found: {tarball}\n"
            )
        return
    try:
        tf = tarfile.open(tarball, "r:*")
    except Exception as e:
        sys.stderr.write(
            f"[sbom_resolve_licenses.py] could not open {tarball}: {e}\n"
        )
        return

    with tf:
        for member in tf:
            if not member.isfile():
                continue
            m = _PKG_PATH_RE.search(member.name)
            if not m:
                continue
            pkg = m.group(1)
            if pkg in results:
                # Already resolved from an earlier tarball; keep the first.
                continue
            try:
                f = tf.extractfile(member)
                if f is None:
                    continue
                text = f.read().decode("utf-8", errors="replace")
            except Exception:
                continue

            spdx = resolve_copyright(text, lmap)
            if spdx:
                results[pkg] = spdx
            else:
                results[pkg] = "NOASSERTION"
                noassertions.append(pkg)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--copyrights", action="append", default=[],
                    help="Path to a copyrights.tar.gz; repeatable.")
    ap.add_argument("--output", required=True,
                    help="Where to write the resolved map (JSON).")
    ap.add_argument("--license-map", default=DEFAULT_LICENSE_MAP,
                    help="Path to the SPDX translation table.")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    try:
        lmap = LicenseMap(args.license_map)
    except Exception as e:
        sys.stderr.write(
            f"[sbom_resolve_licenses.py] could not load license map: {e}\n"
        )
        return 1

    results: dict = {}
    noassertions: list = []
    for tarball in args.copyrights:
        resolve_from_tarball(tarball, lmap, results, noassertions,
                             quiet=args.quiet)

    try:
        with open(args.output, "w") as f:
            json.dump({
                "license_map_version": "1",
                "resolved": dict(sorted(results.items())),
                "noassertion_packages": sorted(noassertions),
            }, f, indent=2)
    except Exception as e:
        sys.stderr.write(
            f"[sbom_resolve_licenses.py] could not write {args.output}: {e}\n"
        )
        return 1

    resolved_count = len(results) - len(noassertions)
    total = len(results)
    pct = (100.0 * resolved_count / total) if total else 0.0
    sys.stderr.write(
        f"[sbom_resolve_licenses.py] resolved {resolved_count}/{total} "
        f"packages ({pct:.1f}%); {len(noassertions)} NOASSERTION\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
