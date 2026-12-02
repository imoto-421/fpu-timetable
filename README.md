# FPU時間割（非公式）

福井県立大学の学生向けの、時間割・学年暦・To Do・自分の予定をまとめて見るWebアプリです。
大学が公開している時間割PDF・学年暦から作っています。**大学の公式アプリではありません。**
個人情報はサーバーに送りません（登録した授業・To Do・予定は各自のスマホの中だけに保存）。

## フォルダの中身

| ファイル | 役割 |
| --- | --- |
| `index.html` | アプリ本体 |
| `data/courses.json` | 授業の一覧（時間割PDFから変換） |
| `data/calendar.json` | 学年暦（授業日・振替日・休日） |
| `data/periods.json` | 1〜5限の時刻 |
| `manifest.webmanifest`・`sw.js`・`icons/` | ホーム画面に追加してアプリとして使うためのもの |
| `tools/` | PDF→JSONの変換スクリプト（アプリは使わない） |

## GitHub Pagesで公開する手順

1. GitHubで新しいリポジトリを作る（名前：`fpu-timetable`、**Public**）
2. リポジトリの画面で「Add file」→「Upload files」を押し、このフォルダの**中身全部**（`index.html` や `data` フォルダなど）をドラッグして「Commit changes」
3. 「Settings」→ 左の「Pages」→「Branch」を `main`・`/(root)` にして「Save」
4. 数分待つと `https://（GitHubのユーザー名）.github.io/fpu-timetable/` で開ける
5. スマホで開いて、iPhoneは共有ボタン→「ホーム画面に追加」、Androidはメニュー→「ホーム画面に追加」

## 新しい時間割PDFが出たとき

```
pip install pdfplumber
python tools/convert.py 時間割.pdf --term 2027-zenki --out data/courses.json
python tools/calendar_convert.py 時間割.pdf --page 13 --year 2027 --out data/calendar.json
```

- `--term` は「年度-zenki」か「年度-kouki」。`--page` は学年暦が載っているページ番号
- `tools/check.txt`・`tools/calendar_check.txt` に読めなかった所が出るので、そこだけ手で直す
- 直したら `data/` の3ファイルをGitHubに上げ直し、`sw.js` の `VERSION` の数字を1つ上げる
