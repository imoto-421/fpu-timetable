"""福井県立大学 学年暦（時間割PDFの最終ページ）→ calendar.json 変換スクリプト（試作 v0.1）

使い方:
    python tools/calendar_convert.py 時間割.pdf --page 13 --year 2026 --out data/calendar.json

学年暦は 1日ごとに「月⑤」（＝月曜の時間割の5回目）のように書かれている。
これを読んで「その日は何曜日の時間割か」を全授業日について書き出す。
曜日と時間割の曜日が違う日が振替日になる。
"""
import argparse
import datetime as dt
import json
import re
import unicodedata

import pdfplumber

WD = "日月火水木金土"
WD_ID = {"月": "mon", "火": "tue", "水": "wed", "木": "thu", "金": "fri"}
CIRCLED = {chr(0x2460 + i): i + 1 for i in range(20)}  # ①〜⑳
LABEL_RE = re.compile(r"([月火水木金])([①-⑳])")
EVENT_WORDS = ["授業開始", "補講日", "期末試験", "予備日", "再試験", "冬季休業", "夏季休業", "春季休業",
               "入学式", "健康診断", "オリエン", "履修登録期限", "履修登録確認期限", "大学祭",
               "学位授与式", "共通テスト", "休講", "入試準備", "オープン"]
