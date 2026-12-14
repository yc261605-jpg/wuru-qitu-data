"""Monthly refresh from a computer in Taiwan; opens (or updates) a Pull Request, never merges.

Several county sites do not answer connections from GitHub-hosted runners, so this
runs on a local machine instead. It works in a throwaway worktree of origin/main,
so the clone's own files are never changed. The GitHub token is read at run time
from the machine's git credential store and is never written anywhere.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import urllib.request

REPO = "yc261605-jpg/wuru-qitu-data"
BRANCH = "auto/enforcement-local"
DATA = "enforcement/v1"
ROOT = Path(__file__).resolve().parent.parent
STATE = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "wuru-qitu-data"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", PYTHONIOENCODING="utf-8")


def log(message):
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "refresh.log").open("a", encoding="utf-8") as handle:
        handle.write(f"{__import__('datetime').datetime.now():%Y-%m-%d %H:%M:%S} {message}\n")
    if sys.stdout:
        print(message)


def run(*args, cwd=ROOT, stdin=None):
    done = subprocess.run(
        [str(a) for a in args], cwd=cwd, input=stdin, env=ENV, creationflags=NO_WINDOW,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if done.returncode:
        raise RuntimeError(f"{' '.join(str(a) for a in args[:3])} failed: {done.stderr.strip()[-600:]}")
    return done.stdout


def github(method, path, body=None):
    filled = run("git", "credential", "fill", stdin="protocol=https\nhost=github.com\n\n")
    token = dict(line.split("=", 1) for line in filled.splitlines() if "=" in line)["password"]
    request = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}/{path}",
        data=None if body is None else json.dumps(body).encode("utf-8"),
        method=method,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "User-Agent": "wuru-qitu-data-refresh"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read())


def notify(title, body):
    """Windows toast; silently skipped elsewhere."""
    if os.name != "nt":
        return
    script = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
        "$x = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
        "$t = $x.GetElementsByTagName('text');"
        "$t.Item(0).AppendChild($x.CreateTextNode($env:TOAST_TITLE)) > $null;"
        "$t.Item(1).AppendChild($x.CreateTextNode($env:TOAST_BODY)) > $null;"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
        "'{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe')"
        ".Show([Windows.UI.Notifications.ToastNotification]::new($x))"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", script], creationflags=NO_WINDOW,
                   env=dict(ENV, TOAST_TITLE=title, TOAST_BODY=body), capture_output=True)


def check_app_rules(folder, old_count):
    """The same limits the app enforces before it swaps data in."""
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    for name, key in (("points.tsv", "pointsSha256"), ("sources.tsv", "sourcesSha256")):
        raw = (folder / name).read_bytes()
        assert len(raw) <= 2 * 1024 * 1024, f"{name} is larger than 2 MB"
        assert hashlib.sha256(raw).hexdigest() == manifest[key], f"{name} SHA-256 mismatch"
    lines = [l for l in (folder / "points.tsv").read_text(encoding="utf-8").splitlines() if l.strip()]
    floor = max(450, math.ceil(old_count * 0.7))
    assert len(lines) >= floor, f"only {len(lines)} points, need at least {floor}"
    for number, line in enumerate(lines, 1):
        cols = line.split("\t")
        assert len(cols) == 9, f"line {number} has {len(cols)} columns"
        assert 21 <= float(cols[1]) <= 27 and 118 <= float(cols[2]) <= 123, f"line {number} is outside Taiwan"
    assert manifest["pointCount"] == len(lines), "pointCount does not match points.tsv"
    return manifest


def refresh():
    email = run("git", "config", "user.email").strip()
    assert email.endswith("@users.noreply.github.com"), "set this clone's user.email to a GitHub noreply address first"
    run("git", "fetch", "--quiet", "origin", "main")
    with tempfile.TemporaryDirectory() as temp:
        tree = Path(temp) / "tree"
        report = Path(temp) / "report.md"
        run("git", "worktree", "add", "--quiet", "--detach", tree, "origin/main")
        try:
            data = tree / DATA
            old_count = json.loads((data / "manifest.json").read_text(encoding="utf-8"))["pointCount"]
            output = run(sys.executable.replace("pythonw.exe", "python.exe"), tree / "scripts" / "import-enforcement.py",
                         "--fetch", "--existing", data, "--output", data, "--report", report, cwd=tree)
            for line in output.splitlines():
                log(line)
            manifest = check_app_rules(data, old_count)
            if not run("git", "status", "--porcelain", "--", f"{DATA}/points.tsv", cwd=tree).strip():
                log("points.tsv unchanged; no Pull Request")
                return
            title = f"chore(data): 科技執法資料定期更新 ({manifest['snapshotDate']})"
            run("git", "add", DATA, cwd=tree)
            run("git", "commit", "--quiet", "-m", title, cwd=tree)
            run("git", "push", "--quiet", "--force", "origin", f"HEAD:refs/heads/{BRANCH}", cwd=tree)
            body = report.read_text(encoding="utf-8") + "\n_由本機排程（台灣網路）產生；需人工確認後才合併。_\n"
            owner = REPO.split("/")[0]
            open_prs = github("GET", f"pulls?state=open&head={owner}:{BRANCH}")
            if open_prs:
                pr = github("PATCH", f"pulls/{open_prs[0]['number']}", {"title": title, "body": body})
            else:
                pr = github("POST", "pulls", {"title": title, "head": BRANCH, "base": "main", "body": body})
            log(f"Pull Request ready: {pr['html_url']} ({old_count} -> {manifest['pointCount']} points)")
            notify("科技執法資料有更新，等你確認", f"{old_count} → {manifest['pointCount']} 筆：{pr['html_url']}")
        finally:
            run("git", "worktree", "remove", "--force", tree)


if __name__ == "__main__":
    try:
        refresh()
    except Exception as error:  # noqa: BLE001 - a scheduled run must leave a trace
        log(f"FAILED: {error}")
        notify("科技執法資料每月更新失敗", str(error)[:200])
        sys.exit(1)
