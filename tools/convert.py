"""福井県立大学 時間割PDF → courses.json 変換スクリプト（試作 v0.1）

使い方:
    python tools/convert.py 時間割.pdf --term 2026-kouki --out data/courses.json

対象: 永平寺キャンパスの曜日別ページ（月〜金）＋集中講義ページ。
読めなかった行は tools/check.txt に書き出す。
"""
import argparse
import hashlib
import json
import re
import sys
import unicodedata
from collections import Counter

import pdfplumber

DAYS = {"月": "mon", "火": "tue", "水": "wed", "木": "thu", "金": "fri"}

# 配当欄の学科記号（凡例より）
DEPT = {
    "E": ("keizai", "senmon"), "e": ("keizai", "kanren"),
    "B": ("keiei", "senmon"), "b": ("keiei", "kanren"),
    "S": ("seibutsu", "senmon"), "A": ("souzou", "senmon"),
    "M": ("kaiyo", "senmon"), "F": ("zoyo", "senmon"),
    "N": ("kango", "senmon"), "W": ("fukushi", "senmon"),
    "D": ("kyoryu", "senmon"), "R": ("chiiki", "senmon"),
}
REQ = {"★": "hisshu", "●": "sentaku_hisshu"}

ROMAN_UNI = {"ⅰ": 1, "ⅱ": 2, "ⅲ": 3, "ⅳ": 4, "Ⅰ": 1, "Ⅱ": 2, "Ⅲ": 3, "Ⅳ": 4}
PAIR_FIRST = ("🌓", "\ue031", "◐")
PAIR_SECOND = ("🌗", "\ue032", "◑")


def nfkc(s):
    return unicodedata.normalize("NFKC", s)


def parse_haito(raw):
    """'ⅰＥ★Ｂ●' -> (grades=[1], targets=[...]). 解釈できなければ None。"""
    s = raw.strip()
    if not s:
        return [], []
    tokens = []  # ('g', n) / ('range',) / letters
    i = 0
    s2 = ""
    for ch in s:
        if ch in ROMAN_UNI:
            s2 += f"<{ROMAN_UNI[ch]}>"
        else:
            s2 += nfkc(ch)
    s2 = s2.replace(" ", "").replace("・", "")
    grades = []
    rng = False
    targets = []
    while i < len(s2):
        m = re.match(r"<(\d)>", s2[i:])
        if m:
            g = int(m.group(1))
            if rng and grades:
                grades += list(range(grades[-1] + 1, g + 1))
                rng = False
            else:
                grades.append(g)
            i += len(m.group(0))
            continue
        m = re.match(r"(iv|iii|ii|i)", s2[i:])
        if m and not targets:
            g = {"i": 1, "ii": 2, "iii": 3, "iv": 4}[m.group(1)]
            if rng and grades:
                grades += list(range(grades[-1] + 1, g + 1))
                rng = False
            else:
                grades.append(g)
            i += len(m.group(1))
            continue
        if s2[i] in "〜~":
            rng = True
            i += 1
            continue
        if s2[i] in DEPT:
            dept, kind = DEPT[s2[i]]
            req = None
            if i + 1 < len(s2) and s2[i + 1] in REQ:
                req = REQ[s2[i + 1]]
                i += 1
            targets.append({"dept": dept, "kind": kind, "req": req})
            i += 1
            continue
        return None
    if not grades:
        return None
    return sorted(set(grades)), targets


