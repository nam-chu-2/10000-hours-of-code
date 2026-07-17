#!/usr/bin/env python3
"""Build a self-contained GEDS directory page from the official open-data export.

    python3 build.py                # fetch (or reuse cache) -> geds.html
    python3 build.py --use-cache    # never touch the network
    python3 build.py --allow-stale  # override the freshness guard (say why in the PR)

Source of truth: https://open.canada.ca/data/en/dataset/8ec4a9df-b76b-4a67-8f93-cdbc2e040098
Licence: Open Government Licence - Canada.
"""

import argparse
import base64
import csv
import datetime as dt
import gzip
import io
import json
import re
import sys
import unicodedata
import urllib.request
import zipfile
from email.utils import parsedate_to_datetime
from pathlib import Path

# The catalogued host (api.geds-sage.gc.ca) is 404, and the bare host geds-sage.gc.ca
# answers 200 with a well-formed CSV frozen at 2020-10-11. Only this host is live, so
# it is asserted rather than configured -- see the guard in fetch().
URL = "https://new.geds-sage.gc.ca/GEDS20/dist/opendata/gedsOpenData.zip"
EXPECTED_HOST = "new.geds-sage.gc.ca"
MAX_AGE_DAYS = 14

DEPARTMENTS = {
    "Statistics Canada",
    "Public Health Agency of Canada",
    "Canada Border Services Agency",
}

# Every column is duplicated (EN)/(FR); this map is the seam for adding French later.
COLS = {
    "surname": "Surname",
    "given": "GivenName",
    "title": "Title (EN)",
    "email": "Email",
    "phone": "Telephone Number",
    "dept": "Department Name (EN)",
    "org": "Organization Structure (EN)",
}

HERE = Path(__file__).parent
CACHE = HERE / "cache" / "gedsOpenData.zip"
META = HERE / "cache" / "meta.json"
LDAP_NOISE = re.compile(r"\s*\([^)]*\)")


def die(title, *lines):
    print("\n" + "=" * 78, file=sys.stderr)
    print(title, file=sys.stderr)
    for line in lines:
        print("  " + line, file=sys.stderr)
    print("=" * 78 + "\n", file=sys.stderr)
    sys.exit(1)


def fold(s):
    """Accent-insensitive lowercase. The JS side must match this exactly, or the 89%
    of emails we reconstruct from names come out wrong."""
    return "".join(
        c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c)
    ).lower()


def fetch(use_cache, allow_stale):
    """Return (zip_path, snapshot_date). Guards freshness before downloading 17MB."""
    if use_cache:
        if not CACHE.exists():
            die("NO CACHED DATA", f"Expected {CACHE}", "Run without --use-cache while online.")
        # The zip's mtime is when WE copied it, not when GEDS published it. Reporting the
        # build date as the snapshot date would overstate how fresh the data is, so the
        # source's Last-Modified is recorded at fetch time and read back here.
        if not META.exists():
            die("NO CACHE METADATA", f"Expected {META}",
                "Cannot prove how old the cached data is. Re-fetch while online,",
                "or write meta.json with the source's Last-Modified date.")
        stamp = dt.date.fromisoformat(json.loads(META.read_text())["last_modified"])
        age = (dt.date.today() - stamp).days
        print(f"  cache   {CACHE.name} ({CACHE.stat().st_size / 1e6:.1f} MB), "
              f"published {stamp} ({age}d old)")
        if age > MAX_AGE_DAYS and not allow_stale:
            die("CACHED DATA IS STALE",
                f"Cached snapshot is from {stamp} ({age} days old; threshold {MAX_AGE_DAYS}).",
                "Re-fetch while online, or override with --allow-stale.")
        return CACHE, stamp

    host = urllib.parse.urlparse(URL).netloc
    if host != EXPECTED_HOST:
        die("WRONG HOST", f"{host!r} is not {EXPECTED_HOST!r}.")

    req = urllib.request.Request(URL, method="HEAD")
    with urllib.request.urlopen(req, timeout=60) as r:
        last_mod = r.headers.get("Last-Modified")

    # No header means no proof of freshness, which is the same epistemic state as stale.
    if not last_mod:
        if not allow_stale:
            die("NO Last-Modified HEADER", f"URL: {URL}",
                "Without it we cannot tell 2026 data from the frozen 2020 mirror.",
                "Override: --allow-stale")
        stamp = dt.datetime.now(dt.timezone.utc)
    else:
        stamp = parsedate_to_datetime(last_mod)
        age = (dt.datetime.now(dt.timezone.utc) - stamp).days
        print(f"  source  Last-Modified {stamp.date()} ({age}d old)")
        if age > MAX_AGE_DAYS and not allow_stale:
            die(
                "STALE SOURCE - BUILD ABORTED",
                f"URL:           {URL}",
                f"Last-Modified: {stamp.date()}  ({age} days old; threshold {MAX_AGE_DAYS})",
                "",
                "The catalog claims a DAILY refresh, so this is NOT normal.",
                "Likely cause: this endpoint now mirrors the frozen Oct-2020 snapshot that",
                "geds-sage.gc.ca (bare host) serves, or GEDS moved the live file again.",
                "",
                f"Check by hand:  curl -sI {URL} | grep -i last-modified",
                "Override:       --allow-stale",
            )

    print(f"  fetch   {URL}")
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    urllib.request.urlretrieve(URL, CACHE)
    META.write_text(json.dumps({
        "url": URL,
        "last_modified": stamp.date().isoformat(),
        "fetched_at": dt.datetime.now(dt.timezone.utc).date().isoformat(),
        "bytes": CACHE.stat().st_size,
    }, indent=2))
    print(f"          {CACHE.stat().st_size / 1e6:.1f} MB")
    return CACHE, stamp.date()


