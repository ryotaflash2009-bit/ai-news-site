"""ニュースの正しさを確かめるための「下調べ」をするスクリプト(判断はしない)。

ファクトチェック用のエージェント(.claude/agents/news-fact-checker.md)が最初に実行する。
各タブで上位に表示される記事について、次の「証拠」を集めて factcheck/ フォルダに保存する。

  1. 裏付け: 同じ出来事を、ほかの取得先・掲載元が何か所報じているか(公式の発表があるか)
  2. 記事ページとの照合: リンク先のページに書かれているタイトル・公開日と、サイトに載せているタイトル・日付が合っているか
  3. リンク切れ: リンク先が開けるか

著作権のため、記事の本文は保存しない(タイトル・日付などの情報だけを読む)。
ネットにつなぐだけで、費用はかからない。サイトの内容や設定は変更しない。

使い方:  .venv\\Scripts\\python.exe tools\\factcheck.py            (全タブ、各15件)
         .venv\\Scripts\\python.exe tools\\factcheck.py grok --top 30
"""

import argparse
import difflib
import html
import json
import re
import sys
import unicodedata
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import app  # noqa: E402

OUT = ROOT / "factcheck"
PAGE_BYTES = 400_000  # 記事ページは先頭だけ読む(タイトル・日付の情報は先頭にある)
DATE_GAP_DAYS = 1.0   # これ以上ずれていたら「日付のずれ」として知らせる
JST = timezone(timedelta(hours=9))
TITLE_MATCH = 0.5     # タイトルの似ている度合いがこれ未満なら「タイトルが合わない」として知らせる


def outlet(item):
    """記事を報じた媒体名。Googleニュース経由なら、タイトル末尾の掲載元。"""
    if item["source"].startswith("Google"):
        m = re.search(r" - ([^-]+)$", item["title"])
        return m.group(1).strip() if m else "Googleニュース(掲載元不明)"
    return item["source"]


def normalize(text):
    text = unicodedata.normalize("NFKC", html.unescape(text or "")).lower()
    return re.sub(r"[\s\W_]+", "", text)


def bigrams(item, service):
    """似た報道を探すための、タイトルの2文字ずつの組(サービス名や「Google」などの共通語は除く)。"""
    core = service["match"].sub(" ", item["core"])
    core = re.sub(r"(?i)anthropic|openai|google|microsoft|xai|アンソロピック|オープンAI|グーグル|マイクロソフト", " ", core)
    text = normalize(core)
    return {text[i:i + 2] for i in range(len(text) - 1)}


def related(item, other, service):
    """言い回しが違っても、同じ出来事を報じていそうか(3日以内で、タイトルの中身が十分に重なる)。"""
    if abs((item["published"] - other["published"]).total_seconds()) > 3 * 86400:
        return False
    a, b = bigrams(item, service), bigrams(other, service)
    shared = a & b
    return len(shared) >= 4 and len(shared) / max(1, len(a | b)) >= 0.2


def meta(page, *names):
    for name in names:
        for pattern in (rf'<meta[^>]+(?:property|name|itemprop)=["\']{name}["\'][^>]*content=["\']([^"\']+)',
                        rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:property|name|itemprop)=["\']{name}["\']'):
            m = re.search(pattern, page, re.I)
            if m:
                return html.unescape(m.group(1)).strip()
    return None


def page_date(page):
    """記事ページに書かれている公開日時(なければ None)。"""
    found = meta(page, "article:published_time", "og:published_time", "datePublished", "pubdate",
                 "publishdate", "date", "dc.date", "sailthru.date")
    if not found:
        m = re.search(r'"datePublished"\s*:\s*"([^"]+)"', page)
        found = m.group(1) if m else None
    if not found:
        m = re.search(r'<time[^>]+datetime=["\']([^"\']+)', page, re.I)
        found = m.group(1) if m else None
    if not found:
        return None
    text = found.strip().replace("Z", "+00:00").replace("/", "-")
    for candidate in (text, text[:19], text[:10]):
        try:
            dt = datetime.fromisoformat(candidate)
        except ValueError:
            continue
        # 時差の書かれていない日時は、日本のサイトが多いので日本時間とみなす(判断はエージェントが行う)
        return dt if dt.tzinfo else dt.replace(tzinfo=JST)
    return None


