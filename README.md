# AI News Hub

主要なAIサービス（Claude / ChatGPT / Gemini / Grok / DeepSeek / Copilot）の最新ニュースを、サービスごとのタブで見られるまとめサイトです。

各ニュースは、各配信元がRSSや公式のニュース一覧ページで公開している情報から、タイトル・短い抜粋（140字以内）・元記事へのリンクのみを掲載しています。記事の権利は各配信元に帰属します。

## しくみ

- `app.py` … 取得先の設定（`SERVICES`）、ニュースの取得、ページ表示。手元で動かすローカルサーバーも兼ねる
- `build.py` … 全タブ分のニュースを取得し、`dist/` に静的なHTMLとして保存する（GitHub Pages 版・Vercel 版とも同じ。見られたときに計算しないので、Vercel の無料枠の計算時間を使わない）
- `.github/workflows/publish.yml` … GitHub Actions が約30分ごとに（公開後に次の実行を自分で予約する。GitHub の定期実行は混雑で数時間あくため、予約が途切れたときの再開役）テストと `build.py` を実行し、GitHub Pages に公開する
- `tests/` … 正確さのルール（新しい順・重複・関連性・取得失敗の表示など）の自動テスト。公開の前に毎回実行し、失敗したら公開しない

## テストを手元で実行する

- `.venv\Scripts\python.exe -m unittest discover -s tests -v`

## 手元で動かす

- `start.bat` をダブルクリック → ブラウザで http://127.0.0.1:5000 を開く

## ニュースが正しいかを確かめる（ファクトチェック）

- `.claude/agents/news-fact-checker.md` … ファクトチェック用のエージェント。Claude Code をこのフォルダで開き、「news-fact-checker でニュースが正しいか確認して、結果を factcheck/report.md に保存して」と頼むと動く
  - 記事ごとに「✅ 確認できた / ⚠️ 注意 / ❌ 問題あり / ❓ 判断できず」を判定し、`factcheck/report.md` に理由と出典を書く
  - サイトのコードや設定は変更しない（直したほうがよい点は「改善の提案」として書くだけ）
  - 記事の本文は転載しない
  - Claude Code の中で動くので、ほかに料金はかからない
- `tools/factcheck.py` … エージェントが最初に実行する下調べ。各タブの上位の記事について、次のことを自動で調べて `factcheck/evidence.md` に書き出す（判断はしない）
  - ほかの媒体の裏付けがあるか、公式の発表があるか
  - リンク先のタイトル・公開日と合っているか
  - リンク切れしていないか
  - 単体でも実行できる: `.venv\Scripts\python.exe tools\factcheck.py`（タブと件数の指定は `grok --top 30` のように付ける）
- `factcheck/` の中身は手元だけで使う結果なので、GitHub には上げない
