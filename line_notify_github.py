"""Notify once when a new latest issue reaches GitHub Pages."""
import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from check_post import LIMIT, intent_link, weight

SITE = "https://doppelmican.github.io/zls-weekly/"
REPO = os.environ.get("GITHUB_REPOSITORY", "doppelmican/zls-weekly")
API = "https://api.github.com/repos/" + REPO


def latest_issue(page):
    match = re.search(r"window\.__DIGESTS__\s*=\s*(\[.*?\]);\s*\n", page, re.S)
    if not match:
        raise ValueError("Issue data missing")
    issues = json.loads(match.group(1).replace("<\\/", "</"))
    issues.sort(key=lambda d: str(d.get("rangeTo", "")), reverse=True)
    if not issues or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", issues[0].get("id", "")):
        raise ValueError("Invalid latest issue")
    return issues[0], len(issues)


def notification_text(page):
    issue, number = latest_issue(page)
    post = issue.get("xPost")
    if not isinstance(post, str) or not post.strip():
        raise ValueError("Latest issue has no published X post; notification not sent")
    post = post.strip()
    message = f"週刊ゾンサガ通信 第{number}号を公開しました\n{SITE}issue.html#{issue['id']}\n\n▼ X 投稿文\n{post}\n\n"
    if weight(post) > LIMIT:
        raise ValueError("Latest issue X post exceeds the X limit; notification not sent")
    message += "▼ X に投稿する（確認してポストを押してください）\n" + intent_link(post)
    if len(message.encode("utf-16-le")) // 2 > 5000:
        raise ValueError("LINE notification exceeds 5000 UTF-16 code units")
    return message


