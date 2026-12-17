"""Prepare score batches and commit immutable reports from JSON on stdin."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import unquote_plus, urlsplit, urlunsplit
from uuid import uuid4


def identity(topic, url):
    parts = urlsplit(url)
    def tracking(pair):
        key = unquote_plus(pair.partition("=")[0]).lower()
        return key.startswith("utm_") or key in {"gclid", "fbclid"}
    query = "&".join(pair for pair in parts.query.split("&") if not tracking(pair))
    return topic, urlunsplit(parts._replace(query=query))


def cards(report):
    for section in ("radar_hits", "research"):
        for item in report.get(section, []):
            yield item["topic"], item
    for topic, group in report.get("hot_news", {}).items():
        for item in group:
            yield topic, item


def history(root):
    return sorted(p for p in root.glob("radar-*.json") if p.name != "radar-latest.json")


def prepare(items, root):
    # Only committed reports establish delivery. Old URL-only indexes cannot
    # distinguish a corrected document from the original.
    seen = {}
    for path in history(root):
        for topic, item in cards(json.loads(path.read_text(encoding="utf-8"))):
            seen[identity(topic, item["url"])] = item.get("fingerprint")
    unique = {}
    for item in items:
        key = identity(item["topic"], item["url"])
        prior = unique.get(key, item)
        hashes = {row["content_sha256"] for row in (prior, item) if row.get("content_sha256")}
        if len(hashes) > 1:
            raise ValueError("conflicting content hashes for one URL, refresh the source")
        unique[key] = dict(max((prior, item), key=lambda row: len(row["snippet"])))
        if hashes:
            unique[key]["content_sha256"] = hashes.pop()
    rows = []
    run = uuid4().hex
    for key, item in unique.items():
        material = [item["title"], item["snippet"], item.get("content_sha256"), item.get("date")]
        fingerprint = hashlib.sha256(json.dumps(material).encode()).hexdigest()
        if seen.get(key) == fingerprint:
            continue
        batch = f"radar_{run}_{len(rows) // 30}"
        tags = [re.sub(r"[^A-Za-z0-9_-]", "", t) for t in item["tags"]]
        rows.append(dict(item, batch=batch, fingerprint=fingerprint,
                         tags=",".join(filter(None, tags + [batch]))))
    return rows


def publish(report, root):
    start = datetime.fromisoformat(report["generated_at"].replace("Z", "+00:00"))
    if start.tzinfo is None:
        raise ValueError("generated_at requires an offset")
    stamp = start.astimezone(timezone.utc).strftime("%Y-%m-%d-%H%M%S-%f")
    for topic, item in cards(report):
        if not topic or not item["url"] or not re.fullmatch("[0-9a-f]{64}", item["fingerprint"]):
            raise ValueError("missing collection identity")
    root.mkdir(parents=True, exist_ok=True)
    data = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    with tempfile.NamedTemporaryFile(dir=root, mode="w", encoding="utf-8", delete=False) as out:
        tmp = Path(out.name)
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
    try:
        # Publish a complete file without overwriting any concurrent winner.
        for sequence in range(10000):
            path = root / f"radar-{stamp}-{sequence:04}.json"
            try:
                os.link(tmp, path)
                break
            except FileExistsError:
                if path.read_text(encoding="utf-8") == data:
                    break
        else:
            raise FileExistsError("report sequence exhausted")
        # latest is a replaceable view. Recheck after replacement in case
        # another writer committed a newer run during the copy.
        while True:
            newest = history(root)[-1]
            with tempfile.NamedTemporaryFile(dir=root, delete=False) as view:
                view.write(newest.read_bytes())
            os.replace(view.name, root / "radar-latest.json")
            if history(root)[-1] == newest:
                return path
    finally:
        tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["prepare", "publish"])
    args = parser.parse_args()
    payload = json.load(sys.stdin)
    reports = Path("reports")
    if args.action == "prepare":
        print(json.dumps(prepare(payload, reports), ensure_ascii=False))
    else:
        print(publish(payload, reports))
