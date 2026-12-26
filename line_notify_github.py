"""Notify once when a new latest issue reaches GitHub Pages."""
import json
import os
import re
import subprocess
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


def latest_details(page):
    issue, number = latest_issue(page)
    return issue["id"], number, issue.get("createdAt", "")


def notification_text(page, test=False):
    issue, number = latest_issue(page)
    post = issue.get("xPost")
    if not isinstance(post, str) or not post.strip():
        raise ValueError("Latest issue has no published X post; notification not sent")
    post = post.strip()
    message = f"{'【テスト】' if test else ''}週刊ゾンサガ通信 第{number}号を公開しました\n{SITE}issue.html#{issue['id']}\n\n▼ X 投稿文\n{post}\n\n"
    if weight(post) <= LIMIT:
        message += "▼ X に投稿する（確認してポストを押してください）\n" + intent_link(post)
    else:
        message += f"※ Xの文字数上限を超えているため、投稿画面リンクは付けていません（{weight(post)} / {LIMIT}）。"
    if len(message.encode("utf-16-le")) // 2 > 5000:
        raise ValueError("LINE notification exceeds 5000 UTF-16 code units")
    return message


def latest(page):
    issue_id, number, _ = latest_details(page)
    return issue_id, number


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


def main():
    event = os.environ.get("EVENT_NAME")
    requested_date = os.environ.get("ISSUE_DATE", "").strip()
    if event == "workflow_dispatch" and not requested_date:
        with urllib.request.urlopen(SITE + "issue.html?line-test=1", timeout=20) as response:
            published = response.read().decode("utf-8")
        message = notification_text(published, test=True)
        if not os.environ.get("LINE_ACCESS_TOKEN") or not os.environ.get("LINE_RECIPIENT_ID"):
            raise ValueError("LINE secrets are missing")
        data = json.dumps({"to": os.environ["LINE_RECIPIENT_ID"], "messages": [{"type": "text", "text": message}]}, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request("https://api.line.me/v2/bot/message/push", data=data, method="POST", headers={"Authorization": "Bearer " + os.environ["LINE_ACCESS_TOKEN"], "Content-Type": "application/json", "X-Line-Retry-Key": str(uuid.uuid5(uuid.NAMESPACE_URL, SITE + "test/" + os.environ["GITHUB_RUN_ID"]))})
        try:
            with urllib.request.urlopen(request, timeout=20):
                print("LINE accepted the test notification.")
        except urllib.error.HTTPError as error:
            if error.code == 409 and error.headers.get("x-line-accepted-request-id"):
                print("LINE already accepted this test notification.")
                return
            raise RuntimeError(f"LINE returned HTTP {error.code}") from None
        return
    sha = os.environ["GITHUB_SHA"]
    if event not in {"schedule", "workflow_dispatch"}:
        raise ValueError("Unsupported event")
    current = subprocess.check_output(["git", "show", sha + ":issue.html"], text=True, encoding="utf-8")
    issue_id, number, created_at = latest_details(current)
    now = datetime.now(ZoneInfo("Asia/Tokyo"))
    target_date = scheduled_issue_date(now) if event == "schedule" else requested_date
    if target_date is None or issue_id != target_date or not isinstance(created_at, str) or created_at[:10] != target_date:
        if event == "workflow_dispatch":
            raise ValueError("Requested date does not match the latest issue; notification not sent")
        print("No eligible Friday issue in the delivery window; no notification.")
        return
    if not os.environ.get("LINE_ACCESS_TOKEN") or not os.environ.get("LINE_RECIPIENT_ID"):
        raise ValueError("LINE secrets are missing")
    for attempt in range(1):
        # A subsequent publication supersedes this event.
        head = github("/commits/main")["sha"]
        head_page = subprocess.check_output(["git", "show", sha + ":issue.html"], text=True, encoding="utf-8")
        if head != sha:
            import base64
            content = github("/contents/issue.html?ref=main")
            head_page = base64.b64decode(content["content"]).decode("utf-8")
        if latest(head_page)[0] != issue_id:
            print("A newer issue exists; skipping superseded notification.")
            return
        try:
            req = urllib.request.Request(SITE + "issue.html?check=" + sha + "-" + str(attempt), headers={"Cache-Control": "no-cache"})
            with urllib.request.urlopen(req, timeout=8) as response:
                published = response.read().decode("utf-8")
            if published == head_page:
                break
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError):
            pass
    else:
        print("Latest issue is not yet published; no notification.")
        return
    message = notification_text(published)
    # Create a permanent per-issue reservation before sending. A failed or
    # interrupted send requires human review; never automatically resend it.
    ref = "refs/tags/line-notified-" + issue_id
    try:
        github("/git/refs", "POST", {"ref": ref, "sha": sha})
    except urllib.error.HTTPError as error:
        if error.code == 422:
            try:
                github("/git/ref/tags/line-notified-" + issue_id)
            except urllib.error.HTTPError:
                raise error
            print("Already reserved; refusing duplicate send.")
            return
        raise
    data = json.dumps({"to": os.environ["LINE_RECIPIENT_ID"], "messages": [{"type": "text", "text": message}]}, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request("https://api.line.me/v2/bot/message/push", data=data, method="POST", headers={"Authorization": "Bearer " + os.environ["LINE_ACCESS_TOKEN"], "Content-Type": "application/json", "X-Line-Retry-Key": str(uuid.uuid5(uuid.NAMESPACE_URL, SITE + issue_id))})
    try:
        with urllib.request.urlopen(request, timeout=20):
            print("LINE accepted the notification.")
    except urllib.error.HTTPError as error:
        if error.code == 409 and error.headers.get("x-line-accepted-request-id"):
            print("LINE had already accepted the notification.")
            return
        raise RuntimeError(f"LINE returned HTTP {error.code}; reservation retained for review") from None


if __name__ == "__main__":
    main()
