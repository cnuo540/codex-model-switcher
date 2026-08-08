"""模型切换器启动器：隐藏窗口调用 runtime python 启动 GUI。
打包为单文件 EXE（--noconsole），双击直接打开切换器界面，无命令窗口。"""
import os
import subprocess
import sys

PROJECT_DIR = r"C:\Users\86136\Documents\Codex\2026-08-04\new-chat-11\outputs\codex-model-switcher"


def _app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def _pick(base: str):
    py = os.path.join(base, "runtime", "python", "python.exe")
    if not os.path.exists(py):
        py = os.path.join(os.path.expanduser("~"), ".cache", "codex-runtimes",
                          "codex-primary-runtime", "dependencies", "python", "python.exe")
    script = os.path.join(base, "codex_switcher.py")
    if not os.path.exists(script):
        base = PROJECT_DIR
        py = os.path.join(base, "runtime", "python", "python.exe")
        script = os.path.join(base, "codex_switcher.py")
    return py, script


def main():
    base = _app_dir()
    py, script = _pick(base)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    try:
        subprocess.Popen([py, script, "gui"], creationflags=flags)
    except Exception:
        subprocess.Popen(["python", script, "gui"])


if __name__ == "__main__":
    main()
