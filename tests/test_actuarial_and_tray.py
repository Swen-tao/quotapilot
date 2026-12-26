"""配额台与托盘的离线契约。可用时另执行原脚本的纯计算部分。"""

import json
import re
import shutil
import subprocess
import unittest

from support import ROOT

WEB = ROOT / "src" / "quotapilot" / "web"
HTML = (WEB / "index.html").read_text("utf-8")
JS = (WEB / "app.js").read_text("utf-8")
CSS = (WEB / "style.css").read_text("utf-8")
TRAY = (ROOT / "scripts" / "tray.ps1").read_text("utf-8-sig")
POWERSHELL = shutil.which("pwsh") or shutil.which("powershell")
COLORS = {"surge_alert": "#F59E0B", "renewal_soon": "#818CF8", "tight": "#EF4444",
          "offline": "#EF4444", "surplus": "#14B8A6", "healthy": "#14B8A6", "default": "#6E8098"}


def tray_function(name):
    return re.search(rf"(?ms)^function {name}\b.*?^}}", TRAY).group()


def run_dashboard_script(checks):
    # 截在操作注册表之前，执行真实的页面计算和渲染函数。
    script = """
    import assert from 'node:assert/strict'
    const document = {querySelector:()=>null, documentElement:{dataset:{}}}, localStorage = {}
    """ + JS[:JS.index("\nconst actions = {")] + checks
    subprocess.run(["node", "--input-type=module", "-"], input=script, encoding="utf-8",
                   check=True, timeout=15)