def clean_name(raw):
    """科目名から記号を外し、属性を取り出す。"""
    flags = {}
    s = raw
    if any(m in s for m in PAIR_FIRST):
        flags["pair"] = 1
    if any(m in s for m in PAIR_SECOND):
        flags["pair"] = 2
    for m in PAIR_FIRST + PAIR_SECOND:
        s = s.replace(m, "")
    # ローマ数字（Ⅱなど）と丸数字（③など）は見た目どおり残す。ほかは全角英数字を半角に
    keep = set("ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ①②③④⑤⑥⑦⑧⑨⑩")
    n = "".join(ch if ch in keep else nfkc(ch) for ch in s)
    if re.search(r"【遠隔H】", n, re.I):
        flags["mode"] = "hyflex"
    elif "【遠隔】" in n:
        flags["mode"] = "enkaku"
    n = re.sub(r"【遠隔H?】", "", n, flags=re.I)
    if "⑮" in s:
        flags["half"] = True
    n = n.replace("15", "") if "⑮" in s else n
    if "(通年)" in n:
        flags["tsunen"] = True
    if "(隔)" in n:
        flags["biweekly"] = True
    if "(TV)" in n:
        flags["tv"] = True
    n = re.sub(r"\((通年|隔|TV)\)", "", n)
    period_note = re.search(r"\((~?\d+/\d+~?)\)", n)
    if period_note:
        flags["dates"] = period_note.group(1)
        n = n.replace(period_note.group(0), "")
    if "【不定期開講】" in n:
        flags["irregular"] = True
        n = n.replace("【不定期開講】", "")
    n = re.sub(r"[\ue000-\uf8ff◐◑]", "", n)
    n = re.sub(r"\s+", " ", n).strip()
    return n, flags


def lines_in(page, bbox):
    """セル内の文字を行ごとにまとめる -> [(y中心, text)]"""
    if bbox is None:
        return []
    x0, top, x1, bottom = bbox
    crop = page.crop((x0 + 0.5, top + 0.5, x1 - 0.5, bottom - 0.5))
    words = crop.extract_words(keep_blank_chars=True, x_tolerance=2, y_tolerance=2)
    rows = []
    for w in sorted(words, key=lambda w: (round(w["top"]), w["x0"])):
        yc = (w["top"] + w["bottom"]) / 2
        for r in rows:
            if abs(r[0] - yc) < 3:
                r[1].append(w)
                break
        else:
            rows.append([yc, [w]])
    out = []
    for yc, ws in sorted(rows, key=lambda r: r[0]):
        text = " ".join(w["text"] for w in sorted(ws, key=lambda w: w["x0"])).strip()
        if text:
            out.append((yc, text))
    return out


def nearest(anchors, y):
    return min(range(len(anchors)), key=lambda k: abs(anchors[k] - y))


CAT = {"一般教育科目": "ippan", "専門教育科目": "senmon", "教職": "kyoshoku"}


NOTE_RE = re.compile(r"^[※(（]|年度以前|履修不可|限連|提示|日程|年次生|それ以外|授業日|初回|連続|^[0-9０-９]+[/／]")


def is_note(t):
    return bool(NOTE_RE.search(nfkc(t).strip()))


def strip_lines(page, x0, x1, y0, y1, exclude):
    out = []
    for y, tx in lines_in(page, (x0, y0, x1, y1)):
        if any(b[1] <= y <= b[3] and b[0] <= (x0 + x1) / 2 <= b[2] for b in exclude):
            continue
        out.append((y, tx))
    return out


def join_teacher(parts):
    out, prev_y = "", None
    for y, p in parts:
        last = out.split("・")[-1] if out else ""
        if not out:
            out = p
        elif len(p) <= 1 or (len(last) == 1 and prev_y is not None and y - prev_y < 12):
            out += p  # 「藤野真・畠」＋「中」、「佐藤晋・吉」＋「川・西辻」
        else:
            out += "・" + p
        prev_y = y
    return out


