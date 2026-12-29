# -*- coding: utf-8 -*-
"""剪映导出接力看门狗（配置驱动 · 零 token · 单轮 tick 状态机）

盯住「源工程」导出完成，自动关弹窗、重启剪映、打开「目标工程」并按指定分辨率导出。
通过 Windows 计划任务每分钟调用一次 --tick，每轮只推进一步；进程被回收也只丢 1 分钟。

设计原则（借鉴剪映官方 MCP 的边界与回执机制，并吸取 12-26 漏衔接教训）：
1. 每工程独立状态目录与独立锁：不同工程互不抢锁，杜绝「锁文件残留假装在运行」。
2. 单步边界写死：每个阶段显式声明 allowed / forbidden，禁止动作在代码层根本不实现。
   - 绝不向码率框按 Enter（会直接触发导出）；导出参数只读核验 + 截图留痕。
3. 统一回执 + 心跳 + nextAction：非终态只按 heartbeat 等待，不重复提交原动作。
4. 真实产物判完成：成片落盘 + 连续两轮大小稳定 + 成功弹窗多信号，
   绝不用「装了软件 / 进程还在 / 锁文件存在」判断接口可用。
5. 失败不静默降级：超重试上限或超时进入 needs_attention，写错误码与报告并禁用计划任务。
6. 纯本地 Win32 / UIA / 文件操作，零大模型调用、零 API、零 token。

用法：
    python jianying_handoff.py --config configs/my_job.json --doctor
    python jianying_handoff.py --config configs/my_job.json --setup
    python jianying_handoff.py --config configs/my_job.json --status
    python jianying_handoff.py --selftest
"""
import argparse
import ctypes
import datetime
import glob
import json
import os
import re
import subprocess
import sys
import time
import traceback