def segments(raw):
    """'Canada (O=GC,C=CA):StatCan (OU=..):Analytical Studies (OU=..)'
       -> ('Statistics Canada', 'Analytical Studies')

    Returns a tuple: callers must sort on this, NOT on a joined string. With ':' as
    the delimiter, sibling 'Team A Two' sorts before child 'Team A:Sub' (space 0x20 <
    colon 0x3A), interleaving a subtree with its siblings and corrupting headcounts.
    """
    segs = [LDAP_NOISE.sub("", s).strip() for s in raw.split(":")]
    segs = [s for s in segs if s]
    return tuple(segs[1:] if segs and segs[0] == "Canada" else segs)  # drop constant root


def read_rows(zip_path, limit=None):
    csv.field_size_limit(1 << 24)  # org paths are long
    seen_depts = set()
    rows = []
    with zipfile.ZipFile(zip_path) as z:
        with z.open("gedsOpenData.csv") as raw:
            # ISO-8859-1 is byte-wise lossless, so a UTF-8 file would NOT throw here --
            # it would decode to silent mojibake. sanity() checks for that.
            stream = io.TextIOWrapper(raw, encoding="iso-8859-1", newline="")
            reader = csv.DictReader(stream)
            missing = [c for c in COLS.values() if c not in (reader.fieldnames or [])]
            if missing:
                die("SCHEMA CHANGED", f"Missing columns: {missing}")
            for row in reader:
                dept = (row[COLS["dept"]] or "").strip()
                seen_depts.add(dept)
                if dept in DEPARTMENTS:
                    rows.append(row)
                    if limit and len(rows) >= limit:
                        break
    # A department name that matches nothing is how you ship an empty subset and never
    # notice; this already happened once during research with a truncated name.
    for want in DEPARTMENTS:
        if want not in seen_depts:
            close = [d for d in seen_depts if want.split()[0].lower() in d.lower()][:3]
            die("DEPARTMENT NOT FOUND", f"{want!r} matched 0 rows.",
                f"Did you mean: {close}" if close else "No similar names found.")
    return rows


def sanity(rows, derivable, with_email):
    n = len(rows)
    if n < 5000:
        die("TOO FEW ROWS", f"{n} rows; expected ~12,000. Truncated download?")
    ratio = derivable / with_email if with_email else 0
    if not 0.75 <= ratio <= 0.97:
        die("EMAIL DERIVATION OFF", f"{ratio:.0%} derivable; expected ~89%.",
            "fold() probably regressed -- it must match the JS implementation.")
    # Mojibake check: accented names are common in this data; if ISO-8859-1 were wrong
    # we'd see U+FFFD or stray 'Ã' sequences instead of real accents.
    blob = "".join((r[COLS["surname"]] or "") for r in rows[:5000])
    if "�" in blob or "Ã¢" in blob or "Ã©" in blob:
        die("ENCODING LOOKS WRONG", "Found mojibake in surnames; source may not be ISO-8859-1.")