def check_page(item):
    """リンク先のページを開き、タイトル・公開日を照合する。本文は保存しない。"""
    result = {"checked": False}
    if "news.google.com" in item["link"]:
        result["note"] = "Googleニュース経由のリンクのため、掲載元のページは自動では確認できない"
        return result
    req = urllib.request.Request(item["link"], headers={"User-Agent": app.USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=app.TIMEOUT_SECONDS) as res:
            raw = app.decompress(res.read(PAGE_BYTES))
            result["status"] = res.status
            result["final_url"] = res.geturl()
    except urllib.error.HTTPError as e:
        result.update(status=e.code, error=f"HTTP {e.code}")
        return result
    except Exception as e:  # 時間切れ・接続失敗など
        result["error"] = type(e).__name__
        return result
    page = raw.decode("utf-8", "replace")
    title = meta(page, "og:title", "twitter:title")
    if not title:
        m = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
        title = html.unescape(m.group(1)).strip() if m else None
    result["checked"] = True
    result["page_title"] = title
    if title:
        a, b = normalize(item["core"]), normalize(title)
        result["title_similarity"] = round(1.0 if a and a in b else difflib.SequenceMatcher(None, a, b).ratio(), 2)
    dt = page_date(page)
    if dt:
        result["page_date"] = dt.astimezone(timezone.utc).isoformat()
        result["date_gap_days"] = round(abs((item["published"] - dt).total_seconds()) / 86400, 1)
    return result


def collect(tab):
    """そのタブの全取得先から、まとめる前の記事を集める(裏付けを数えるため)。"""
    service = app.SERVICES[tab]
    raw, errors = [], []
    with ThreadPoolExecutor(max_workers=len(service["feeds"])) as pool:
        futures = [(pool.submit(app.fetch_feed, f, service), f) for f in service["feeds"]]
        for future, feed in futures:
            try:
                raw.extend(future.result()[0])
            except Exception as e:
                errors.append(f"{feed['name']}: {app.error_reason(e)}")
    shown, _ = app.dedupe(raw)
    shown.sort(key=lambda i: i["published"], reverse=True)
    return raw, shown[: app.MAX_ITEMS], errors


def examine(tab, top):
    raw, shown, errors = collect(tab)
    service = app.SERVICES[tab]
    official = {f["name"] for f in service["feeds"] if app.source_type(f) == "official"}
    targets = shown[:top]
    with ThreadPoolExecutor(max_workers=8) as pool:
        pages = list(pool.map(check_page, targets))
    # 同じ出来事を報じた記事を「話題」としてまとめる(確認は話題ごとに1回で済むように)
    parent = list(range(len(targets)))
    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, a in enumerate(targets):
        for j in range(i):
            if app.is_same_story(a, targets[j]) or related(a, targets[j], service):
                parent[root(i)] = root(j)
    event_ids, events = {}, []
    for i in range(len(targets)):
        event_ids.setdefault(root(i), len(event_ids) + 1)
        events.append(event_ids[root(i)])

    rows = []
    for rank, (item, page) in enumerate(zip(targets, pages), 1):
        same = [r for r in raw if app.normalize_url(r["link"]) == app.normalize_url(item["link"])
                or app.is_same_story(item, r) or related(item, r, service)]
        outlets = sorted({outlet(r) for r in same})
        flags = []
        if any(r["source"] in official for r in same):
            support = "公式の発表あり"
        elif len(outlets) >= 2:
            support = f"{len(outlets)}か所が報道"
        else:
            support = "1か所のみ"
            flags.append("裏付けが1か所のみ(英語の報道など、言葉が違うものは数えていない)")
        if page.get("error"):
            flags.append(f"リンク先を開けない({page['error']})")
        if page.get("title_similarity") is not None and page["title_similarity"] < TITLE_MATCH:
            flags.append("リンク先のタイトルが合わない")
        if page.get("date_gap_days") is not None and page["date_gap_days"] >= DATE_GAP_DAYS:
            flags.append(f"リンク先の日付と{page['date_gap_days']}日ずれている")
        rows.append({
            "rank": rank,
            "event": events[rank - 1],
            "title": item["title"],
            "link": item["link"],
            "listed_date": item["published"].isoformat(),
            "source": item["source"],
            "outlet": outlet(item),
            "outlet_site": item.get("site", ""),
            "support": support,
            "outlets": outlets,
            "related_titles": sorted({r["title"] for r in same if r["title"] != item["title"]})[:8],
            "page": page,
            "flags": flags,
        })
    return {"tab": tab, "label": app.SERVICES[tab]["label"], "feed_errors": errors, "items": rows}


def to_markdown(results, when):
    lines = [f"# ファクトチェック用の下調べ結果（{when}）", "",
             "自動で集めた証拠です。判断はエージェントが行います。「要確認」は、間違いという意味ではありません。", ""]
    for r in results:
        lines.append(f"## {r['label']}")
        if r["feed_errors"]:
            lines.append(f"- 取得失敗: {'、'.join(r['feed_errors'])}")
        lines += ["", "同じ「話題」の番号の記事は、同じ出来事を報じています(確認は話題ごとに1回で済みます)。", "",
                  "| # | 話題 | 日付(JST) | 掲載元 | 裏付け | 要確認 | タイトル |", "|---|---|---|---|---|---|---|"]
        for i in r["items"]:
            date = app.to_jst(datetime.fromisoformat(i["listed_date"]))[5:10]
            title = i["title"].replace("|", "｜")[:70]
            site = re.sub(r"^https?://(www\.)?", "", i["outlet_site"]).rstrip("/")
            outlet_name = f"{i['outlet']} ({site})" if site else i["outlet"]
            lines.append(f"| {i['rank']} | {i['event']} | {date} | {outlet_name} | {i['support']} | "
                         f"{'・'.join(i['flags']) or '—'} | [{title}]({i['link']}) |")
        lines.append("")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="ニュースの正しさを確かめる下調べ(判断はしない)")
    parser.add_argument("tabs", nargs="*", default=list(app.SERVICES), help="調べるタブ(省略時は全部)")
    parser.add_argument("--top", type=int, default=15, help="各タブの上位何件を調べるか")
    args = parser.parse_args()
    unknown = [t for t in args.tabs if t not in app.SERVICES]
    if unknown:
        parser.error(f"知らないタブ: {unknown}(使えるのは {list(app.SERVICES)})")

    when = app.to_jst(datetime.now(timezone.utc))
    results = [examine(tab, args.top) for tab in args.tabs]
    OUT.mkdir(exist_ok=True)
    (OUT / "evidence.json").write_text(json.dumps({"checked_at": when, "tabs": results}, ensure_ascii=False, indent=1),
                                       encoding="utf-8")
    (OUT / "evidence.md").write_text(to_markdown(results, when), encoding="utf-8")
    flagged = sum(1 for r in results for i in r["items"] if i["flags"])
    total = sum(len(r["items"]) for r in results)
    print(f"{total}件を調べ、{flagged}件に要確認の印を付けました → factcheck/evidence.md / evidence.json")


if __name__ == "__main__":
    main()
