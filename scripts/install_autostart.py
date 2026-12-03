# -*- coding: utf-8 -*-
"""安装「开机自检自动更新」。

装的是什么：在 Windows 启动文件夹里放一个 .vbs，开机时静默调用 scripts/autocheck.py。
  · 只有当距上次更新超过 7 天时才会真正抓取，按周正常运行的情况下它不会被触发
  · 用 VBS 是为了不弹黑窗口；用 UTF-16 保存是为了让中文路径正确
  · VBS 会自寻址：仓库文件夹被改名后，它能在上级目录里重新找到自己，不必重装

用法：
  python scripts/install_autostart.py --install     # 安装
  python scripts/install_autostart.py --status      # 查看是否已安装
  python scripts/install_autostart.py --remove      # 卸载

注意：开机自检和「每周五计划任务」是互补的两层，同时开不冲突——
      autocheck 会先判断天数，计划任务刚跑过的话它不会再跑一次。
"""
import os, sys, shutil, subprocess, argparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VBS_NAME = 'hotspot-radar-autocheck.vbs'
STARTUP = os.path.join(os.environ.get('APPDATA', ''), 'Microsoft', 'Windows',
                       'Start Menu', 'Programs', 'Startup')
VBS_PATH = os.path.join(STARTUP, VBS_NAME)
TASK_NAME = 'HotspotRadarWeekly'


def find_python():
    """优先用系统安装的 Python，而不是工具链自带的私有解释器。

    sys.executable 在 WorkBuddy / 虚拟环境里指向内部路径，卸载工具后会失效，
    而开机自检是要长期跑的东西，必须绑到一个稳定的解释器上。
    """
    la = os.environ.get('LOCALAPPDATA', '')
    for v in ('314', '313', '312', '311'):
        cand = os.path.join(la, 'Programs', 'Python', f'Python{v}', 'python.exe')
        if os.path.exists(cand):
            return cand
    return sys.executable


def vbs_content():
    """生成 VBS 内容：先试记录路径，找不到就去上级目录里找真正的仓库。

    为什么不能写死路径：
      这个脚本装在启动文件夹里，路径一写死，仓库文件夹一改名（或搬到别的盘）它就
      静默失效——文件开头是 On Error Resume Next，连报错都不会留下。
      实测：把「B站热点」改名成「热点」后，原版 VBS 会一声不响地永远不再自检，
      而日志里只会留下「上次更新距今 N 天」，看不出是启动项坏了。
      所以加一层自寻址：按上级目录逐个看，谁下面有 scripts\\autocheck.py 就是它。
    """
    py = find_python()
    # 上级目录本身 + 再上一层，覆盖「改名」和「往上挪一级」两种情况
    cands = []
    for c in (os.path.dirname(ROOT), os.path.dirname(os.path.dirname(ROOT))):
        if c and c not in cands:
            cands.append(c)
    arr = ', '.join('"%s"' % c for c in cands)
    lines = [
        "' hotspot-radar autocheck (silent; relocates itself if the folder was renamed)",
        'On Error Resume Next',
        'Dim fso, sh, root, base, f, py',
        'Set fso = CreateObject("Scripting.FileSystemObject")',
        'Set sh  = CreateObject("WScript.Shell")',
        '',
        "' 1) 安装时记录的路径",
        'root = "%s"' % ROOT,
        'If Not fso.FileExists(root & "\\scripts\\autocheck.py") Then root = ""',
        '',
        "' 2) 文件夹被改名/移动过：去上级目录里找带 scripts\\autocheck.py 的那一个",
        'If root = "" Then',
        '  For Each base In Array(%s)' % arr,
        '    If fso.FolderExists(base) Then',
        '      For Each f In fso.GetFolder(base).SubFolders',
        '        If fso.FileExists(f.Path & "\\scripts\\autocheck.py") Then',
        '          root = f.Path',
        '          Exit For',
        '        End If',
        '      Next',
        '    End If',
        '    If root <> "" Then Exit For',
        '  Next',
        'End If',
        'If root = "" Then WScript.Quit',
        '',
        'py = "%s"' % py,
        'If Not fso.FileExists(py) Then py = "python"',
        'sh.CurrentDirectory = root',
        'sh.Run """" & py & """ """ & root & "\\scripts\\autocheck.py""", 0, False',
    ]
    return '\r\n'.join(lines) + '\r\n'


def do_install():
    if not os.path.isdir(STARTUP):
        print(f'找不到启动文件夹：{STARTUP}')
        return 1
    logs = os.path.join(ROOT, 'logs')
    os.makedirs(logs, exist_ok=True)
    # utf-16 带 BOM，保证中文路径在 WSH 里正确解析
    tmp = os.path.join(logs, '_autocheck.vbs')
    with open(tmp, 'w', encoding='utf-16', newline='') as f:
        f.write(vbs_content())
    try:
        shutil.copy2(tmp, VBS_PATH)
    except PermissionError:
        print('写入启动文件夹被拒绝。请手动把下面这个文件复制到：')
        print(f'  {STARTUP}')
        print(f'  {tmp}')
        return 1
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    print('已安装开机自检')
    print(f'  启动项：{VBS_PATH}')
    print(f'  行为：开机时检查，距上次更新 ≥7 天才自动跑一次')
    print(f'  日志：{os.path.join(ROOT, "logs", "auto_update.log")}')
    return 0


def do_status():
    ok = True
    if os.path.exists(VBS_PATH):
        print(f'开机自检：已安装（{VBS_NAME}）')
    else:
        print('开机自检：未安装')
        ok = False
    r = subprocess.run(['schtasks', '/Query', '/TN', TASK_NAME],
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    if r.returncode == 0:
        print(f'定时任务：已注册（{TASK_NAME}）')
    else:
        print(f'定时任务：未注册（可选，用 python scripts/setup_schedule.py 注册）')
    return 0 if ok else 1


def do_remove():
    if os.path.exists(VBS_PATH):
        os.remove(VBS_PATH)
        print('已移除开机自检')
    else:
        print('开机自检本来就没装')
    return 0


def main():
    ap = argparse.ArgumentParser(description='安装/卸载开机自检自动更新')
    g = ap.add_mutually_exclusive_group()
    g.add_argument('--install', action='store_true')
    g.add_argument('--status', action='store_true')
    g.add_argument('--remove', action='store_true')
    args = ap.parse_args()

    if args.status:
        return do_status()
    if args.remove:
        return do_remove()
    return do_install()


if __name__ == '__main__':
    sys.exit(main())