def parse_week_pages(pdf, pages, problems):
    courses = []
    for pno in pages:
        page = pdf.pages[pno - 1]
        tables = page.find_tables()
        if not tables:
            problems.append(f"p{pno}: 表が見つからない")
            continue
        t = tables[0]
        # 列の左端＝その列から始まるセルの左端の最小値。右端＝次の列の左端
        n = len(t.rows[0].cells)
        lefts = [min(r.cells[k][0] for r in t.rows if r.cells[k] is not None) for k in range(n)]
        rights = lefts[1:] + [t.bbox[2]]
        cols = []  # period -> [(x0,x1) x4]
        for p in range(5):
            cols.append([(lefts[k], rights[k]) for k in range(2 + p * 4, 6 + p * 4)])
        days, blocks, exclude, aossa_cells = [], [], [], []
        for row in t.rows[2:]:
            c = row.cells
            if c[0]:
                tx = (page.crop(c[0]).extract_text() or "").replace("\n", "")
                for k, v in DAYS.items():
                    if tx.startswith(k):
                        days.append((c[0][1], c[0][3], v))
            if c[1]:
                tx = (page.crop(c[1]).extract_text() or "").replace("\n", "")
                if tx:
                    blocks.append((c[1][1], c[1][3], CAT.get(tx, tx)))
            for k in range(2, len(c)):
                if c[k] is None:
                    continue
                text = page.crop(c[k]).extract_text() or ""
                if re.search(r"アオッサ|拠点|^\s*[0-9０-９]+[：:][0-9０-９]+[～~]", text):
                    # アオッサ開講科目・地（知）の拠点科目：横に結合したセルが3行で1組
                    exclude.append(c[k])
                    aossa_cells.append((c[k], text.strip()))
        groups = []
        for b, text in sorted(set(aossa_cells), key=lambda a: (round(a[0][0]), a[0][1])):
            if groups and abs(groups[-1][-1][0][0] - b[0]) < 2 and 0 <= b[1] - groups[-1][-1][0][3] < 8 and "アオッサ" not in text:
                groups[-1].append((b, text))
            else:
                groups.append([(b, text)])
        for g in groups:
            yc = (g[0][0][1] + g[0][0][3]) / 2
            d = next((v for a, b, v in days if a <= yc <= b), None)
            courses.append({"_aossa_text": "\n".join(t for _, t in g), "day": d, "period": None, "page": pno})
        for y0, y1, cat in blocks:
            yc = (y0 + y1) / 2
            day = next((v for a, b, v in days if a <= yc <= b), None)
            for p in range(5):
                (hx, nx, tx_, rx) = cols[p]
                H = strip_lines(page, *hx, y0, y1, exclude)
                N = strip_lines(page, *nx, y0, y1, exclude)
                T = strip_lines(page, *tx_, y0, y1, exclude)
                R = strip_lines(page, *rx, y0, y1, exclude)
                if not (H or N):
                    continue
                where = f"p{pno} {day} {p+1}限"
                # 1) 科目名の行を「授業」と「注記」に分ける
                course_lines, note_lines = [], []
                prev_note_y = None
                for y, t_ in N:
                    if is_note(t_) or (prev_note_y is not None and y - prev_note_y < 13 and not H_at(H, y)):
                        note_lines.append((y, t_))
                        prev_note_y = y
                    else:
                        course_lines.append((y, t_))
                        prev_note_y = None
                # 2) 授業の行を配当の行に結びつける（近い行は折り返しとしてつなぐ）
                entries = []
                for y, t_ in course_lines:
                    if entries and y - entries[-1]["ys"][-1] < 13 and not H_at(H, y) and (not H_at(H, entries[-1]["ys"][-1]) or is_fragment(t_)):
                        entries[-1]["ys"].append(y)
                        entries[-1]["name"] += t_
                        continue
                    entries.append({"ys": [y], "name": t_, "haito": None, "notes": [], "T": [], "R": []})
                for e in entries:
                    ey = sum(e["ys"]) / len(e["ys"])
                    if H:
                        hy, ht = min(H, key=lambda h: abs(h[0] - ey))
                        if abs(hy - ey) < 14:
                            e["haito"] = ht
                    e["y"] = ey
                for hy, ht in H:
                    if not entries or min(abs(e["y"] - hy) for e in entries) >= 14:
                        problems.append(f"{where}: 科目名が見つからない配当 '{ht}'")
                if not entries:
                    continue
                for e in entries:
                    if e["haito"] is None:
                        e["haito"] = ""
                # 3) 注記は上にある授業へ
                for y, t_ in note_lines:
                    above = [e for e in entries if e["ys"][0] <= y + 4]
                    tgt = above[-1] if above else entries[0]
                    tgt["notes"].append(t_)
                # 4) 教員・教室は一番近い授業へ
                for key, ls in (("T", T), ("R", R)):
                    for y, t_ in ls:
                        if key == "R" and not ROOM_RE.search(nfkc(t_)):
                            e = min(entries, key=lambda e: abs(e["y"] - y))
                            e["notes"].append(t_)
                            continue
                        if key == "T" and is_note(t_):
                            e = min(entries, key=lambda e: abs(e["y"] - y))
                            e["notes"].append(t_)
                            continue
                        e = min(entries, key=lambda e: abs(e["y"] - y))
                        if abs(e["y"] - y) > 26:
                            problems.append(f"{where}: 離れた{'教員' if key == 'T' else '教室'} '{t_}'")
                        e[key].append((y, t_))
                for e in entries:
                    parsed = parse_haito(e["haito"])
                    if parsed is None:
                        problems.append(f"{where}: 配当が読めない '{e['haito']}' ({e['name']})")
                        parsed = ([], [])
                    name, flags = clean_name(e["name"])
                    room = nfkc(" ".join(t_ for _, t_ in sorted(e["R"]))).strip()
                    if room.startswith("(") and room.endswith(")"):
                        room = room[1:-1]
                        flags.setdefault("mode", "enkaku")
                    if len(e["R"]) > 1 and "pair" not in flags:
                        problems.append(f"{where}: 教室が複数 '{room}' ({name})")
                    courses.append({
                        "day": day, "period": p + 1, "page": pno,
                        "haito": e["haito"], "grades": parsed[0], "targets": parsed[1],
                        "category": cat, "name": name, "flags": flags,
                        "teacher": nfkc(join_teacher(sorted(e["T"]))),
                        "room": room, "note": nfkc(" ".join(e["notes"])),
                    })
    return courses