def github(path, method="GET", data=None):
    request = urllib.request.Request(API + path, method=method, data=None if data is None else json.dumps(data).encode(), headers={"Authorization": "Bearer " + os.environ["GH_TOKEN"], "Accept": "application/vnd.github+json", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)


def scheduled_issue_date(now):
    if now.weekday() == 4:
        return now.date().isoformat()
    if now.weekday() == 5 and now.hour < 12:
        return (now.date() - timedelta(days=1)).isoformat()
    return None


def now_jst():
    return datetime.now(ZoneInfo("Asia/Tokyo"))


def issue_matches(issue, issue_date):
    created_at = issue.get("createdAt")
    return bool(issue_date and issue["id"] == issue_date
                and isinstance(created_at, str) and created_at[:10] == issue_date)


def checkout_issue(sha):
    if not re.fullmatch(r"[a-f0-9]{40}", sha):
        raise ValueError("Invalid Git revision")
    page = subprocess.check_output(["git", "show", sha + ":issue.html"], encoding="utf-8")
    return latest_issue(page)[0]


def prepare():
    event = os.environ["EVENT_NAME"]
    now = now_jst()
    issue_date = scheduled_issue_date(now)
    if event == "workflow_dispatch":
        if not issue_date or os.environ.get("ISSUE_DATE") != issue_date:
            raise ValueError("Manual send requires the current Friday issue in its delivery window")
    elif event == "push":
        issue = checkout_issue(os.environ["GITHUB_SHA"])
        if not issue_matches(issue, issue_date):
            print("Push has no eligible Friday issue; no notification.")
            return
        if checkout_issue(os.environ["BEFORE_SHA"])["id"] >= issue["id"]:
            print(f"Push did not introduce issue {issue_date}; no notification.")
            return
    elif event != "schedule":
        raise ValueError("Unsupported event")
    if not issue_date:
        print("Outside Friday delivery window; no notification.")
        return

    earliest = datetime.fromisoformat(f"{issue_date}T20:05:00+09:00")
    while (seconds := (earliest - now_jst()).total_seconds()) > 0:
        print(f"Waiting for {issue_date} 20:05 JST ({seconds:.0f}s remaining).", flush=True)
        time.sleep(min(seconds, 300))
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print(f"issue_date={issue_date}", file=output)


def verify_publication(issue_date):
    for attempt in range(20):
        if scheduled_issue_date(now_jst()) != issue_date:
            return None
        try:
            head = github("/commits/main")["sha"]
            content = github("/contents/issue.html?ref=" + head)
            head_page = base64.b64decode(content["content"]).decode("utf-8")
            current = latest_issue(head_page)[0]
            if current["id"] > issue_date:
                return None
            if issue_matches(current, issue_date):
                request = urllib.request.Request(
                    SITE + f"issue.html?line={head}-{os.environ['GITHUB_RUN_ID']}-{attempt}",
                    headers={"Cache-Control": "no-cache"},
                )
                with urllib.request.urlopen(request, timeout=15) as response:
                    published = response.read().decode("utf-8")
                if latest_issue(published)[0] == current:
                    return notification_text(published), head
        except (urllib.error.URLError, TimeoutError):
            pass
        if attempt < 19:
            time.sleep(30)
    return None


def accepted_ref(issue_date):
    return "/git/ref/tags/line-notified-" + issue_date


def already_recorded(issue_date):
    try:
        github(accepted_ref(issue_date))
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return False
        raise
    return True


def record_acceptance(issue_date, sha):
    try:
        github("/git/refs", "POST", {"ref": "refs/tags/line-notified-" + issue_date, "sha": sha})
    except urllib.error.HTTPError as error:
        if error.code != 422 or not already_recorded(issue_date):
            raise


def send_issue(issue_date, message, sha):
    if already_recorded(issue_date):
        print(f"Issue {issue_date}: already recorded; no additional LINE request.")
        return
    data = json.dumps({"to": os.environ["LINE_RECIPIENT_ID"], "messages": [{"type": "text", "text": message}]}, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request("https://api.line.me/v2/bot/message/push", data=data, method="POST", headers={
        "Authorization": "Bearer " + os.environ["LINE_ACCESS_TOKEN"], "Content-Type": "application/json",
        "X-Line-Retry-Key": str(uuid.uuid5(uuid.NAMESPACE_URL, SITE + issue_date)),
    })
    for attempt in range(3):
        # Every delivery path ends before Saturday noon, within LINE's 24-hour retry window.
        if scheduled_issue_date(now_jst()) != issue_date or now_jst() < datetime.fromisoformat(f"{issue_date}T20:05:00+09:00"):
            print(f"Issue {issue_date}: outside the send window; no additional LINE request.")
            return
        try:
            with urllib.request.urlopen(request, timeout=20):
                print(f"Issue {issue_date}: LINE accepted the notification at {now_jst().isoformat(timespec='seconds')}.", flush=True)
        except urllib.error.HTTPError as error:
            if error.code == 409 and error.headers.get("x-line-accepted-request-id"):
                print(f"Issue {issue_date}: LINE confirmed prior acceptance (HTTP 409).", flush=True)
            elif error.code >= 500 and attempt < 2:
                time.sleep(10 * (attempt + 1))
                continue
            else:
                raise RuntimeError(f"Issue {issue_date}: LINE returned HTTP {error.code}") from None
        except (urllib.error.URLError, TimeoutError):
            if attempt == 2:
                raise RuntimeError(f"Issue {issue_date}: LINE acceptance could not be confirmed after retries") from None
            time.sleep(10 * (attempt + 1))
            continue
        record_acceptance(issue_date, sha)
        return


def main():
    issue_date = os.environ["ISSUE_DATE"]
    if not issue_date or scheduled_issue_date(now_jst()) != issue_date:
        raise ValueError("No eligible Friday issue in the delivery window")
    if already_recorded(issue_date):
        print(f"Issue {issue_date}: already recorded; no additional LINE request.")
        return
    publication = verify_publication(issue_date)
    if publication is None:
        print(f"Issue {issue_date}: could not confirm the issue and X post on GitHub Pages; no notification.")
        return
    if not os.environ.get("LINE_ACCESS_TOKEN") or not os.environ.get("LINE_RECIPIENT_ID"):
        raise ValueError("LINE secrets are missing")
    message, sha = publication
    send_issue(issue_date, message, sha)


if __name__ == "__main__":
    if sys.argv[1:] == ["--prepare"]:
        prepare()
    elif not sys.argv[1:]:
        main()
    else:
        raise SystemExit("Unexpected arguments")