HOLIDAYS = ["昭和の日", "憲法記念日", "みどりの日", "こどもの日", "振替休日", "海の日", "山の日", "敬老の日",
            "国民の休日", "秋分の日", "スポーツの日", "文化の日", "勤労感謝の日", "元日", "成人の日",
            "建国記念の日", "天皇誕生日", "春分の日"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("--page", type=int, default=13)
    ap.add_argument("--year", type=int, default=2026, help="年度（4月の年）")
    ap.add_argument("--out", default="data/calendar.json")
    ap.add_argument("--check", default="tools/calendar_check.txt")
    a = ap.parse_args()
    problems = []
    page = pdfplumber.open(a.pdf).pages[a.page - 1]
    words = page.extract_words(x_tolerance=1.5, y_tolerance=2)

    # 月の見出し（令和８年4月 など）から 12 個のブロックを作る
    heads = []
    for w in words:
        m = re.match(r"令和[０-９0-9]+年([０-９0-9]+)月$", w["text"])
        if m:
            mon = int(unicodedata.normalize("NFKC", m.group(1)))
            year = a.year if mon >= 4 else a.year + 1
            heads.append({"x0": w["x0"], "top": w["top"], "month": mon, "year": year})
    heads.sort(key=lambda h: (h["top"], h["x0"]))
    rows_top = sorted(set(round(h["top"]) for h in heads))
    for h in heads:
        same_row = sorted([x for x in heads if round(x["top"]) == round(h["top"])], key=lambda x: x["x0"])
        i = same_row.index(h)
        h["x1"] = same_row[i + 1]["x0"] if i + 1 < len(same_row) else page.width
        r = rows_top.index(round(h["top"]))
        h["bottom"] = rows_top[r + 1] if r + 1 < len(rows_top) else page.height

    def block_of(w):
        cx = (w["x0"] + w["x1"]) / 2
        for h in heads:
            if h["x0"] - 15 <= cx < h["x1"] - 15 and h["top"] < w["top"] < h["bottom"]:
                return h
        return None

    # 曜日見出しの x 位置
    for h in heads:
        hdr = [w for w in words if w["text"] in WD and len(w["text"]) == 1 and block_of(w) is h
               and w["top"] - h["top"] < 25]
        hdr.sort(key=lambda w: w["x0"])
        h["cols"] = [(w["x0"] + w["x1"]) / 2 for w in hdr]
        if len(h["cols"]) != 7:
            problems.append(f"{h['year']}-{h['month']}: 曜日の見出しが7つ見つからない ({len(h['cols'])})")

    def col_of(h, x):
        return min(range(7), key=lambda i: abs(h["cols"][i] - x))

    # 表のマスは日付の数字に右寄せでそろっているので、文字の右端で列を決める
    def col_of_word(h, w):
        return col_of(h, w["x1"] - 16)

    # 日付の数字。曜日の列と実際のカレンダーが合うものだけ使う
    days = {}  # (h index, col) -> [(top, date)]
    for w in words:
        if not re.fullmatch(r"\d{1,2}", w["text"]):
            continue
        h = block_of(w)
        if not h or len(h["cols"]) != 7:
            continue
        d = int(w["text"])
        try:
            date = dt.date(h["year"], h["month"], d)
        except ValueError:
            continue
        c = col_of_word(h, w)
        if (date.weekday() + 1) % 7 != c:
            continue
        days.setdefault((heads.index(h), c), []).append((w["top"], date))

    def date_above(w):
        h = block_of(w)
        if not h or len(h["cols"]) != 7:
            return None
        c = col_of_word(h, w)
        cands = [(t, d) for t, d in days.get((heads.index(h), c), []) if t <= w["top"] + 2]
        return max(cands)[1] if cands else None

    class_days, events = {}, {}
    for w in words:
        text = w["text"]
        for m in LABEL_RE.finditer(text):
            date = date_above(w)
            if not date:
                problems.append(f"授業日の印 '{m.group(0)}' の日付が分からない (x={w['x0']:.0f}, y={w['top']:.0f})")
                continue
            if date in class_days:
                problems.append(f"{date}: 授業日の印が2つ ({class_days[date]['label']} と {m.group(0)})")
            class_days[date] = {"label": m.group(0), "as": WD_ID[m.group(1)], "n": CIRCLED[m.group(2)]}
        for ev in EVENT_WORDS + HOLIDAYS:
            if ev in text:
                date = date_above(w)
                if date:
                    events.setdefault(date, [])
                    if text not in events[date]:
                        events[date].append(text)
                break

    # 書き出し
    out_days = []
    for date in sorted(set(class_days) | set(events)):
        item = {"date": date.isoformat(), "weekday": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"][date.weekday()]}
        cd = class_days.get(date)
        if cd:
            item["classAs"] = cd["as"]
            item["n"] = cd["n"]
            if cd["as"] != item["weekday"]:
                item["swap"] = True
        ev = events.get(date, [])
        if ev:
            item["labels"] = ev
            if any(x in HOLIDAYS for x in ev) and not cd:
                item["holiday"] = True
            for x in ev:
                if "PM" in x and "休講" in x:
                    # 「PM永平寺休講」「PM小浜休講」：そのキャンパスだけ午後（3〜5限）休講
                    camp = {"永平寺": "eiheiji", "小浜": "obama", "あわら": "awara", "かつみ": "katsumi", "勝山": "katsuyama"}
                    item.setdefault("pmOff", []).extend(v for k, v in camp.items() if k in x)
                if "PM" in x and "遠隔" in x:
                    item["pmRemote"] = True
        out_days.append(item)

    # 前期・後期の範囲（授業日の最初と最後）
    zen = [d for d in class_days if d.month >= 4 and d.month <= 9]
    kou = [d for d in class_days if d.month >= 10 or d.month <= 3]
    terms = []
    if zen:
        terms.append({"id": f"{a.year}-zenki", "name": "前期", "firstClass": min(zen).isoformat(), "lastClass": max(zen).isoformat()})
    if kou:
        terms.append({"id": f"{a.year}-kouki", "name": "後期", "firstClass": min(kou).isoformat(), "lastClass": max(kou).isoformat()})

    # 確認：各学期・各曜日の回数（15回のはず）
    for t in terms:
        rng = [d for d in class_days if t["firstClass"] <= d.isoformat() <= t["lastClass"]]
        for k in WD_ID.values():
            ns = sorted(class_days[d]["n"] for d in rng if class_days[d]["as"] == k)
            if ns != list(range(1, len(ns) + 1)) or len(ns) != 15:
                problems.append(f"{t['name']} {k}: 回数が1〜15に並ばない {ns}")

    data = {"year": a.year, "source": f"{a.pdf} p{a.page}", "terms": terms, "days": out_days}
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    with open(a.check, "w", encoding="utf-8") as f:
        f.write("\n".join(problems) + "\n")
    swaps = [d for d in out_days if d.get("swap")]
    print(f"授業日 {len(class_days)} 日（振替 {len(swaps)} 日）→ {a.out}／要確認 {len(problems)} 件 → {a.check}")


if __name__ == "__main__":
    main()