ROOM_RE = re.compile(r"^\(?[LEBNKA][0-9]|実験室|体育館|情報|講|^\(?[0-9]F")


def H_at(H, y):
    return any(abs(hy - y) < 4 for hy, _ in H)


def is_fragment(t):
    n = nfkc(t).strip()
    return len(n) <= 3 or n[0] in ")】]"


def parse_aossa(item):
    lines = [l.strip() for l in item["_aossa_text"].split("\n") if l.strip()]
    title = next((l for l in lines if "拠点" in l), lines[-1])
    time = next((l for l in lines if re.search(r"\d+[：:]\d+", l)), "")
    grade = re.search(r"（([ⅰⅱⅲⅳ])）", lines[0])
    g = [ROMAN_UNI[grade.group(1)]] if grade else []
    period = None
    m = re.search(r"(\d+)[：:](\d+)", nfkc(time))
    if m:
        start = int(m.group(1)) * 60 + int(m.group(2))
        # 大学の時限のうち、開始時刻が一番近いもの
        starts = [540, 640, 780, 880, 980]
        period = min(range(5), key=lambda i: abs(starts[i] - start)) + 1
    return {
        "day": item["day"], "period": period, "page": item["page"],
        "haito": "", "grades": g, "targets": [], "category": "aossa",
        "name": nfkc(title), "flags": {}, "teacher": "", "room": "",
        "note": nfkc(time),
    }


def parse_intensive(pdf, pno, problems):
    """集中講義ページ（永平寺キャンパス開講の表）"""
    page = pdf.pages[pno - 1]
    out = []
    t = page.find_tables()[0]
    cat = None
    for row in t.extract()[1:]:
        row = [(c or "").strip() for c in row]
        if row[0]:
            c = row[0].replace("\n", "")
            cat = "ippan" if "一般" in c else ("kyoshoku" if "教職" in c else "senmon")
        haito, name = row[1], row[2]
        if not name:
            continue
        parsed = parse_haito(haito)
        if parsed is None:
            problems.append(f"p{pno} 集中: 配当が読めない '{haito}' ({name})")
            parsed = ([], [])
        nm, flags = clean_name(name.replace("\n", " "))
        out.append({
            "day": None, "period": None, "page": pno, "haito": haito,
            "grades": parsed[0], "targets": parsed[1], "category": cat,
            "name": nm, "flags": flags, "teacher": nfkc(row[3].replace("\n", "・")),
            "room": nfkc(row[4].replace("\n", " ")) if len(row) > 4 else "",
            "note": nfkc(row[5].replace("\n", " ")) if len(row) > 5 else "",
            "intensive": True,
        })
    return out


