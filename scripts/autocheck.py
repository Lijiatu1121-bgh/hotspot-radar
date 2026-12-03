# -*- coding: utf-8 -*-
"""开机自检：距上次更新超过 N 天时，自动补跑一次完整更新。

为什么需要它：
  Windows 计划任务（每周五 09:00）只在电脑开机时触发。如果那个时间点电脑是关的，
  这一周就漏了，而且不会有任何提示。这个脚本放在「启动」文件夹里，每次开机检查一次：
  只有在确实超过 N 天没更新时才动手，按周正常跑的情况下它永远不会触发，不重复抓取。

两种「该干活」的情形，处理方式不同：
  · 数据过期（≥ N 天）      → 完整更新：抓取 + 建站 + 推送
  · 有报告但没发布出去      → 只补发布：不重新抓取，直接建站 + 提交 + 推送
  第二种是补漏用的。生成（run_all.py）和发布（update.py）是两件事，只跑了前者的话
  报告会一直躺在本地，站点停在旧数据上，看起来却「像刚更新过」。

设计取舍：
  · 开机后网络往往还没就绪，所以先做连通性探测，失败则退避重试（最多 5 次 / 每次 30 秒）
  · 用锁文件避免计划任务和开机自检同时跑
  · 全程写日志到 logs/auto_update.log，静默运行不打扰用户；失败不弹窗，只记日志
"""
import os, sys, time, json, socket, datetime, subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGDIR = os.path.join(ROOT, 'logs')
LOG = os.path.join(LOGDIR, 'auto_update.log')
LOCK = os.path.join(LOGDIR, '.running')
MIN_DAYS = 7          # 超过这么多天没更新才补跑
NET_RETRIES = 5       # 开机后等网络的最大重试次数
NET_WAIT = 30         # 每次重试间隔（秒）


def log(msg):
    os.makedirs(LOGDIR, exist_ok=True)
    line = f'[{datetime.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}\n'
    with open(LOG, 'a', encoding='utf-8') as f:
        f.write(line)


def gitq(*args, timeout=120):
    """跑一条 git 命令，返回 (退出码, 标准输出)。git 不存在时给 (1, '')。"""
    try:
        r = subprocess.run(['git', *args], cwd=ROOT, capture_output=True,
                           text=True, encoding='utf-8', errors='replace',
                           timeout=timeout)
        return r.returncode, (r.stdout or '').strip()
    except Exception:
        return 1, ''


def unpublished(batch):
    """最新批次是否只停在本地、还没真正发布出去。返回原因列表，空列表表示已发布。

    为什么必须单独判断：
      这里原来只看「本地最新批次目录」，于是「生成了但没推送」和「真没新数据」
      被当成同一件事。结果是自检一直判定「刚更新过，跳过」，站点却停在旧批次上，
      而且只要不手动跑 update.py 就永远不会自愈。实测已发生两次（11-20、11-27）。
      所以额外查三件事：批次目录进没进 git、docs 里有没有对应产物、有没有未推送的提交。
    """
    if not batch:
        return []
    why = []
    for ch in ('bilibili', 'zhihu', 'github'):
        if not os.path.isdir(os.path.join(ROOT, ch, 'reports', batch)):
            continue
        if gitq('ls-files', '--error-unmatch', f'{ch}/reports/{batch}')[0] != 0:
            why.append(f'{ch} 报告未提交')
        if not os.path.isdir(os.path.join(ROOT, 'docs', ch, batch)):
            why.append(f'{ch} 站点未生成')

    # 「已提交但没推」需要知道远端真实位置，先尽力拉一次；拉不到就按本地引用判，宁可漏判不漏推
    gitq('fetch', 'origin', '-q', timeout=90)
    code, out = gitq('rev-list', '--count', 'origin/main..HEAD')
    if code == 0 and out.isdigit() and int(out) > 0:
        why.append(f'有 {out} 个提交未推送')
    return why


def latest_batch():
    """返回 (批次名, 日期对象)；没有任何报告时返回 (None, None)。"""
    best = None
    for ch in ('bilibili', 'zhihu', 'github'):
        d = os.path.join(ROOT, ch, 'reports')
        if not os.path.isdir(d):
            continue
        for name in os.listdir(d):
            m = name[:10]
            if len(m) == 10 and m[4] == '-' and m[7] == '-':
                if best is None or name > best:
                    best = name
    if not best:
        return None, None
    try:
        return best, datetime.date.fromisoformat(best[:10])
    except ValueError:
        return best, None


def net_ready():
    """轻量连通性探测：能连上 B站 的 443 端口就认为网络可用。"""
    for host in ('api.bilibili.com', 'www.baidu.com'):
        try:
            socket.create_connection((host, 443), timeout=8).close()
            return True
        except OSError:
            continue
    return False


def main():
    os.makedirs(LOGDIR, exist_ok=True)

    if os.path.exists(LOCK):
        try:
            age = time.time() - os.path.getmtime(LOCK)
            if age < 3600:
                log('已有实例在运行（锁文件 <1 小时），本次跳过')
                return 0
        except OSError:
            pass

    batch, bdate = latest_batch()
    if bdate is None:
        log(f'没有找到历史报告，直接执行首次更新（batch={batch}）')
        mode = 'full'
    else:
        days = (datetime.date.today() - bdate).days
        if days >= MIN_DAYS:
            mode = 'full'
            log(f'最新批次 {batch}，距今 {days} 天，阈值 {MIN_DAYS} 天 → 需要更新')
        else:
            pending = unpublished(batch)
            if not pending:
                log(f'最新批次 {batch}，距今 {days} 天，阈值 {MIN_DAYS} 天 → 跳过')
                return 0
            mode = 'publish'
            log(f'最新批次 {batch}，距今 {days} 天不到阈值，但没发布出去'
                f'（{"；".join(pending)}）→ 只补发布，不重复抓取')

    # 等网络就绪再跑，避免开机瞬间抓取全失败
    for i in range(NET_RETRIES):
        if net_ready():
            break
        log(f'网络未就绪，{(i+1)*NET_WAIT}s 后重试（{i+1}/{NET_RETRIES}）')
        time.sleep(NET_WAIT)
    else:
        log('网络始终未就绪，放弃本次自动更新（下次开机会再试）')
        return 1

    open(LOCK, 'w').close()
    label = '补发布' if mode == 'publish' else '自动更新'
    cmd = [sys.executable, os.path.join(ROOT, 'scripts', 'update.py')]
    if mode == 'publish':
        cmd.append('--publish-only')          # 不重复抓取，只把已有报告建站、提交、推送
    try:
        log(f'开始{label}…')
        r = subprocess.run(
            cmd, cwd=ROOT, capture_output=True, text=True,
            encoding='utf-8', errors='replace', timeout=1800)
        tail = (r.stdout or '').strip().splitlines()[-15:]
        for line in tail:
            log('  ' + line)
        if r.returncode == 0:
            log(f'{label}完成')
            return 0
        log(f'{label}失败，退出码 {r.returncode}：{(r.stderr or "")[:300]}')
        return 1
    except subprocess.TimeoutExpired:
        log(f'{label}超时（>30 分钟），已放弃')
        return 1
    except Exception as e:
        log(f'{label}异常：{e}')
        return 1
    finally:
        try:
            os.remove(LOCK)
        except OSError:
            pass


if __name__ == '__main__':
    sys.exit(main())
