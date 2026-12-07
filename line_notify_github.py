"""Notify once when a new latest issue reaches GitHub Pages."""
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
import uuid

SITE = "https://doppelmican.github.io/zls-weekly/"
REPO = os.environ.get("GITHUB_REPOSITORY", "doppelmican/zls-weekly")
API = "https://api.github.com/repos/" + REPO


def latest(page):
    match = re.search(r"window\.__DIGESTS__\s*=\s*(\[.*?\]);\s*\n", page, re.S)
    if not match:
        raise ValueError("Issue data missing")
    issues = json.loads(match.group(1).replace("<\\/", "</"))
    issues.sort(key=lambda d: str(d.get("rangeTo", "")), reverse=True)
    if not issues or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", issues[0].get("id", "")):
        raise ValueError("Invalid latest issue")
    return issues[0]["id"], len(issues)


def github(path, method="GET", data=None):
    request = urllib.request.Request(API + path, method=method, data=None if data is None else json.dumps(data).encode(), headers={"Authorization": "Bearer " + os.environ["GH_TOKEN"], "Accept": "application/vnd.github+json", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)


def main():
    if os.environ.get("EVENT_NAME") == "workflow_dispatch":
        with urllib.request.urlopen(SITE + "issue.html?line-test=1", timeout=20) as response:
            issue_id, number = latest(response.read().decode("utf-8"))
        if not os.environ.get("LINE_ACCESS_TOKEN") or not os.environ.get("LINE_RECIPIENT_ID"):
            raise ValueError("LINE secrets are missing")
        message = f"【テスト】週刊ゾンサガ通信 第{number}号を公開しました\n{SITE}issue.html#{issue_id}"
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
    before = os.environ["BEFORE"]
    sha = os.environ["GITHUB_SHA"]
    if not re.fullmatch(r"[0-9a-f]{40}", before) or before == "0" * 40:
        raise ValueError("Missing prior revision; refusing to notify")
    previous = subprocess.check_output(["git", "show", before + ":issue.html"], text=True, encoding="utf-8")
    current = subprocess.check_output(["git", "show", sha + ":issue.html"], text=True, encoding="utf-8")
    old_id, _ = latest(previous)
    issue_id, number = latest(current)
    if issue_id <= old_id:
        print("No new latest issue; no notification.")
        return
    if not os.environ.get("LINE_ACCESS_TOKEN") or not os.environ.get("LINE_RECIPIENT_ID"):
        raise ValueError("LINE secrets are missing")
    for attempt in range(60):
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
        time.sleep(8)
    else:
        raise RuntimeError("GitHub Pages did not show the expected issue")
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
    message = f"週刊ゾンサガ通信 第{number}号を公開しました\n{SITE}issue.html#{issue_id}"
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