def encode(rows):
    rows.sort(key=lambda r: (segments(r[COLS["org"]] or ""),
                             r[COLS["surname"]] or "", r[COLS["given"]] or ""))

    labels, nodes, node_ix = {}, [], {}

    def node_for(path):
        if not path:
            return -1
        if path in node_ix:
            return node_ix[path]
        parent = node_for(path[:-1])
        label = path[-1]
        labels.setdefault(label, len(labels))
        nodes.append((parent, labels[label]))
        node_ix[path] = len(nodes) - 1
        return node_ix[path]

    titles, domains = {}, {}

    def intern(d, v):
        d.setdefault(v, len(d))
        return d[v]

    given, surname, title, org, dom, local, tel = [], [], [], [], [], [], []
    derivable = with_email = 0
    for r in rows:
        g = (r[COLS["given"]] or "").strip()
        s = (r[COLS["surname"]] or "").strip()
        given.append(g)
        surname.append(s)
        title.append(intern(titles, (r[COLS["title"]] or "").strip()))
        org.append(node_for(segments(r[COLS["org"]] or "")))
        email = (r[COLS["email"]] or "").strip().lower()
        if email and "@" in email:
            with_email += 1
            lp, host = email.split("@", 1)
            dom.append(intern(domains, host))
            if fold(lp) == fold(f"{g}.{s}").replace(" ", "."):
                local.append("")  # reconstructable from the name; 89% of the time
                derivable += 1
            else:
                local.append(lp)
        else:
            dom.append(-1)
            local.append("")
        tel.append(re.sub(r"\D", "", r[COLS["phone"]] or ""))

    sanity(rows, derivable, with_email)

    def delta(a):  # sorted by org, so these columns are mostly runs of zeros
        return [a[0]] + [a[i] - a[i - 1] for i in range(1, len(a))] if a else []

    payload = {
        "ti": list(titles), "lab": list(labels), "dom": list(domains),
        "nd": [x for n in nodes for x in n],
        "gn": given, "sn": surname,
        "t": delta(title), "o": delta(org),
        "d": dom, "l": local, "p": tel,
    }
    stats = {"people": len(rows), "teams": len(nodes), "titles": len(titles),
             "derivable": derivable, "with_email": with_email}
    return payload, stats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--use-cache", action="store_true", help="never touch the network")
    ap.add_argument("--allow-stale", action="store_true", help="override freshness guard")
    ap.add_argument("--limit", type=int, help="subsample rows for a fast smoke build")
    args = ap.parse_args()

    print("\nGEDS directory build")
    zip_path, snapshot = fetch(args.use_cache, args.allow_stale)

    print("  parse   filtering to %d departments" % len(DEPARTMENTS))
    rows = read_rows(zip_path, args.limit)
    payload, stats = encode(rows)

    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
    gz = gzip.compress(raw, 9)
    b64 = base64.b64encode(gz).decode()

    template = (HERE / "index.html").read_text(encoding="utf-8")
    html = (template
            .replace("{{PAYLOAD}}", b64)
            .replace("{{SNAPSHOT_DATE}}", snapshot.isoformat()))
    out = HERE / "geds.html"
    out.write_text(html, encoding="utf-8")

    # Claude Artifacts wrap the file in their own <!doctype>/<head>/<body>, so publish a
    # fragment instead of a whole document or you get a nested one. The <style> lives in
    # <head>, so carry it across explicitly -- a body-only slice loses every rule.
    style = re.search(r"<style>.*?</style>", html, re.S).group(0)
    body = re.search(r"<body>(.*)</body>", html, re.S).group(1)
    (HERE / "geds.artifact.html").write_text(style + "\n" + body.strip() + "\n", encoding="utf-8")

    print(f"\n  {stats['people']:,} people · {stats['teams']:,} teams · {stats['titles']:,} titles")
    print(f"  {stats['derivable']:,}/{stats['with_email']:,} emails derived from names "
          f"({stats['derivable'] / stats['with_email']:.0%})")
    print(f"\n  raw JSON  {len(raw) / 1e6:6.2f} MB")
    print(f"  gzip      {len(gz) / 1024:6.0f} KB")
    print(f"  base64    {len(b64) / 1024:6.0f} KB")
    print(f"  {out.name}  {out.stat().st_size / 1024:6.0f} KB   (snapshot {snapshot})\n")


if __name__ == "__main__":
    import urllib.parse  # noqa: E402  (used by fetch's host guard)
    main()