def fill_haito(raw, problems):
    """配当が空の授業は、同じ日の同じ授業（名前・教員が同じ）から配当を写す"""
    for c in raw:
        if c.get("haito") or c.get("category") == "aossa" or c.get("intensive"):
            continue
        twin = next((o for o in raw if o is not c and o.get("haito") and o["name"] == c["name"]
                     and o["teacher"] == c["teacher"] and o["day"] == c["day"]), None)
        if twin:
            c["haito"], c["grades"], c["targets"] = twin["haito"], twin["grades"], twin["targets"]
        else:
            problems.append(f"p{c['page']} {c['day']} {c['period']}限: 配当が空のまま ({c['name']})")


def build(raw, term, campus):
    """同じ授業のコマをまとめて、アプリ用の形にする"""
    def key(c):
        return (c["name"], c["teacher"], c["haito"], c["room"])
    merged = {}
    order = []
    for c in raw:
        k = key(c)
        slot = {"day": c["day"], "period": c["period"]} if c["day"] else None
        pair = c["flags"].get("pair")
        # 🌓🌗が付いた授業だけ、別コマを1つの授業にまとめる（体育実技の2クラスなどを混ぜないため）
        if pair and k in merged:
            if slot and slot not in merged[k]["slots"]:
                merged[k]["slots"].append(slot)
            continue
        uid = k if pair else (k, c["day"], c["period"])
        if uid in merged:
            continue
        merged[uid] = {**c, "slots": [slot] if slot else []}
        order.append(uid)
    out = []
    used = Counter()
    for uid in order:
        c = merged[uid]
        f = c["flags"]
        base = f"{term}-" + (f"{c['slots'][0]['day']}{c['slots'][0]['period']}" if c["slots"] else "intensive")
        # 名前・教員・配当から作るので、PDFの並び順が変わっても同じ授業は同じIDになる
        h = hashlib.sha1(f"{c['name']}|{c['teacher']}|{c['haito']}".encode()).hexdigest()[:6]
        cid = f"{base}-{h}"
        if cid in used:
            cid += f"-{used[cid] + 1}"
        used[cid] += 1
        item = {
            "id": cid,
            "name": c["name"],
            "teacher": c["teacher"],
            "slots": sorted(c["slots"], key=lambda s: (list(DAYS.values()).index(s["day"]), s["period"])),
            "room": c["room"],
            "category": c["category"],
            "grades": c["grades"],
            "targets": c["targets"],
            "campus": campus,
            "mode": f.get("mode", "taimen"),
            "syllabusUrl": None,
            "note": c["note"],
            "source": {"page": c["page"], "haito": c["haito"]},
        }
        for k in ("half", "tsunen", "biweekly", "tv", "dates", "irregular"):
            if k in f:
                item[k] = f[k]
        if c.get("intensive"):
            item["intensive"] = True
        out.append(item)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("--term", default="2026-kouki")
    ap.add_argument("--out", default="data/courses.json")
    ap.add_argument("--check", default="tools/check.txt")
    ap.add_argument("--week-pages", default="2-6")
    ap.add_argument("--intensive-page", type=int, default=7)
    a = ap.parse_args()
    lo, hi = map(int, a.week_pages.split("-"))
    problems = []
    with pdfplumber.open(a.pdf) as pdf:
        raw = parse_week_pages(pdf, range(lo, hi + 1), problems)
        raw = [parse_aossa(c) if "_aossa_text" in c else c for c in raw]
        raw = [c for c in raw if c["category"] != "aossa" or ("拠点" in c["name"] and c["period"])]
        raw += parse_intensive(pdf, a.intensive_page, problems)
    fill_haito(raw, problems)
    courses = build(raw, a.term, "eiheiji")
    data = {"term": a.term, "campus": "eiheiji", "count": len(courses), "courses": courses}
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    with open(a.check, "w", encoding="utf-8") as f:
        f.write("\n".join(problems) + "\n")
    print(f"{len(courses)} 件 → {a.out}／要確認 {len(problems)} 件 → {a.check}")


if __name__ == "__main__":
    sys.exit(main())
