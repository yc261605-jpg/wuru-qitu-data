"""Fetch and normalize official CSV snapshots for the offline enforcement catalog."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import date
import hashlib
import io
import json
import math
from pathlib import Path
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request


USER_AGENT = "wuru-qitu-data-importer/1.0 (+https://github.com/yc261605-jpg/wuru-qitu-data)"
LICENSE_NAME = "政府資料開放授權條款－第 1 版 (OGDL-Taiwan-1.0)"
LICENSE_URL = "https://data.gov.tw/license"
CATALOG_EXPORT_URL = "https://data.gov.tw/datasets/export/csv"

SOURCES = {
    "TP": ("臺北市", 135957, "臺北市智慧管理科技執法設備資料表", (7, 8, 6, 5, None)),
    "TC": ("臺中市", 170673, "臺中市科技執法取締地點", (5, 4, 2, 3, None)),
    "TY": ("桃園市", 178168, "桃園市科技執法設備地點", (8, 9, 7, 5, 10)),
    "KH": ("高雄市", 176561, "高雄市115年路口科技執法監測系統設置地點", (5, 6, 2, 3, 4)),
    "KHP": ("高雄市", 176555, "高雄市115年不停讓行人科技執法監測系統設置地點", (5, 6, 2, 3, 4)),
    "HC": ("新竹市", 178144, "新竹市科技執法點位資訊", (3, 2, 0, 1, None)),
    "HCC": ("新竹縣", 109336, "新竹縣政府警察局固定式科學儀器執法設備設置地點", (6, 7, 5, 4, 8)),
    "CH": ("彰化縣", 172905, "彰化縣警察局固定式科技執法設備設置地點", (6, 7, 5, 4, 8)),
    "YL": ("雲林縣", 178357, "1150817雲林縣警察局科技執法設備設置地點一覽表", (6, 5, 1, 4, 2)),
    "KL": ("基隆市", 178159, "基隆市科技執法取締地點", (6, 7, 5, 4, 8)),
    "KM": ("金門縣", 178121, "金門縣固定式科學儀器執法設備設置地點-科技執法", (4, 5, 3, 2, None)),
    "TT": ("臺東縣", 179389, "臺東縣警察局科技執法偵測設置地點一覽表", None),
    "NT": ("新北市", 126156, "區間平均速率執法設備設置地點", None),
}

CHINESE_NUMERALS = {
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}


def agency_name(code: str, city: str) -> str:
    return city + ("警察局" if code in {"CH", "KL", "KM", "TT", "YL"} else "政府警察局")


def text(value: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value)).strip()


def point(a: str, b: str) -> tuple[float, float] | None:
    try:
        lat, lng = float(a), float(b)
    except ValueError:
        return None
    if 118 < lat < 123 and 21 < lng < 27:
        lat, lng = lng, lat
    if 21 < lat < 27 and 118 < lng < 123:
        return (lat, lng)
    return None


def direction(raw: str) -> int | str:
    cardinal = {
        "北": 0, "東": 90, "南": 180, "西": 270,
        "東北": 45, "東南": 135, "西南": 225, "西北": 315,
    }
    if re.search(r"雙向|全向|多向", raw):
        return ""
    incoming = re.search(r"(東北|東南|西北|西南|北|東|南|西)[向往至→]", raw)
    if incoming:
        return (cardinal[incoming[1]] + 180) % 360
    outgoing = re.fullmatch(r"(東北|東南|西北|西南|北|東|南|西)向", raw)
    return cardinal[outgoing[1]] if outgoing else ""


def bearing(start: tuple[float, float], end: tuple[float, float]) -> int:
    a, b = map(math.radians, (start[0], end[0]))
    delta = math.radians(end[1] - start[1])
    return round(math.degrees(math.atan2(
        math.sin(delta) * math.cos(b),
        math.cos(a) * math.sin(b) - math.sin(a) * math.cos(b) * math.cos(delta),
    ))) % 360


def kinds(raw: str) -> set[str]:
    result = set()
    for item in re.split(r"[、，,;/；]", raw):
        if re.search(r"兩段式|二段式|待轉", item):
            result.add("TWO_STAGE_TURN")
        elif re.search(r"轉彎|迴轉|回轉", item):
            result.add("TURN")
        elif re.search(r"(讓|禮讓)(行)?人|行人優先", item):
            result.add("PEDESTRIAN")
        elif "闖紅燈" in item:
            result.add("RED_LIGHT")
        elif re.search(r"停車|臨停|逆向|標誌|標線|淨空|人行道|專用道|禁行機車|禁行車道|未依規定行駛車道", item):
            result.add("OTHER")
    return result


def detect_kh_dynamic_row(code: str, row: list[str]) -> tuple[tuple[float, float] | None, str, str, str]:
    """Fallback for Kaohsiung announcements whose header became Column1..Column7."""
    coord_idx = None
    loc = None
    for idx in range(len(row) - 1):
        candidate = point(row[idx].strip(), row[idx + 1].strip())
        if candidate is not None:
            coord_idx = idx
            loc = candidate
            break
    if loc is None or coord_idx is None or coord_idx < 2:
        return None, "", "", ""
    address = text(row[2]) if len(row) > 2 else ""
    item = text(row[3]) if coord_idx > 3 else ""
    heading = text(row[coord_idx - 1]) if coord_idx >= 4 else ""
    if code == "KHP" and not item:
        item = "不停讓行人"
    return loc, address, item, heading


def from_row(code: str, row: list[str], cols: tuple | None, as_of: date):
    if code == "NT":
        if len(row) < 14 or "超速" not in row[7] or re.search(r"停用|撤除|宣導", row[3]):
            return
        fields = [re.findall(r"\d{2,3}\.\d+", cell) for cell in row[9:13]]
        for lat, lng, end_lat, end_lng in zip(*fields):
            start, end = point(lat, lng), point(end_lat, end_lng)
            if start and end and start != end:
                yield start, bearing(start, end), end, text(row[3]), {"SECTION"}, text(row[13])
        return
    if code == "TT":
        if len(row) < 4 or not row[0].strip().isdigit():
            return
        coords = re.findall(r"\d{2,3}\.\d+", row[2])
        if len(coords) != 2:
            return
        loc, address, item, heading = point(*coords), text(row[1]), text(row[3]), ""
    else:
        assert cols is not None
        lat, lng, name, item_col, direct = cols
        loc = None
        address = ""
        item = ""
        heading = ""
        if len(row) > max(lat, lng, name, item_col, direct or 0):
            if code == "TP" and len(row) > 11 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", row[11]):
                if date.fromisoformat(row[11]) > as_of:
                    return
            if code == "TC" and "區間" in row[1]:
                return
            loc = point(row[lat], row[lng])
            address = text(row[name])
            item = text(row[item_col])
            heading = text(row[direct]) if direct is not None else ""
        if loc is None and code in {"KH", "KHP"}:
            loc, address, item, heading = detect_kh_dynamic_row(code, row)
        if code == "KHP" and not item and loc:
            item = "不停讓行人"
    if not loc or not address or re.search(r"停用|未啟用|撤除|暫停|宣導期|移動式", " ".join(row)):
        return
    classified = kinds(item)
    if not classified and code == "TC" and len(row) > 1 and "多功能執法" in row[1] and item == address:
        classified = {"OTHER"}
    if classified:
        yield loc, direction(heading), None, address, classified, heading


def street_key(address: str) -> tuple[str, ...]:
    road = re.sub(r"^[\u4e00-\u9fff]{2,3}[市縣](?=.)", "", address)
    road = re.sub(r"^[\u4e00-\u9fff]{1,3}[區鄉鎮](?=.)", "", road)
    parts = re.split(r"與|/|、|及", road.replace("臺", "台"))
    return tuple(sorted(re.sub(r"路口$|口$|\s+", "", part) for part in parts))


def close(a: tuple[float, float], b: tuple[float, float]) -> bool:
    return math.hypot((a[0] - b[0]) * 111_200, (a[1] - b[1]) * 101_000) <= 30


def decode_csv_bytes(raw: bytes, label: str):
    for encoding in ("utf-8-sig", "cp950", "big5"):
        try:
            return csv.reader(raw.decode(encoding).lstrip("\ufeff").splitlines())
        except UnicodeDecodeError:
            continue
    raise ValueError(f"Unknown encoding: {label}")


def announcement_order(desc: str) -> int:
    match = re.search(r"第\s*(\d+|[一二三四五六七八九十]+)\s*次公告", desc)
    if not match:
        return 0
    token = match.group(1)
    if token.isdigit():
        return int(token)
    return CHINESE_NUMERALS.get(token, 0)


def select_distribution_url(code: str, distributions: list[dict]) -> str | None:
    """Select the exact CSV resource for counties bundling multiple files."""
    csv_items = []
    for dist in distributions:
        fmt = (dist.get("resourceFormat") or "").strip().upper()
        # Taitung's metadata appends trailing \r\n\r\n to resourceDownloadUrl
        url = (dist.get("resourceDownloadUrl") or "").strip()
        desc = (dist.get("resourceDescription") or "").strip()
        if fmt == "CSV" and url.startswith("https://"):
            csv_items.append((desc, url))
    if not csv_items:
        return None

    if code == "KL":
        # Keelung bundles TechArea.csv, TechAreaAvgRate.csv, TechAreafixCam.csv
        for desc, url in csv_items:
            filename = urllib.parse.urlparse(url).path.rsplit("/", 1)[-1].lower()
            if filename == "techarea.csv":
                return url
        for desc, url in csv_items:
            if "區間" not in desc and "測速" not in desc:
                return url

    if code == "TT":
        # Taitung bundles fixed speed cameras [0], tech enforcement [1], section speed [2]
        for desc, url in csv_items:
            if "科技執法" in desc and "區間" not in desc:
                return url

    if code in {"KH", "KHP"}:
        # Kaohsiung bundles 1st..Nth announcements in arbitrary order; pick highest N
        ranked = sorted(
            enumerate(csv_items),
            key=lambda pair: (announcement_order(pair[1][0]), pair[0]),
            reverse=True,
        )
        return ranked[0][1][1]

    return csv_items[0][1]


def http_get_bytes(url: str, timeout: int = 25, attempts: int = 3) -> bytes:
    """GET with retries for timeouts, connection errors and 5xx; 4xx fails immediately."""
    for attempt in range(1, attempts + 1):
        try:
            return http_get_once(url, timeout)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            code = getattr(exc, "code", None)
            if attempt == attempts or (code is not None and code < 500):
                raise
            time.sleep(5 * attempt)
    raise ValueError("attempts must be at least 1")


def http_get_once(url: str, timeout: int) -> bytes:
    cleaned = url.strip()
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme != "https":
        raise ValueError(f"Refusing non-HTTPS URL: {cleaned}")
    req = urllib.request.Request(cleaned, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        final_scheme = urllib.parse.urlparse(resp.geturl()).scheme
        if final_scheme != "https":
            raise ValueError(f"Redirected to non-HTTPS URL: {resp.geturl()}")
        return resp.read()


def fetch_remote_source(code: str, dataset_id: int) -> tuple[bytes, str, list[str]]:
    """Return (csv_bytes, remote_title, warnings) for one data.gov.tw dataset."""
    warnings: list[str] = []
    meta_url = f"https://data.gov.tw/api/v2/rest/dataset/{dataset_id}"
    raw_meta = http_get_bytes(meta_url, timeout=20)
    payload = json.loads(raw_meta.decode("utf-8")).get("result", {})
    remote_title = text(payload.get("title") or "")
    dists = payload.get("distribution") or []
    csv_url = select_distribution_url(code, dists)
    if not csv_url:
        raise ValueError(f"No HTTPS CSV distribution found in dataset {dataset_id}")
    if re.search(r"下架|廢止|停用", remote_title):
        warnings.append(f"{code} ({dataset_id}) 資料集標題顯示可能已停用：{remote_title}")
    try:
        csv_bytes = http_get_bytes(csv_url, timeout=25)
    except Exception as exc:
        raise ValueError(f"CSV 下載失敗 {csv_url}：{exc}") from exc
    return csv_bytes, remote_title, warnings


def detect_dataset_id_changes(as_of: date) -> list[str]:
    """Detect ROC-year drift in titles and scan data.gov.tw master catalog (6564) for newer dataset IDs."""
    notices: list[str] = []
    current_roc_year = as_of.year - 1911
    known_ids = {dataset_id for _, dataset_id, _, _ in SOURCES.values()}

    for code, (city, dataset_id, title, _) in SOURCES.items():
        roc_match = re.search(r"(11\d)(?:年|\d{4})", title)
        if roc_match and int(roc_match.group(1)) < current_roc_year:
            notices.append(
                f"[{code} {city}] 目前綁定資料集 {dataset_id}（{title}）年份舊於民國 {current_roc_year} 年，請確認官方是否另開新年度資料集編號。"
            )

    try:
        raw_catalog = http_get_bytes(CATALOG_EXPORT_URL, timeout=35)
        reader = csv.DictReader(io.StringIO(raw_catalog.decode("utf-8-sig", errors="replace")))
        for row in reader:
            raw_id = (row.get("資料集識別碼") or "").strip()
            if not raw_id.isdigit():
                continue
            did = int(raw_id)
            if did in known_ids:
                continue
            title = (row.get("資料集名稱") or "").strip()
            org = (row.get("提供機關") or "").strip()
            fmt = (row.get("檔案格式") or "").upper()
            if "科技執法" not in title or "CSV" not in fmt:
                continue
            for code, (city, cur_id, _, _) in SOURCES.items():
                short_city = city.replace("臺", "台")
                norm_text = (org + " " + title).replace("臺", "台")
                if short_city in norm_text and did > cur_id:
                    notices.append(
                        f"[{code} {city}] 偵測到政府開放資料平臺有較新的科技執法 CSV 資料集：{did}「{title}」（{org}），現用編號為 {cur_id}。"
                    )
                    break
    except Exception as exc:
        notices.append(f"[目錄巡檢] 無法連線檢查 data.gov.tw 總表（{exc}），略過新編號掃描。")

    return notices


def load_existing_by_source(existing_dir: Path | None) -> list[dict]:
    if not existing_dir or not (existing_dir / "points.tsv").is_file():
        return []
    preserved = []
    for line in (existing_dir / "points.tsv").read_text(encoding="utf-8").splitlines():
        cols = line.split("\t")
        if len(cols) != 9:
            continue
        loc = (float(cols[1]), float(cols[2]))
        head = int(cols[3]) if cols[3].isdigit() else cols[3]
        end = (float(cols[4]), float(cols[5])) if cols[4] and cols[5] else None
        preserved.append(dict(
            city=cols[0],
            loc=loc,
            head=head,
            end=end,
            name=cols[6],
            types=set(cols[7].split(",")),
            sources=set(cols[8].split(",")),
            road=street_key(cols[6]),
            raw_direction=str(head),
        ))
    return preserved


def merge_record(results: list[dict], record: dict):
    duplicate = next((
        cur for cur in results
        if cur["city"] == record["city"]
        and cur["road"] == record["road"]
        and cur["head"] == record["head"]
        and cur["raw_direction"] == record["raw_direction"]
        and close(cur["loc"], record["loc"])
        and (cur["end"] == record["end"] or (cur["end"] and record["end"] and close(cur["end"], record["end"])))
        and (cur["types"] & record["types"] or cur["loc"] == record["loc"])
    ), None)
    if duplicate:
        duplicate["types"].update(record["types"])
        duplicate["sources"].update(record["sources"])
    else:
        results.append(record)


def merge_preserved(results: list[dict], record: dict):
    """Rows kept from the previous release were already de-duplicated: only join identical rows."""
    same = next((
        cur for cur in results
        if all(cur[key] == record[key] for key in ("city", "name", "loc", "head", "end"))
    ), None)
    if same:
        same["types"].update(record["types"])
        same["sources"].update(record["sources"])
    else:
        results.append(record)


def load_existing_dates(existing_dir: Path | None) -> dict[str, str]:
    """Dataset URL -> fetch date recorded in the previous sources.tsv."""
    if not existing_dir or not (existing_dir / "sources.tsv").is_file():
        return {}
    rows = (line.split("\t") for line in (existing_dir / "sources.tsv").read_text(encoding="utf-8").splitlines())
    return {cols[2]: cols[3] for cols in rows if len(cols) == 4}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_manifest_and_outputs(
    output_dir: Path,
    points_bytes: bytes,
    sources_bytes: bytes,
    snapshot_date: date,
) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "points.tsv").write_bytes(points_bytes)
    (output_dir / "sources.tsv").write_bytes(sources_bytes)

    point_lines = [line for line in points_bytes.decode("utf-8").splitlines() if line.strip()]
    source_lines = [line for line in sources_bytes.decode("utf-8").splitlines() if line.strip()]
    cities = {line.split("\t")[0] for line in point_lines}

    manifest = {
        "schemaVersion": 1,
        "snapshotDate": snapshot_date.isoformat(),
        "pointCount": len(point_lines),
        "cityCount": len(cities),
        "sourceCount": len(source_lines),
        "pointsPath": "points.tsv",
        "pointsSha256": sha256_bytes(points_bytes),
        "sourcesPath": "sources.tsv",
        "sourcesSha256": sha256_bytes(sources_bytes),
        "license": LICENSE_NAME,
        "licenseUrl": LICENSE_URL,
    }
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    (output_dir / "manifest.json").write_bytes(manifest_bytes)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="Directory containing offline source-XX.csv snapshots")
    parser.add_argument("--fetch", action="store_true", help="Fetch latest CSVs directly from data.gov.tw")
    parser.add_argument("--existing", type=Path, help="Existing enforcement/v1 directory for fallback retention and diff")
    parser.add_argument("--output", type=Path, required=True, help="Output directory for points.tsv, sources.tsv, manifest.json")
    parser.add_argument("--snapshot-date", type=date.fromisoformat, default=date.today())
    parser.add_argument("--report", type=Path, help="Optional Markdown summary output path for Pull Requests")
    args = parser.parse_args()

    if not args.fetch and not args.input:
        parser.error("Either --fetch or --input must be specified.")

    existing_records = load_existing_by_source(args.existing)
    existing_counts = Counter(code for rec in existing_records for code in rec["sources"])

    existing_dates = load_existing_dates(args.existing)
    stale_codes: set[str] = set()
    failed_codes: set[str] = set()
    results: list[dict] = []
    warnings: list[str] = []

    for code, (city, dataset_id, title, cols) in SOURCES.items():
        parsed_for_source: list[dict] = []
        try:
            if args.fetch:
                raw_csv, _, fetch_warnings = fetch_remote_source(code, dataset_id)
                warnings.extend(fetch_warnings)
                rows = decode_csv_bytes(raw_csv, f"{code}:{dataset_id}")
            else:
                csv_path = args.input / f"source-{code}.csv"
                rows = decode_csv_bytes(csv_path.read_bytes(), str(csv_path))

            for row in rows:
                for loc, head, end, name, types, raw_direction in from_row(code, row, cols, args.snapshot_date):
                    parsed_for_source.append(dict(
                        city=city,
                        loc=loc,
                        head=head,
                        end=end,
                        name=name,
                        types=set(types),
                        sources={code},
                        road=street_key(name),
                        raw_direction=raw_direction,
                    ))
        except Exception as exc:
            failed_codes.add(code)
            warnings.append(f"[{code} {city}] 下載或解析失敗（{exc}）。")

        prev_count = existing_counts.get(code, 0)
        if prev_count > 0 and len(parsed_for_source) < math.ceil(prev_count * 0.7):
            warnings.append(
                f"[{code} {city}] 新解析筆數（{len(parsed_for_source)}）低於既有筆數（{prev_count}）的 70%，已自動保留該來源上一版點位，請人工確認。"
            )
            fallback_rows = [
                dict(
                    city=rec["city"],
                    loc=rec["loc"],
                    head=rec["head"],
                    end=rec["end"],
                    name=rec["name"],
                    types=set(rec["types"]),
                    sources={code},
                    road=rec["road"],
                    raw_direction=rec["raw_direction"],
                )
                for rec in existing_records
                if code in rec["sources"]
            ]
            stale_codes.add(code)
            for rec in fallback_rows:
                merge_preserved(results, rec)
        else:
            for rec in parsed_for_source:
                merge_record(results, rec)

    sources_ok = len(SOURCES) - len(failed_codes | stale_codes)
    retained = "、".join(code for code in SOURCES if code in failed_codes | stale_codes)
    print(f"Sources OK: {sources_ok}/{len(SOURCES)}" + (f" (not updated: {retained})" if retained else ""))

    if args.fetch:
        warnings.extend(detect_dataset_id_changes(args.snapshot_date))

    points_lines = []
    for row in results:
        end = row["end"] or ("", "")
        fields = (
            row["city"], *row["loc"], row["head"], *end, row["name"],
            ",".join(sorted(row["types"])), ",".join(sorted(row["sources"])),
        )
        points_lines.append("\t".join(map(str, fields)))
    points_bytes = ("\n".join(points_lines) + "\n").encode("utf-8")

    sources_lines = []
    for code, (city, dataset_id, name, _) in SOURCES.items():
        count = sum(code in row["sources"] for row in results)
        if count:
            url = f"https://data.gov.tw/dataset/{dataset_id}"
            fetched = existing_dates.get(url) if code in stale_codes else None
            sources_lines.append(
                f"{agency_name(code, city)}\t{name}\t{url}\t{fetched or args.snapshot_date}"
            )
    sources_bytes = ("\n".join(sources_lines) + "\n").encode("utf-8")

    manifest = write_manifest_and_outputs(args.output, points_bytes, sources_bytes, args.snapshot_date)
    city_counts = Counter(row["city"] for row in results)
    print("Total:", manifest["pointCount"], "cities:", manifest["cityCount"], dict(city_counts))

    if args.report:
        old_set = {(rec["city"], rec["name"], round(rec["loc"][0], 5), round(rec["loc"][1], 5)) for rec in existing_records}
        new_set = {(rec["city"], rec["name"], round(rec["loc"][0], 5), round(rec["loc"][1], 5)) for rec in results}
        added = len(new_set - old_set) if existing_records else 0
        removed = len(old_set - new_set) if existing_records else 0
        lines = [
            f"## 科技執法開放資料定期更新報告（{args.snapshot_date.isoformat()}）",
            "",
            f"- **成功更新來源**：{sources_ok} / {len(SOURCES)}" + (f"（沿用舊資料：{retained}）" if retained else ""),
            f"- **總筆數**：{manifest['pointCount']} 筆（涵蓋 {manifest['cityCount']} 縣市、{manifest['sourceCount']} 組資料集）",
            f"- **與上一版差異**：新增 `+{added}` 筆、移除 `-{removed}` 筆",
            f"- **points.tsv SHA-256**：`{manifest['pointsSha256']}`",
            f"- **sources.tsv SHA-256**：`{manifest['sourcesSha256']}`",
            "",
            "### 各縣市筆數",
            "",
            "| 縣市 | 筆數 |",
            "|---|---:|",
        ]
        for city_name, cnt in city_counts.items():
            lines.append(f"| {city_name} | {cnt} |")
        if warnings:
            lines.extend(["", "### 巡檢提醒與換號偵測", ""])
            for w in warnings:
                lines.append(f"- ⚠️ {w}")
        args.report.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
