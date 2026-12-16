"""本机 Chrome 验收入口。浏览器配置与整个测试账本随临时目录清理。"""

import argparse
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from quotapilot.server import make_server
from quotapilot.service import Service
from support import ROOT, running


def verify(chrome, args):
    with tempfile.TemporaryDirectory(prefix=".tests-browser-", dir=ROOT) as directory:
        tmp = Path(directory)
        config = tmp / "offline.json"
        shutil.copyfile(ROOT / "config.example.json", config)
        app = Service(config)
        if app.external:
            raise RuntimeError("offline config required")
        app.ingest("codex", {"remaining_pct": 15, "updated_at": 0})
        profile = tmp / "profile"
        flags = ["--headless=new", "--no-first-run", "--no-default-browser-check", "--disable-sync",
                 "--disable-background-networking", "--disable-component-update", "--disable-extensions",
                 "--no-proxy-server", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
                 "--disable-breakpad", "--hide-scrollbars", "--remote-debugging-port=0",
                 f"--user-data-dir={profile}", f"--disk-cache-dir={tmp / 'cache'}"]
        if args.isolated_renderer:
            flags.extend(["--no-sandbox", "--in-process-gpu"])
        env = {**os.environ, "TEMP": directory, "TMP": directory, "TMPDIR": directory}
        with running(make_server(app, 0)) as url, (tmp / "chrome.log").open("w+b") as log:
            process = subprocess.Popen([chrome, *flags, "about:blank"], env=env, cwd=tmp,
                                       stdout=subprocess.DEVNULL, stderr=log)
            try:
                port_file = profile / "DevToolsActivePort"
                for _ in range(150):
                    if port_file.exists() and port_file.stat().st_size:
                        break
                    if process.poll() is not None:
                        raise RuntimeError("Chrome exited before starting")
                    time.sleep(.1)
                port = port_file.read_text().splitlines()[0]
                subprocess.run(["node", "tests/verify_ui.mjs", url, port, str(tmp),
                                *(["--soak"] if args.soak else [])],
                               env=env, check=True, timeout=100, cwd=ROOT)
            except Exception:
                log.seek(0)
                print(log.read(1800).decode(errors="replace").replace(directory, "<tmp>"))
                raise
            finally:
                try:
                    process.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    process.wait(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--chrome", default=os.environ.get("CHROME") or shutil.which("chrome") or
                        str(Path(os.environ.get("ProgramFiles", "")) / "Google/Chrome/Application/chrome.exe"))
    parser.add_argument("--isolated-renderer", action="store_true",
                        help="仅供无法启动沙盒渲染进程的隔离测试环境使用")
    parser.add_argument("--soak", action="store_true", help="跨过浏览器的 60 秒自动刷新周期")
    options = parser.parse_args()
    verify(options.chrome, options)