class TrayTests(unittest.TestCase):
    def test_status_palette_matches_dark_web_signals(self):
        cases = re.findall(r"'?(\w+)'?\s*\{\s*return '(#\w+)'\s*}", tray_function("Get-StatusHex"))
        self.assertEqual(dict(cases), COLORS)
        tokens = dict(re.findall(r"--(\w+):\s*(#\w+)", CSS.split("}", 1)[0]))
        for status, token in (("surge_alert", "amber"), ("renewal_soon", "indigo"),
                              ("tight", "crimson"), ("surplus", "teal"), ("healthy", "teal")):
            with self.subTest(status=status):
                self.assertEqual(tokens[token], COLORS[status])
                self.assertRegex(CSS, rf"\.{status}\b[^{{}}]*\{{\s*--signal:var\(--{token}\)")
        self.assertEqual(tokens["muted"], COLORS["default"])
        self.assertIn(".triage-focus.urgent {--signal:var(--crimson)}", CSS)

    def test_cursor_requires_both_readings_and_clamps_time_left(self):
        row = re.sub(r"\s+", "", tray_function("Add-PoolRow"))
        self.assertIn("if($null-ne$pool.remaining_pct-and$null-ne$pool.elapsed_pct){"
                      "$timeLeft=[Math]::Max(0.0,[Math]::Min(100.0,100.0-[double]$pool.elapsed_pct))", row)
        self.assertIn("$cLeft.Width=New-ObjectSystem.Windows.GridLength($timeLeft,", row)
        self.assertIn("$cRight.Width=New-ObjectSystem.Windows.GridLength([Math]::Max(0.001,100.0-$timeLeft),", row)

    @unittest.skipUnless(POWERSHELL, "无 PowerShell，仅检查托盘源码契约")
    def test_status_and_cursor_in_powershell(self):
        # 仅提取颜色函数和游标条件、赋值，避免加载 WPF 或启动服务。
        row = tray_function("Add-PoolRow")
        cursor = re.search(r"if \([^\n]*elapsed_pct[^\n]*\{\s*\$timeLeft = [^\n]+", row).group()
        script = tray_function("Get-StatusHex") + "\nfunction Read-Cursor($pool) {\n" + cursor + r"""
                return $timeLeft
            }
        }
        $colors = foreach ($status in ('surge_alert','renewal_soon','tight','offline','surplus','healthy','unknown')) {
            Get-StatusHex $status
        }
        $positions = foreach ($elapsed in (-5, 0, 12.5, 100, 105, $null)) {
            Read-Cursor @{remaining_pct=0; elapsed_pct=$elapsed}
        }
        Read-Cursor @{elapsed_pct=50}
        ConvertTo-Json -Compress -InputObject @($colors, $positions)
        """
        output = subprocess.check_output([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", script],
                                         timeout=15)
        self.assertEqual(json.loads(output), [list(COLORS.values()), [100, 100, 87.5, 0, 0]])

    def test_offline_clears_old_readings_and_open_actions_agree(self):
        hud = tray_function("Update-HudAndTray")
        offline = hud.split("if (-not $data) {", 1)[1].split("return", 1)[0]
        for text in ("Set-TrayStatusIcon 'offline'", "QuotaPilot (离线)", "服务离线", COLORS["offline"],
                     "$poolList.Children.Clear()", "无法连接 $url，请检查 QuotaPilot-Server 计划任务。", "连接失败"):
            self.assertIn(text, offline)
        self.assertIn("暂无有效读数，请打开配额台校准。", hud)
        self.assertRegex(TRAY, r'<Button x:Name="BtnOpen"[^>]*Content="打开配额台"')
        self.assertIn("$openItem = $menu.Items.Add('打开独立配额台窗口')", TRAY)
        for button in ("btnOpen", "openItem"):
            self.assertRegex(TRAY, rf"\${button}\.Add_Click\(\{{[^}}]*Open-DashboardApp")


class ActuarialTests(unittest.TestCase):
    def test_home_mounts_triage_before_matrix_and_supports_narrow_layout(self):
        for name in ("nav", "preferences", "alerts", "view", "footer", "dialog", "form", "palette", "toast"):
            self.assertEqual(HTML.count(f'id="{name}"'), 1, name)
        self.assertRegex(HTML, r'id="view">\s*<p [^>]*role="status"')
        self.assertRegex(JS, r'<div id="triage">\$\{triage\(\)}</div>\s*<div class="workspace">')
        for name in ("triage-focus", "triage-dispatch", "summary"):
            self.assertIn(name, JS)
            self.assertIn(f".{name}", CSS)
        self.assertIn('data-action="toggle-dispatch"', JS)
        self.assertIn('aria-expanded="${dispatchOpen}"', JS)
        self.assertRegex(CSS.split("@media (max-width:760px)")[1], r"\.triage,[^{]+\{grid-template-columns:1fr}")

    def test_missing_pool_and_plan_have_safe_fallbacks(self):
        triage = JS.split("function triage()", 1)[1].split("\n}", 1)[0]
        self.assertIn("return summary(result)", triage)
        self.assertIn("const blocked = !p || p.dispatch_blocked", triage)
        self.assertIn("!outage && !blocked && !stop && p.surge_window", triage)
        self.assertIn("alert?.plan?.slice(0,2)", triage)
        self.assertIn("p.elapsed_pct==null?null:clamp(100-p.elapsed_pct)", JS)

    @unittest.skipUnless(shutil.which("node"), "无 Node，仅检查页面源码契约")
    def test_weekly_pace_includes_both_four_percent_boundaries(self):
        # 进度分别为 1.0675% 和 1.0825%，消耗比例恰好为 104% 和 96%。
        run_dashboard_script("""
        const p = {deadline:'2027-01-08T08:00:00+08:00', window_hours:168}
        for (const [ms, elapsed_pct, used_pct, step, outside] of [
          [6456240, 1.07, 1.1102, .0001, /提前/],
          [6546960, 1.08, 1.0392, -.0001, /富余/]
        ]) {
          Date.now = () => Date.parse('2027-01-01T00:00:00Z') + ms
          dashboard = {now:new Date(Date.now()).toISOString()}
          assert.equal(pace({...p, elapsed_pct, used_pct}), '消耗同步')
          assert.match(pace({...p, elapsed_pct, used_pct:used_pct+step}), outside)
        }
        """)

    @unittest.skipUnless(shutil.which("node"), "无 Node，仅检查页面源码契约")
    def test_weekly_pace_predicts_the_same_outcome_at_each_hour(self):
        # 每小时用 0.625 个百分点，第 160 小时恰好用尽。慢速样本按完整账期算期末余量。
        run_dashboard_script("""
        for (const [start, deadline, hours] of [
          ['2026-12-28T12:00:00-08:00', '2027-01-05T04:00:00+08:00', 168],
          ['2026-03-05T12:00:00-08:00', '2026-03-12T12:00:00-07:00', 167],
          ['2026-10-29T12:00:00-07:00', '2026-11-05T12:00:00-08:00', 169]
        ]) {
          for (let hour=1; hour<=160; hour++) {
            const now = Date.parse(start) + hour*3600000
            Date.now = () => now
            dashboard = {now:new Date(now).toISOString()}
            const p = {window_hours:168, deadline, elapsed_pct:+(100*hour/hours).toFixed(2)}
            if (hours!==168) p.starts_at = start
            const sample = hours+'h, hour '+hour
            assert.equal(pace({...p, used_pct:hour*.625}), '预计提前 '+(hours-160)+'h 耗尽', sample)
            assert.equal(pace({...p, used_pct:hour*.4}), '预计富余 '+Math.round(100-hours*.4)+'%', sample)
            assert.equal(pace({...p, used_pct:hour*.6}), '消耗同步', sample)
          }
        }
        """)

    @unittest.skipUnless(shutil.which("node"), "无 Node，仅检查页面源码契约")
    def test_render_triage_and_burn_bar_in_node(self):
        run_dashboard_script("""
        Date.now = () => Date.parse('2026-12-26T17:00:00Z')
        dashboard = {status:'healthy', pools:[], alerts:[], radar:{events:[]},
          ledgers:{balances:{by_kind:{api_cash:{},expiring_grant:{}}}}}
        const event = {provider:'pool', at:'2026-12-26T18:00:00Z'}
        dashboard.radar.events = [{...event, at:'2026-12-26T17:00:00Z'}]
        assert.match(triage(), /class="summary panel"/)
        dashboard.alerts = [event]
        assert.match(triage(), /需要校准/)
        assert.doesNotMatch(triage(), /copy-task|undefined|NaN/)
        dashboard.pools = [{id:'pool', status:'surge_alert', surge_window:true, remaining_pct:60, remaining:60}]
        assert.match(triage(), /优先消耗/)
        assert.doesNotMatch(triage(), /copy-task/)
        dashboard.pools.push({id:'other', name:'保留', status:'tight'})
        assert.match(triage(), /偏紧停派/)
        event.plan = [1,2,3].map(priority=>({priority,title:'任务'}))
        assert.equal(triage().match(/data-action="copy-task"/g).length, 2)
        dashboard.radar.outage = {}
        assert.match(triage(), /服务异常，暂停派单/)
        assert.doesNotMatch(triage(), /copy-task|data-date/)
        assert.doesNotMatch(burnBar({elapsed_pct:10}), /progressbar/)
        assert.doesNotMatch(burnBar({remaining_pct:0}), /class="cursor"/)
        for (const [elapsed_pct, left] of [[-5,100],[0,100],[12.5,87.5],[100,0],[105,0]]) {
          assert.ok(burnBar({remaining_pct:0,elapsed_pct}).includes('style="left:'+left+'%"'))
        }
        """)
