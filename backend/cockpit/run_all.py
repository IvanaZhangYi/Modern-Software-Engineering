"""一键启动所有后端进程（每个智能体一个独立进程），Ctrl+C 统一退出。

用法：python -m cockpit.run_all [--scenario demo] [--no-sim] [--dms [--dms-source 0]]
"""

import argparse
import os
import signal
import subprocess
import sys
import time

MODULES = [
    "cockpit.recorder",
    "cockpit.arbiter",
    "cockpit.coordinator",
    "cockpit.agents.environment",
    "cockpit.agents.safety",
    "cockpit.agents.passenger",
    "cockpit.agents.assistant",
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="baseline")
    ap.add_argument("--no-sim", action="store_true", help="不启动仿真器")
    ap.add_argument("--dms", action="store_true", help="启动摄像头驾驶员监测，仿真器不再模拟驾驶员状态")
    ap.add_argument("--dms-source", default="0", help="DMS 视频源：摄像头编号或视频文件")
    ap.add_argument("--dms-preview", action="store_true", help="DMS 弹出预览窗口")
    args = ap.parse_args()

    cmds = [[sys.executable, "-m", m] for m in MODULES]
    if args.dms:
        dms = [sys.executable, "-m", "cockpit.agents.driver_monitor", "--source", args.dms_source]
        cmds.append(dms + (["--preview"] if args.dms_preview else []))
    else:
        cmds.append([sys.executable, "-m", "cockpit.agents.driver_monitor", "--state-only"])
    if not args.no_sim:
        sim = [sys.executable, "-m", "cockpit.simulator", "--scenario", args.scenario]
        cmds.append(sim + (["--no-driver"] if args.dms else []))

    procs = []
    retries = {}
    for cmd in cmds:
        procs.append(subprocess.Popen(cmd))
        time.sleep(0.3)  # 仲裁器先于智能体就绪
    print(f"已启动 {len(procs)} 个进程，Ctrl+C 退出")

    def shutdown(*_):
        for p in procs:
            if p.poll() is not None:
                continue
            if os.name == "nt":
                p.terminate()  # Windows 不支持向子进程发 SIGINT，遗嘱消息会把状态置为离线
            else:
                p.send_signal(signal.SIGINT)
        for p in procs:
            try:
                p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                p.kill()
        sys.exit(0)

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    while True:
        for i, (p, cmd) in enumerate(zip(procs, cmds)):
            if p.poll() is None:
                continue
            now = time.monotonic()
            due, delay = retries.get(i, (0, 1))
            if now >= due:
                print(f"{cmd[2]} 退出（{p.returncode}），独立重启", flush=True)
                procs[i] = subprocess.Popen(cmd)
                retries[i] = (now + delay, min(30, delay * 2))
        time.sleep(0.5)


if __name__ == "__main__":
    main()