UUID_MP4_RE = re.compile(
    r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.mp4$', re.I)

# 每个阶段的能力边界：allowed 是本阶段唯一允许做的事，forbidden 必须保持为空操作。
PHASE_SPEC = {
    'watching_src': {
        'allowed': ['read_export_dir', 'enum_windows', 'read_only_uia_dialog_check'],
        'forbidden': ['init_uia', 'click', 'launch_app', 'kill_app'],
        'needs_uia': False, 'next_action': 'wait_heartbeat',
    },
    'close_dialog': {
        'allowed': ['enum_windows', 'WM_CLOSE_export_dialog', 'uia_close_button'],
        'forbidden': ['click_export', 'write_draft', 'press_enter'],
        'needs_uia': True, 'next_action': 'call_phase',
    },
    'close_jianying': {
        'allowed': ['kill_jianying'],
        'forbidden': ['write_draft', 'click_export'],
        'needs_uia': False, 'next_action': 'call_phase',
    },
    'start_jianying': {
        'allowed': ['launch_jianying'],
        'forbidden': ['write_draft', 'click_export'],
        'needs_uia': False, 'next_action': 'call_phase',
    },
    'open_target': {
        'allowed': ['uia_navigate_home', 'uia_open_draft_card'],
        'forbidden': ['write_draft', 'click_export', 'press_enter'],
        'needs_uia': True, 'next_action': 'call_phase',
    },
    'start_export': {
        'allowed': ['uia_open_export_panel', 'read_panel_text', 'screenshot', 'click_export_ok'],
        'forbidden': ['press_enter', 'edit_bitrate', 'change_resolution', 'write_draft'],
        'needs_uia': True, 'next_action': 'call_phase',
    },
    'watching_target': {
        'allowed': ['read_export_dir', 'enum_windows', 'read_only_uia_dialog_check'],
        'forbidden': ['init_uia', 'click', 'launch_app', 'kill_app'],
        'needs_uia': False, 'next_action': 'wait_heartbeat',
    },
}

REQUIRED_CONFIG_KEYS = (
    'project_id', 'task_name', 'state_dir', 'export_dir',
    'source_draft', 'target_draft', 'resolution',
)

DEFAULT_CONFIG = {
    'heartbeat_sec': 60,
    'stable_seconds': 25,
    'lock_stale_sec': 180,
    'max_phase_retries': 9,
    'min_final_mb': 10,
    'source_min_final_mb': 50,
    'source_timeout_sec': 12 * 3600,
    'target_timeout_sec': 4 * 3600,
    'resolution_pattern': r'\b2\s*K\b',
    'other_resolution_pattern': r'\b1080\s*P\b|\b4\s*K\b|\b720\s*P\b',
    'ui': {
        'main_window': '剪映专业版',
        'export_window': '导出',
        'success_desc': ['ExportSucceedCloseBtn', 'ExportFinishCloseBtn', '导出成功'],
        'close_desc': ['ExportSucceedCloseBtn', 'ExportFailCloseBtn', 'ExportCloseBtn'],
        'export_btn_desc': 'MainWindowTitleBarExportBtn',
        'export_ok_desc': 'ExportOkBtn',
        'draft_title_prefix': 'HomePageDraftTitle:',
    },
}

TERMINAL_PHASES = ('done', 'needs_attention')


# ---------- 基础工具 ----------

def now_str():
    return datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def to_mb(n):
    return round((n or 0) / 1048576.0, 1)


def dec(b):
    if isinstance(b, bytes):
        return b.decode('gbk', errors='replace')
    return b or ''


def atomic_write(path, text):
    tmp = path + '.tmp'
    for i in range(4):
        try:
            with open(tmp, 'w', encoding='utf-8') as f:
                f.write(text)
            os.replace(tmp, path)
            return True
        except OSError:
            time.sleep(0.2 * (i + 1))
    try:
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        return True
    except OSError:
        return False


class Job:
    """一个工程对应一个 Job：独立状态目录、独立锁、独立日志与回执。"""

    def __init__(self, cfg):
        self.cfg = cfg
        self.state_dir = cfg['state_dir']
        self.state_path = os.path.join(self.state_dir, 'state.json')
        self.receipt_path = os.path.join(self.state_dir, 'receipt.json')
        self.report_path = os.path.join(self.state_dir, 'report.json')
        self.lock_path = os.path.join(self.state_dir, 'tick.lock')
        self.log_path = os.path.join(self.state_dir, 'run.log')
        self.shot_dir = os.path.join(self.state_dir, 'shots')
        for d in (self.state_dir, self.shot_dir):
            os.makedirs(d, exist_ok=True)

    def log(self, msg):
        line = '[%s][%s] %s' % (now_str(), self.cfg['project_id'], msg)
        for _ in range(3):
            try:
                with open(self.log_path, 'a', encoding='utf-8') as f:
                    f.write(line + '\n')
                break
            except OSError:
                time.sleep(0.2)
        try:
            print(line, flush=True)
        except Exception:
            pass

    def save_json(self, path, obj):
        data = json.dumps(obj, ensure_ascii=False, indent=2)
        if not atomic_write(path, data):
            self.log('写入失败（不影响下一轮）: %s' % path)

    def load_state(self):
        if os.path.exists(self.state_path):
            try:
                with open(self.state_path, encoding='utf-8') as f:
                    return json.load(f)
            except Exception:
                pass
        return {
            'phase': 'watching_src',
            'started_at': now_str(),
            'tick_count': 0,
            'phase_retries': 0,
            'seen_src_export': False,
            'src_max_bytes': 0,
            'src_stable_since': None,
            'src_stable_size': None,
            'src_stable_size_prev': None,
            'target_stable_since': None,
            'target_stable_size': None,
            'target_stable_size_prev': None,
        }

    def emit_receipt(self, st, status, next_action, evidence=None, errors=None):
        """统一回执：明确当前阶段、状态、下一步动作和心跳间隔。"""
        spec = PHASE_SPEC.get(st.get('phase'), {})
        receipt = {
            'project_id': self.cfg['project_id'],
            'time': now_str(),
            'tick': st.get('tick_count', 0),
            'phase': st.get('phase'),
            'status': status,
            'nextAction': next_action or spec.get('next_action', 'wait_heartbeat'),
            'heartbeatSec': self.cfg['heartbeat_sec'],
            'phaseRetries': st.get('phase_retries', 0),
            'allowed': spec.get('allowed', []),
            'forbidden': spec.get('forbidden', []),
            'evidence': evidence or {},
            'errors': errors or [],
        }
        self.save_json(self.receipt_path, receipt)
        return receipt

    def pid_alive(self, pid):
        if not pid:
            return False
        try:
            u = ctypes.windll.kernel32
            h = u.OpenProcess(0x1000, False, int(pid))
            if not h:
                return False
            u.CloseHandle(h)
            return True
        except Exception:
            return False

    def _remove_lock(self):
        for _ in range(4):
            try:
                os.remove(self.lock_path)
                return True
            except OSError:
                time.sleep(0.2)
        return False

    def acquire_lock(self):
        """独立锁 + 卡死自动回收；超过 lock_stale_sec 视为卡死，绝不让看门狗停摆。"""
        now = time.time()
        stale = self.cfg['lock_stale_sec']
        if os.path.exists(self.lock_path):
            try:
                with open(self.lock_path, encoding='utf-8') as f:
                    raw = f.read().strip()
                pid, ts = raw.split('|')
                old_pid, age = int(pid), now - float(ts)
                if age >= stale:
                    if self.pid_alive(old_pid):
                        self.log('旧 tick 实例 PID=%d 已卡死 %.0f 秒，强制回收' % (old_pid, age))
                        subprocess.run(['taskkill', '/PID', str(old_pid), '/F'], capture_output=True)
                    self._remove_lock()
                elif self.pid_alive(old_pid) and old_pid != os.getpid():
                    return False
            except Exception:
                self._remove_lock()
        atomic_write(self.lock_path, '%d|%.2f' % (os.getpid(), now))
        return True

    def release_lock(self):
        """先关闭读句柄再删锁：Windows 上句柄未关闭时 os.remove 会 WinError 32。"""
        raw = ''
        try:
            with open(self.lock_path, encoding='utf-8') as f:
                raw = f.read().strip()
        except Exception:
            return
        if raw.startswith('%d|' % os.getpid()):
            self._remove_lock()

    def set_phase(self, st, phase, evidence=None, reset_retry=True):
        if st.get('phase') != phase or reset_retry:
            st['phase'] = phase
            st['phase_retries'] = 0
        else:
            st['phase_retries'] = st.get('phase_retries', 0) + 1
        st['last_check'] = now_str()
        self.save_json(self.state_path, st)
        self.emit_receipt(st, 'pending', None, evidence=evidence)

    def fail(self, st, code, evidence=None):
        """不静默降级：明确错误码、写报告、禁用计划任务。"""
        st['phase'] = 'needs_attention'
        st['error'] = code
        st['last_check'] = now_str()
        self.save_json(self.state_path, st)
        self.emit_receipt(st, 'needs_attention', 'none', evidence=evidence, errors=[code])
        self.save_json(self.report_path, {
            'done': False, 'time': now_str(), 'error': code,
            'project_id': self.cfg['project_id'], 'state': st,
        })
        self.log('进入 needs_attention：%s' % code)
        self.disable_task()

    def disable_task(self):
        try:
            r = subprocess.run(['schtasks', '/Change', '/TN', self.cfg['task_name'], '/Disable'],
                               capture_output=True)
            self.log('禁用计划任务 %s: rc=%d' % (self.cfg['task_name'], r.returncode))
        except Exception as e:
            self.log('禁用计划任务失败（需手动禁用）: %s' % e)

    def screenshot(self, tag):
        try:
            from PIL import ImageGrab
            p = os.path.join(self.shot_dir, '%s_%s.png' % (
                tag, datetime.datetime.now().strftime('%m%d_%H%M%S')))
            ImageGrab.grab().save(p)
            self.log('截图: ' + p)
            return p
        except Exception as e:
            self.log('截图失败: %s' % e)
            return None

    # ---- 只读系统查询 ----

    def list_windows(self):
        u = ctypes.windll.user32
        res = {}

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def cb(hwnd, lp):
            if u.IsWindowVisible(hwnd):
                n = u.GetWindowTextLengthW(hwnd)
                if n:
                    b = ctypes.create_unicode_buffer(n + 1)
                    u.GetWindowTextW(hwnd, b, n + 1)
                    c = ctypes.create_unicode_buffer(256)
                    u.GetClassNameW(hwnd, c, 256)
                    res[b.value] = (hwnd, c.value)
            return True

        u.EnumWindows(cb, 0)
        return res

    def mp4_list(self):
        out = []
        for pat in ('*.mp4', '*.m4v', '*.mov'):
            for p in glob.glob(os.path.join(self.cfg['export_dir'], pat)):
                try:
                    s = os.stat(p)
                    out.append((p, s.st_size, s.st_mtime))
                except OSError:
                    pass
        return sorted(out, key=lambda x: -x[2])

    def uuid_temps(self):
        return [(p, s, m) for p, s, m in self.mp4_list()
                if UUID_MP4_RE.match(os.path.basename(p))]

    def finished_candidates(self, min_bytes):
        return [(p, s, m) for p, s, m in self.mp4_list()
                if not UUID_MP4_RE.match(os.path.basename(p)) and s >= min_bytes]

    # ---- UIA：仅在明确允许的阶段延后初始化 ----

    def uia_init(self):
        scripts = self.cfg.get('uia_scripts')
        if not scripts or not os.path.isdir(scripts):
            raise RuntimeError('uia_scripts 未配置或不存在（UIA 阶段不可用）')
        vendor = os.path.join(scripts, 'vendor')
        for p in (scripts, vendor):
            if p not in sys.path:
                sys.path.insert(0, p)
        import uiautomation as uia
        from vendor.pyJianYingDraft.jianying_controller import ControlFinder, JianyingController
        return uia, ControlFinder, JianyingController

    def find_desc(self, uia, win, desc, exact=False, depth=4, timeout=1.0):
        scripts = self.cfg.get('uia_scripts')
        if scripts:
            for p in (scripts, os.path.join(scripts, 'vendor')):
                if p not in sys.path:
                    sys.path.insert(0, p)
        from vendor.pyJianYingDraft.jianying_controller import ControlFinder
        try:
            c = win.TextControl(searchDepth=depth, Compare=ControlFinder.desc_matcher(desc, exact=exact))
            if c.Exists(timeout):
                return c
        except Exception:
            pass
        return None

    def success_dialog(self, uia, CF):
        if uia is None:
            return False
        ui = self.cfg['ui']
        try:
            w = uia.WindowControl(searchDepth=1, Name=ui['main_window'])
            if not w.Exists(0):
                return False
            e = w.WindowControl(searchDepth=1, Name=ui['export_window'])
            if not e.Exists(0):
                return False
            for desc in ui['success_desc']:
                if self.find_desc(uia, e, desc, depth=4, timeout=0.3):
                    return True
        except Exception:
            pass
        return False

    def dump_export_panel(self, uia, e):
        """只读导出面板文本，8 秒预算防 QML 遍历卡死；绝不修改任何控件。"""
        texts = []
        deadline = time.time() + 8
        try:
            frontier = [e]
            visited = 0
            while frontier and time.time() < deadline and visited < 120:
                c = frontier.pop(0)
                visited += 1
                try:
                    name = (c.Name or '').strip()
                    if name and len(name) < 120:
                        texts.append(name)
                    if visited < 60:
                        frontier.extend(c.GetChildren()[:20])
                except Exception:
                    pass
        except Exception:
            pass
        self.log('导出面板文本: ' + ' | '.join(texts[:40]))
        return texts

    # ---- 进程与应用控制 ----

    def jianying_running(self):
        try:
            out = subprocess.check_output(['tasklist', '/FI', 'IMAGENAME eq JianyingPro.exe'],
                                          stderr=subprocess.DEVNULL)
            return b'JianyingPro.exe' in out
        except Exception:
            return False

    def kill_jianying(self):
        subprocess.run(['taskkill', '/IM', 'JianyingPro.exe'], capture_output=True)
        for _ in range(24):
            if not self.jianying_running():
                return True
            time.sleep(0.5)
        subprocess.run(['taskkill', '/IM', 'JianyingPro.exe', '/F'], capture_output=True)
        for _ in range(16):
            if not self.jianying_running():
                return True
            time.sleep(0.5)
        return not self.jianying_running()

    def start_jianying(self):
        exe = next((p for p in self.cfg.get('jianying_exe', []) if p and os.path.exists(p)), None)
        if not exe:
            self.log('错误：找不到剪映主程序（jianying_exe 全部不存在）')
            return False
        self.log('启动剪映: ' + exe)
        try:
            subprocess.Popen([exe], cwd=os.path.dirname(exe),
                             creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
        except Exception as e:
            self.log('启动剪映异常: %s' % e)
            return False
        main_title = self.cfg['ui']['main_window']
        for _ in range(80):
            time.sleep(1)
            if main_title in self.list_windows():
                self.log('剪映主窗口已出现')
                return True
        self.log('剪映主窗口等待超时（下一轮继续）')
        return False

    def close_export_dialog(self, uia):
        ui = self.cfg['ui']
        wins = self.list_windows()
        if ui['export_window'] not in wins:
            return True
        hwnd = wins[ui['export_window']][0]
        self.log('关闭导出弹窗（WM_CLOSE）')
        try:
            ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)
        except Exception:
            pass
        time.sleep(2)
        if ui['export_window'] not in self.list_windows():
            return True
        try:
            w = uia.WindowControl(searchDepth=1, Name=ui['main_window'])
            e = w.WindowControl(searchDepth=1, Name=ui['export_window'])
            for desc in ui['close_desc']:
                btn = self.find_desc(uia, e, desc, depth=4, timeout=0.5)
                if btn:
                    self.log('点击导出弹窗关闭按钮: ' + desc)
                    btn.Click(simulateMove=False)
                    time.sleep(2)
                    return True
        except Exception:
            pass
        return ui['export_window'] not in self.list_windows()

    def switch_to_home(self, uia, JC):
        try:
            ui = self.cfg['ui']
            w = uia.WindowControl(searchDepth=1, Name=ui['main_window'])
            if not w.Exists(0):
                return False
            if 'MainWindow' not in (w.ClassName or ''):
                return True
            self.log('当前在编辑页，切换回草稿主页')
            ctrl = JC(keep_topmost=False)
            ctrl.app = w
            ctrl.app_status = 'edit'
            ctrl.switch_to_home()
            time.sleep(3)
            return True
        except Exception as e:
            self.log('switch_to_home 异常: %s' % e)
            return False

    def open_target_draft(self, uia, CF, JC, timeout=110):
        """回主页 -> 找到目标草稿卡片 -> 打开并验证进入编辑页。"""
        ui = self.cfg['ui']
        target = self.cfg['target_draft']
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                w = uia.WindowControl(searchDepth=1, Name=ui['main_window'])
                if not w.Exists(0):
                    time.sleep(2)
                    continue
                if 'MainWindow' in (w.ClassName or ''):
                    if not self.switch_to_home(uia, JC):
                        self.log('回主页失败，重启剪映')
                        self.kill_jianying()
                        self.start_jianying()
                    time.sleep(2)
                    continue
                desc = ui['draft_title_prefix'] + target
                title = self.find_desc(uia, w, desc, exact=True, depth=4, timeout=1)
                if title:
                    btn = title.GetParentControl()
                    self.log('找到草稿卡片「%s」，点击打开' % target)
                    btn.Click(simulateMove=False)
                    time.sleep(10)
                    w2 = uia.WindowControl(searchDepth=1, Name=ui['main_window'])
                    if w2.Exists(0) and 'MainWindow' in (w2.ClassName or ''):
                        self.log('验证成功：「%s」已进入编辑模式' % target)
                        return True
                    continue
                if int(time.time() - t0) % 20 == 0:
                    self.log('等待主页草稿卡片「%s」...' % target)
            except Exception as e:
                self.log('打开草稿循环异常: %s' % e)
            time.sleep(2)
        self.log('打开「%s」本轮超时，截图留痕，下一轮重试' % target)
        self.screenshot('open_target_timeout')
        return False

    def start_export(self, uia):
        """打开导出面板，核验分辨率，截图留痕，点击导出。禁止按 Enter / 改码率。"""
        ui = self.cfg['ui']
        w = uia.WindowControl(searchDepth=1, Name=ui['main_window'])
        if not w.Exists(0):
            return {'ok': False, 'error': 'no main window'}
        btn = None
        for _ in range(40):
            btn = self.find_desc(uia, w, ui['export_btn_desc'], depth=4, timeout=1)
            if btn:
                break
            time.sleep(1.5)
        if not btn:
            self.log('等待导出按钮 60 秒仍未出现')
            self.screenshot('export_btn_missing')
            return {'ok': False, 'error': 'export button not found'}
        self.log('点击编辑页右上角「导出」')
        btn.Click(simulateMove=False)
        e = w.WindowControl(searchDepth=1, Name=ui['export_window'])
        for _ in range(25):
            if e.Exists(1):
                break
            time.sleep(1)
        if not e.Exists(0):
            self.log('导出设置窗口未出现')
            self.screenshot('export_panel_missing')
            return {'ok': False, 'error': 'export panel not shown'}
        time.sleep(2)
        texts = self.dump_export_panel(uia, e)
        blob = ' '.join(texts)
        if (re.search(self.cfg['other_resolution_pattern'], blob, re.I)
                and not re.search(self.cfg['resolution_pattern'], blob, re.I)):
            self.log('警告：导出面板显示非 %s 分辨率，拒绝点击导出并留痕' % self.cfg['resolution'])
            self.screenshot('export_resolution_mismatch')
            return {'ok': False, 'error': 'resolution mismatch', 'texts': texts[:40]}
        shot = self.screenshot('export_settings')
        ok = self.find_desc(uia, e, ui['export_ok_desc'], exact=True, depth=5, timeout=8)
        if not ok:
            self.log('未找到 %s，截图留痕，下一轮重试' % ui['export_ok_desc'])
            return {'ok': False, 'error': 'export ok button not found', 'settings_shot': shot}
        self.log('点击「导出」开始 %s 导出（码率保持默认值，不按 Enter）' % self.cfg['resolution'])
        known = [p for p, _, _ in self.mp4_list()]
        ok.Click(simulateMove=False)
        time.sleep(3)
        return {
            'ok': True, 'settings_shot': shot, 'known_before': known,
            'resolution_verified': bool(re.search(self.cfg['resolution_pattern'], blob, re.I)),
            'texts': texts[:40],
        }

    # ---- 各阶段单轮执行 ----

    def phase_watching_src(self, st, uia, CF, JC):
        cfg = self.cfg
        temps = self.uuid_temps()
        temp_bytes = sum(x[1] for x in temps)
        st['src_max_bytes'] = max(st.get('src_max_bytes', 0), temp_bytes)
        if temp_bytes > 10 * 1024 * 1024 or cfg['ui']['export_window'] in self.list_windows():
            st['seen_src_export'] = True
        st['last_src_temp_mb'] = to_mb(temp_bytes)
        st['last_check'] = now_str()
        self.log('等待源工程「%s」导出: 临时 %.1f MB | 峰值 %.1f MB' % (
            cfg['source_draft'], to_mb(temp_bytes), to_mb(st['src_max_bytes'])))

        succ = self.success_dialog(uia, CF)
        finished = self.finished_candidates(cfg['source_min_final_mb'] * 1048576)
        evidence = {'temp_mb': to_mb(temp_bytes), 'peak_mb': to_mb(st['src_max_bytes']),
                    'success_dialog': bool(succ)}
        if st.get('seen_src_export') and not temps and finished:
            p, size, _ = max(finished, key=lambda x: x[2])
            if (st.get('src_stable_size') == size and st.get('src_stable_since')
                    and time.time() - st['src_stable_since'] >= cfg['stable_seconds']):
                self.log('判定源工程导出完成：%s (%.1f MB)' % (p, to_mb(size)))
                st['src_final_path'] = p
                st['src_final_mb'] = to_mb(size)
                st['src_done_at'] = now_str()
                evidence['final_path'] = p
                self.set_phase(st, 'close_dialog', evidence=evidence)
                return
            st['src_stable_size'] = size
            if st.get('src_stable_size_prev') != size:
                st['src_stable_since'] = time.time()
                st['src_stable_size_prev'] = size
                self.log('成片候选稳定等待中: %s %.1f MB' % (p, to_mb(size)))
        else:
            st['src_stable_size'] = st['src_stable_size_prev'] = st['src_stable_since'] = None

        if succ and not temps:
            self.log('检测到导出成功弹窗且临时文件已消失')
            if finished:
                p, size, _ = max(finished, key=lambda x: x[2])
                st['src_final_path'] = p
                st['src_final_mb'] = to_mb(size)
                evidence['final_path'] = p
            st['src_done_at'] = now_str()
            self.set_phase(st, 'close_dialog', evidence=evidence)
            return

        t0 = time.mktime(time.strptime(st['started_at'], '%Y-%m-%d %H:%M:%S'))
        if time.time() - t0 > cfg['source_timeout_sec']:
            self.fail(st, 'watching_src timeout', evidence)
            return
        self.save_json(self.state_path, st)
        self.emit_receipt(st, 'pending', None, evidence)

    def phase_close_dialog(self, st, uia, CF, JC):
        ok = self.close_export_dialog(uia)
        self.log('关闭导出弹窗: %s' % ok)
        self.set_phase(st, 'close_jianying', evidence={'dialog_closed': ok})

    def phase_close_jianying(self, st, uia, CF, JC):
        ok = self.kill_jianying() if self.jianying_running() else True
        self.log('关闭剪映工程「%s」: %s' % (self.cfg['source_draft'], ok))
        if ok:
            self.set_phase(st, 'start_jianying')
        elif st.get('phase_retries', 0) > self.cfg['max_phase_retries']:
            self.fail(st, 'close_jianying failed')

    def phase_start_jianying(self, st, uia, CF, JC):
        ok = self.start_jianying()
        if ok:
            st['jianying_started_at'] = now_str()
            self.set_phase(st, 'open_target')
        elif st.get('phase_retries', 0) > 4:
            self.fail(st, 'start_jianying failed')

    def phase_open_target(self, st, uia, CF, JC):
        ok = self.open_target_draft(uia, CF, JC)
        if ok:
            st['target_opened_at'] = now_str()
            self.set_phase(st, 'start_export')
        elif st.get('phase_retries', 0) > self.cfg['max_phase_retries']:
            self.fail(st, 'open_target_draft failed')

    def phase_start_export(self, st, uia, CF, JC):
        res = self.start_export(uia)
        st['export_start'] = res
        if res and res.get('ok'):
            st['target_export_started_at'] = now_str()
            self.set_phase(st, 'watching_target', evidence=res)
        elif st.get('phase_retries', 0) > self.cfg['max_phase_retries']:
            self.fail(st, 'start_export failed: %s' % res)

    def phase_watching_target(self, st, uia, CF, JC):
        cfg = self.cfg
        temps = self.uuid_temps()
        known = set(st.get('export_start', {}).get('known_before', []))
        new_files = [(p, s, m) for p, s, m in self.mp4_list() if p not in known]
        succ = self.success_dialog(uia, CF)
        st['last_check'] = now_str()
        st['last_new_files'] = [{'path': p, 'mb': to_mb(s)} for p, s, _ in new_files]
        self.log('等待目标工程 %s 导出: 新文件 %s | 临时 %.1f MB | 成功弹窗=%s' % (
            cfg['resolution'], [os.path.basename(p) for p, _, _ in new_files],
            to_mb(sum(x[1] for x in temps)), succ))

        cand = [(p, s) for p, s, _ in new_files if s >= cfg['min_final_mb'] * 1048576]
        if cand and not temps:
            p, size = max(cand, key=lambda x: x[1])
            if (st.get('target_stable_size') == size and st.get('target_stable_since')
                    and time.time() - st['target_stable_since'] >= cfg['stable_seconds']):
                self.finish(st, p, size, succ)
                return
            if st.get('target_stable_size_prev') != size:
                st['target_stable_size'] = st['target_stable_size_prev'] = size
                st['target_stable_since'] = time.time()
                self.log('成片候选稳定等待中: %s %.1f MB' % (p, to_mb(size)))
        elif succ and cand:
            p, size = max(cand, key=lambda x: x[1])
            self.finish(st, p, size, True)
            return
        else:
            st['target_stable_size'] = st['target_stable_size_prev'] = st['target_stable_since'] = None

        t0 = time.mktime(time.strptime(st.get('target_export_started_at', now_str()), '%Y-%m-%d %H:%M:%S'))
        if time.time() - t0 > cfg['target_timeout_sec']:
            self.screenshot('target_timeout')
            self.fail(st, 'watching_target timeout')
            return
        self.save_json(self.state_path, st)
        self.emit_receipt(st, 'pending', None, evidence={
            'new_files': [os.path.basename(p) for p, _, _ in new_files],
            'temp_mb': to_mb(sum(x[1] for x in temps)), 'success_dialog': bool(succ),
        })

    def finish(self, st, path, size, succ):
        st['phase'] = 'done'
        st['done_at'] = now_str()
        st['target_final_path'] = path
        st['target_final_mb'] = to_mb(size)
        self.save_json(self.state_path, st)
        shot = self.screenshot('done')
        report = {
            'done': True, 'time': now_str(), 'project_id': self.cfg['project_id'],
            'source_draft': self.cfg['source_draft'],
            'source_final_path': st.get('src_final_path'),
            'source_final_mb': st.get('src_final_mb'),
            'source_done_at': st.get('src_done_at'),
            'target_draft': self.cfg['target_draft'],
            'resolution': self.cfg['resolution'],
            'target_final_path': path,
            'target_final_mb': st.get('target_final_mb'),
            'target_export_started_at': st.get('target_export_started_at'),
            'export_panel': st.get('export_start'),
            'success_dialog': bool(succ), 'screenshot': shot,
        }
        self.save_json(self.report_path, report)
        self.emit_receipt(st, 'done', 'none', evidence={'final_path': path, 'mb': to_mb(size)})
        self.log('全部完成：%s 成片 = %s (%.1f MB)' % (self.cfg['resolution'], path, to_mb(size)))
        self.disable_task()


PHASE_FUNCS = {
    'watching_src': Job.phase_watching_src,
    'close_dialog': Job.phase_close_dialog,
    'close_jianying': Job.phase_close_jianying,
    'start_jianying': Job.phase_start_jianying,
    'open_target': Job.phase_open_target,
    'start_export': Job.phase_start_export,
    'watching_target': Job.phase_watching_target,
}


# ---------- 配置与命令 ----------

def load_config(path):
    if not os.path.exists(path):
        raise ValueError('配置文件不存在: %s' % path)
    with open(path, encoding='utf-8') as f:
        cfg = json.load(f)
    missing = [k for k in REQUIRED_CONFIG_KEYS if not cfg.get(k)]
    if missing:
        raise ValueError('配置缺少必填字段: %s' % ', '.join(missing))
    merged = dict(DEFAULT_CONFIG)
    merged.update(cfg)
    ui = dict(DEFAULT_CONFIG['ui'])
    ui.update(cfg.get('ui') or {})
    merged['ui'] = ui
    return merged


def cmd_tick(job, phase_funcs=None):
    if not job.acquire_lock():
        job.log('上一轮仍在运行，跳过本次 tick')
        return
    funcs = phase_funcs or PHASE_FUNCS
    st = job.load_state()
    st['tick_count'] = st.get('tick_count', 0) + 1
    st['last_tick'] = now_str()
    st['pid'] = os.getpid()
    phase = st.get('phase', 'watching_src')
    if phase in TERMINAL_PHASES:
        job.log('当前阶段 %s，无需操作' % phase)
        job.save_json(job.state_path, st)
        job.release_lock()
        return
    if phase not in funcs or phase not in PHASE_SPEC:
        job.fail(st, 'unknown phase: %s' % phase)
        job.release_lock()
        return
    spec = PHASE_SPEC[phase]
    job.log('tick #%d | 阶段=%s | allowed=%s | forbidden=%s | 重试=%d' % (
        st['tick_count'], phase, ','.join(spec['allowed']), ','.join(spec['forbidden']),
        st.get('phase_retries', 0)))
    uia = CF = JC = None
    if spec['needs_uia']:
        try:
            uia, CF, JC = job.uia_init()
        except Exception as e:
            job.log('UIA 初始化失败（本轮不执行点击类动作）: %s' % e)
            job.emit_receipt(st, 'pending', 'wait_heartbeat', errors=['uia init failed: %s' % e])
            job.save_json(job.state_path, st)
            job.release_lock()
            return
    try:
        funcs[phase](job, st, uia, CF, JC)
    except Exception as e:
        job.log('阶段 %s 异常: %s' % (phase, e))
        job.log(traceback.format_exc())
        st['last_error'] = str(e)
        st['last_check'] = now_str()
        job.save_json(job.state_path, st)
        job.emit_receipt(st, 'pending', 'wait_heartbeat', errors=[str(e)])
    finally:
        job.release_lock()


def cmd_setup(job):
    pyw = job.cfg.get('pythonw')
    if not pyw or not os.path.exists(pyw):
        pyw = sys.executable
    tr = '"%s" "%s" --config "%s" --tick' % (
        pyw, os.path.abspath(__file__), os.path.abspath(job.cfg['_config_path']))
    r = subprocess.run(['schtasks', '/Create', '/TN', job.cfg['task_name'], '/SC', 'MINUTE',
                        '/MO', '1', '/TR', tr, '/F'], capture_output=True)
    job.log('注册计划任务 %s: rc=%d %s %s' % (
        job.cfg['task_name'], r.returncode, dec(r.stdout).strip(), dec(r.stderr).strip()))
    if r.returncode == 0:
        cmd_tick(job)
        return True
    return False


def cmd_doctor(job):
    """只读体检：明确区分「安装存在」与「接口可用」，绝不拿进程在当能用。"""
    cfg = job.cfg
    print('project_id   :', cfg['project_id'])
    print('state_dir    :', job.state_dir)
    print('export_dir   :', cfg['export_dir'], 'exists=', os.path.isdir(cfg['export_dir']))
    print('source_draft :', cfg['source_draft'])
    print('target_draft :', cfg['target_draft'])
    print('resolution   :', cfg['resolution'])
    print('task_name    :', cfg['task_name'])
    print('jianying_exe :', [(p, os.path.exists(p)) for p in cfg.get('jianying_exe', [])])
    print('uia_scripts  :', cfg.get('uia_scripts'), 'exists=',
          os.path.isdir(cfg.get('uia_scripts') or ''))
    print('jianying_running (仅进程状态，不代表可用):', job.jianying_running())
    print('phase        :', job.load_state().get('phase'))
    print('lock         :', 'present' if os.path.exists(job.lock_path) else 'clean')
    return True


def cmd_selftest():
    """纯本地自检：不碰剪映、不点导出，验证配置校验/独立锁/状态机/回执全链路。"""
    import tempfile
    print('== 1. 配置必填校验 ==')
    try:
        load_config(os.path.join(os.path.dirname(__file__), 'configs', 'nonexistent.json'))
        raise AssertionError('缺配置应报错')
    except ValueError as e:
        print('  OK:', e)

    print('== 2. 独立状态目录 + 锁 + 回执 + 状态机推进 ==')
    with tempfile.TemporaryDirectory() as td:
        cfg = dict(DEFAULT_CONFIG)
        cfg.update({
            'project_id': 'selftest',
            'task_name': 'JianyingHandoff_Selftest',
            'state_dir': os.path.join(td, 'state'),
            'export_dir': os.path.join(td, 'export'),
            'source_draft': 'demo_src',
            'target_draft': 'demo_target',
            'resolution': '2K',
        })
        os.makedirs(cfg['export_dir'], exist_ok=True)
        job = Job(cfg)

        steps = []
        for name in ('phase_close_dialog', 'phase_close_jianying',
                     'phase_start_jianying', 'phase_open_target', 'phase_start_export'):
            phase = job.load_state()['phase']
            def make(n):
                return lambda j, st, u, cf, jc: (steps.append(n),
                                                 j.set_phase(st, 'watching_target'))
            fake = dict(PHASE_FUNCS)
            fake[phase] = make(name)
            cmd_tick(job, fake)
        assert steps == ['phase_close_dialog', 'phase_close_jianying',
                         'phase_start_jianying', 'phase_open_target', 'phase_start_export']
        assert os.path.exists(job.receipt_path)
        with open(job.receipt_path, encoding='utf-8') as f:
            receipt = json.load(f)
        assert 'nextAction' in receipt and 'heartbeatSec' in receipt
        assert receipt['forbidden'] == ['init_uia', 'click', 'launch_app', 'kill_app']
        assert 'press_enter' in PHASE_SPEC['start_export']['forbidden']
        print('  OK: 单步推进 %d 步，统一回执 nextAction=%s' % (len(steps), receipt['nextAction']))
        print('  OK: 独立锁释放 =', not os.path.exists(job.lock_path))

    print('== 3. 失败不静默降级 ==')
    with tempfile.TemporaryDirectory() as td:
        cfg = dict(DEFAULT_CONFIG)
        cfg.update({
            'project_id': 'selftest_fail', 'task_name': 'JianyingHandoff_Selftest',
            'state_dir': os.path.join(td, 'state'), 'export_dir': os.path.join(td, 'export'),
            'source_draft': 's', 'target_draft': 't', 'resolution': '2K',
        })
        job = Job(cfg)
        st = job.load_state()
        st['phase'] = 'watching_src'
        st['started_at'] = '2000-01-01 00:00:00'
        job.save_json(job.state_path, st)
        fake = dict(PHASE_FUNCS)
        fake['watching_src'] = lambda j, s, u, cf, jc: j.phase_watching_src(s, u, cf, jc)
        cmd_tick(job, fake)
        assert job.load_state()['phase'] == 'needs_attention'
        assert os.path.exists(job.report_path)
        print('  OK: 超时进入 needs_attention 并写出报告')
    print('SELFTEST PASSED')
    return True


def main():
    ap = argparse.ArgumentParser(description='剪映导出接力看门狗（配置驱动 · 零 token）')
    ap.add_argument('--config', help='工程配置文件路径')
    ap.add_argument('--tick', action='store_true', help='单轮推进一阶段（供计划任务调用）')
    ap.add_argument('--setup', action='store_true', help='注册每分钟计划任务并跑一次 tick')
    ap.add_argument('--status', action='store_true', help='打印当前状态与回执')
    ap.add_argument('--doctor', action='store_true', help='只读体检')
    ap.add_argument('--reset', action='store_true', help='把状态重置为 watching_src（保留日志）')
    ap.add_argument('--selftest', action='store_true', help='纯本地自检，不碰剪映')
    args = ap.parse_args()

    if args.selftest:
        return 0 if cmd_selftest() else 1
    if not args.config:
        ap.error('除 --selftest 外必须提供 --config')
    cfg = load_config(args.config)
    cfg['_config_path'] = os.path.abspath(args.config)
    job = Job(cfg)
    if args.setup:
        return 0 if cmd_setup(job) else 1
    if args.doctor:
        return 0 if cmd_doctor(job) else 1
    if args.reset:
        for p in (job.state_path, job.receipt_path, job.report_path, job.lock_path):
            try:
                os.remove(p)
            except OSError:
                pass
        job.log('状态已重置（保留日志和截图）')
        return 0
    if args.status:
        print(json.dumps({'state': job.load_state(),
                          'receipt': json.load(open(job.receipt_path, encoding='utf-8'))
                          if os.path.exists(job.receipt_path) else None},
                         ensure_ascii=False, indent=2))
        return 0
    cmd_tick(job)
    return 0


if __name__ == '__main__':
    sys.exit(main())
