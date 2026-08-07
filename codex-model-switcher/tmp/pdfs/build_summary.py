# -*- coding: utf-8 -*-
"""生成《Codex 模型切换器 排查经验总结》PDF"""
import os
import re

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    BaseDocTemplate, Frame, PageTemplate, Paragraph, Spacer, Table, TableStyle,
    HRFlowable, KeepTogether,
)

BASE = r"C:\Users\86136\Documents\Codex\2026-08-04\new-chat-11\outputs\codex-model-switcher"
FONTS = r"C:\Windows\Fonts"
OUT = os.path.join(BASE, "模型切换器排查经验总结.pdf")
TMP = os.path.join(BASE, "tmp", "pdfs")

# ---------- fonts ----------
pdfmetrics.registerFont(TTFont("Deng", os.path.join(FONTS, "Deng.ttf")))
pdfmetrics.registerFont(TTFont("Deng-Bold", os.path.join(FONTS, "Dengb.ttf")))
pdfmetrics.registerFont(TTFont("Deng-Light", os.path.join(FONTS, "Dengl.ttf")))
pdfmetrics.registerFont(TTFont("Consolas", os.path.join(FONTS, "consola.ttf")))
pdfmetrics.registerFont(TTFont("Consolas-Bold", os.path.join(FONTS, "consolab.ttf")))
pdfmetrics.registerFontFamily("Deng", normal="Deng", bold="Deng-Bold",
                              italic="Deng", boldItalic="Deng-Bold")

# ---------- palette ----------
NAVY = colors.HexColor("#1F4E79")
BLUE = colors.HexColor("#2E74B5")
LIGHT = colors.HexColor("#EEF3F8")
CODE_BG = colors.HexColor("#F5F6F8")
GRAY = colors.HexColor("#595959")
LINE = colors.HexColor("#C9D6E4")
OK = colors.HexColor("#1E7145")

PAGE_W, PAGE_H = A4
M = 16 * mm

# ---------- styles ----------
S = {}
S["title"] = ParagraphStyle("title", fontName="Deng-Bold", fontSize=21, leading=28,
                            textColor=NAVY, alignment=TA_LEFT)
S["subtitle"] = ParagraphStyle("subtitle", fontName="Deng", fontSize=11, leading=17,
                               textColor=GRAY)
S["h1"] = ParagraphStyle("h1", fontName="Deng-Bold", fontSize=14, leading=20,
                         textColor=NAVY, spaceBefore=14, spaceAfter=7)
S["h2"] = ParagraphStyle("h2", fontName="Deng-Bold", fontSize=11.5, leading=17,
                         textColor=BLUE, spaceBefore=9, spaceAfter=4)
S["body"] = ParagraphStyle("body", fontName="Deng", fontSize=10.5, leading=16.5,
                           textColor=colors.HexColor("#222222"), alignment=TA_LEFT)
S["body2"] = ParagraphStyle("body2", parent=S["body"], spaceAfter=3)
S["li"] = ParagraphStyle("li", parent=S["body"], leftIndent=14, spaceAfter=2.5,
                         bulletIndent=2)
S["li2"] = ParagraphStyle("li2", parent=S["body"], leftIndent=16, spaceAfter=2,
                          bulletIndent=4)
S["code"] = ParagraphStyle("code", fontName="Consolas", fontSize=9, leading=13.5,
                           textColor=colors.HexColor("#1A1A1A"))
S["codecjk"] = ParagraphStyle("codecjk", fontName="Deng", fontSize=9, leading=13.5,
                              textColor=colors.HexColor("#1A1A1A"))
S["cell"] = ParagraphStyle("cell", fontName="Deng", fontSize=9.5, leading=14.5,
                           textColor=colors.HexColor("#222222"))
S["cellb"] = ParagraphStyle("cellb", fontName="Deng-Bold", fontSize=9.5, leading=14.5,
                            textColor=colors.white)
S["foot"] = ParagraphStyle("foot", fontName="Deng", fontSize=8.5, leading=11,
                           textColor=GRAY)

CJK_RE = re.compile(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]")


def esc(t):
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def P(text, style="body", **kw):
    if isinstance(style, ParagraphStyle):
        return Paragraph(text, style, **kw)
    return Paragraph(text, S[style], **kw)


def code_block(lines):
    """代码块：含中文的行用中文字体，其余用 Consolas。"""
    rows = []
    for ln in lines:
        st = S["code"] if not CJK_RE.search(ln) else S["codecjk"]
        rows.append([Paragraph(esc(ln), st)])
    t = Table(rows, colWidths=[PAGE_W - 2 * M - 18])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), CODE_BG),
        ("LEFTPADDING", (0, 0), (-1, -1), 9),
        ("RIGHTPADDING", (0, 0), (-1, -1), 9),
        ("TOPPADDING", (0, 0), (-1, -1), 2.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
        ("LINEBELOW", (0, 0), (-1, -2), 0.4, LINE),
    ]))
    return t


def h1(text):
    return [HRFlowable(width="100%", thickness=1.6, color=NAVY, spaceBefore=10,
                       spaceAfter=0),
            Paragraph(text, S["h1"])]


def bullet(text, style="li", char="•"):
    return Paragraph('<font name="Deng-Bold" color="#2E74B5">%s</font>  %s'
                     % (char, text), S[style])


def info_table(rows, widths, header=None):
    data = []
    if header:
        data.append([Paragraph(h, S["cellb"]) for h in header])
    for r in rows:
        data.append([Paragraph(c, S["cell"]) for c in r])
    t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), NAVY) if header else ("BACKGROUND", (0, 0), (-1, -1), LIGHT),
        ("GRID", (0, 0), (-1, -1), 0.5, LINE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]
    if header:
        for i in range(1, len(data)):
            if i % 2 == 0:
                style.append(("BACKGROUND", (0, i), (-1, i), LIGHT))
    t.setStyle(TableStyle(style))
    return t


class NumberedCanvas(Canvas):
    """两遍绘制，让页脚显示正确的总页数。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.setFont("Deng", 8.5)
            self.setFillColor(GRAY)
            self.drawString(M, 12 * mm, "Codex 模型切换器 · 排查经验总结")
            self.drawRightString(PAGE_W - M, 12 * mm,
                                 "第 %d 页 / 共 %d 页" % (self._pageNumber, total))
            self.setStrokeColor(LINE)
            self.setLineWidth(0.5)
            self.line(M, 15 * mm, PAGE_W - M, 15 * mm)
            super().showPage()
        super().save()


# ================= 内容 =================
story = []

# --- 标题区 ---
story.append(Paragraph("Codex 模型切换器", S["title"]))
story.append(Paragraph("故障排查与修复经验总结", S["title"]))
story.append(Spacer(1, 4))
story.append(Paragraph(
    "项目：codex-model-switcher（Codex 模型热切换工具 · 本地聚合代理版）　"
    "日期：2026-08-07　环境：Windows 11 23H2（22631）", S["subtitle"]))
story.append(Spacer(1, 4))
story.append(HRFlowable(width="100%", thickness=2.2, color=NAVY, spaceBefore=2,
                        spaceAfter=2))

# --- 一、背景与问题现象 ---
story += h1("一、背景与问题现象")
story.append(P(
    "codex-model-switcher 是部署在本地（127.0.0.1:15722）的聚合 Router + Web 管理界面工具："
    "Codex 桌面端通过 <b>model_catalog</b> 下拉选择槽位模型，请求统一发往本地 Router，"
    "Router 按槽位转发到真实上游（DeepSeek / Agnes 等）。配套提供两个启动器："
    "「启动模型切换器.bat」（Web 界面）与「启动聚合路由.bat」（后台 Router），"
    "二者均通过 VBS 脚本以隐藏窗口方式拉起 Python。", S["body2"]))
story.append(P("本次遇到两个问题：", S["body2"]))
story.append(info_table(
    [["现象 1", "双击「启动模型切换器.bat」后没有任何反应：无窗口、无浏览器弹出、无报错提示。",
      "启动链路"],
     ["现象 2", "Codex 桌面端请求 Router 时返回 415 Unsupported Media Type："
       "「收到 zstd 压缩请求体，但未安装 zstandard 库。请执行：pip install zstandard」"
       "（url: http://127.0.0.1:15722/v1/responses）。",
      "依赖缺失"]],
    [22 * mm, 118 * mm, 24 * mm], header=["编号", "现象描述", "初步判断"]))

# --- 二、架构与启动链路 ---
story += h1("二、架构与启动链路")
story.append(P("先还原两条启动链路，再逐环验证，是本次排查的主线。", S["body2"]))
story.append(code_block([
    "Web 界面 : 启动模型切换器.bat  ->  wscript.exe switcher-gui.vbs  ->  python codex_switcher.py gui",
    "后台路由 : 启动聚合路由.bat    ->  wscript.exe router-silent.vbs  ->  python codex_switcher.py router --start",
    "",
    "codex_switcher.py 中的两个关键点：",
    "  第 49 行  import tomllib            # 标准库，仅 Python 3.11+ 存在",
    "  第 83 行  try: import zstandard     # 可选依赖，失败时置为 None（静默）",
    "",
    "Router 每次请求都会解压 body；若 _zstd 为 None 且 Content-Encoding 为 zstd，",
    "直接返回 415 并提示安装 zstandard。",
]))
story.append(Spacer(1, 4))

# --- 三、排查过程 ---
story += h1("三、排查过程（方法论）")
steps = [
    ("Step 1 · 还原启动链路，逐环验证",
     "确认 bat -> wscript -> VBS -> python 链条中各环节是否执行：wscript 退出码为 0，"
     "VBS 无报错，但 python 进程从未出现，问题锁定在 VBS 拉起 Python 这一环。"),
    ("Step 2 · 验证各候选 Python 解释器",
     "启动器硬编码的 %USERPROFILE%\\.cache\\codex-runtimes\\...\\python.exe 在本机不存在"
     "（那是构建沙箱的路径）；逐一实测本机候选："),
]
for t_, d_ in steps:
    story.append(bullet("<b>%s</b>　%s" % (t_, d_), "body2", "▶"))
story.append(Spacer(1, 2))
story.append(info_table(
    [["py -3.11", "失败", "py 启动器找不到该版本（uv 版 3.11 未注册到 py 启动器）"],
     ["Python 3.9（系统注册版）", "崩溃", "import tomllib -> ModuleNotFoundError（tomllib 是 3.11+ 标准库）"],
     ["hermes venv 3.11.15", "正常", "codex_switcher.py gui 冒烟测试通过，HTTP 服务正常启动"],
     ["uv 托管 CPython 3.11.15", "正常", "完整安装，可独立复制使用"]],
    [62 * mm, 18 * mm, 84 * mm], header=["候选解释器", "结果", "说明"]))
story.append(Spacer(1, 4))
steps2 = [
    ("Step 3 · 排除“会话环境坏了”的误判",
     "在 agent 会话中 wscript/cscript 执行任何 VBS 都报“内存资源不足”，一度误判为 WSH 损坏。"
     "改用计划任务在用户真实会话中运行同一个最小 VBS，结果正常——证明 WSH 本身没问题，"
     "是排查环境与用户环境存在差异。"),
    ("Step 4 · 关键对照实验：裸命令 python 的解析差异",
     "同一环境下：cmd 中裸 python 解析为 hermes venv 3.11.15；而 VBS 的 WScript.Shell.Run "
     "解析为 Python 3.9。原因是 ws.Run 走 CreateProcess 解析（会命中 App Paths 注册表别名），"
     "与 cmd 的 PATH 顺序解析结果不同。"),
    ("Step 5 · 确认静默失败机制",
     "VBS 以隐藏窗口（window style 0）启动、不等待、不捕获输出，Python 秒退后无任何痕迹，"
     "表现为“双击无反应”。"),
]
for t_, d_ in steps2:
    story.append(bullet("<b>%s</b>　%s" % (t_, d_), "body2", "▶"))

# --- 四、根因分析 ---
story += h1("四、根因分析")
story.append(Paragraph("根因 1：双击启动器无反应", S["h2"]))
story.append(code_block([
    "硬编码沙箱路径不存在（%USERPROFILE%\\.cache\\codex-runtimes\\...\\python.exe）",
    "   -> 回退为裸命令 python",
    "   -> WScript.Shell.Run 将裸 python 解析到 Python 3.9（App Paths 别名）",
    "   -> codex_switcher.py 第 49 行 import tomllib 失败，进程秒退",
    "   -> VBS 隐藏窗口 + 不等待 + 不捕获输出 = 完全静默",
]))
story.append(Spacer(1, 4))
story.append(Paragraph("根因 2：415 Unsupported Media Type（zstd）", S["h2"]))
story.append(code_block([
    "Router 进程运行在项目指定的 Python 上，但该解释器未安装 zstandard",
    "   -> 模块加载时 try import 失败，_zstd 置为 None",
    "   -> 收到 zstd 压缩请求体时返回 415 提示安装",
    "   -> import 发生在模块加载期：装完库后不重启 Router 仍不生效",
]))

# --- 五、解决方案 ---
story += h1("五、解决方案")
story.append(Paragraph("方案 1：为项目内置独立 Python 运行时", S["h2"]))
story.append(P(
    "本机 uv 目录下已有完整 CPython 3.11.15（含 python.exe / pythonw.exe / DLLs / Lib / "
    "vcruntime 等，共 82MB）。将其复制进项目作为自带运行时，启动器优先使用，"
    "使项目不再依赖系统 Python 环境：", S["body2"]))
story.append(code_block([
    "cp -r %APPDATA%\\uv\\python\\cpython-3.11.15-windows-x86_64-none  runtime\\python",
    "runtime\\python\\python.exe --version        # Python 3.11.15",
    "runtime\\python\\python.exe -c \"import sys; print(sys.prefix)\"   # 指向项目内路径",
    "",
    "# 三个启动器统一改为按序探测：",
    "#   1) runtime\\python\\python.exe（项目自带，推荐）",
    "#   2) %USERPROFILE%\\.cache\\codex-runtimes\\...（旧构建环境路径，保留兜底）",
    "#   3) python（系统 PATH）",
]))
story.append(Spacer(1, 4))
story.append(Paragraph("方案 2：安装 zstandard 到正确的 Python", S["h2"]))
story.append(P(
    "zstandard 必须装进<b>运行 Router 的解释器</b>（即项目自带 runtime\\python），"
    "装到系统 Python 或其他环境均无效。安装前需先删除复制带来的 PEP 668 "
    "“外部托管”标记（EXTERNALLY-MANAGED），否则 pip 拒绝安装：", S["body2"]))
story.append(code_block([
    "del runtime\\python\\Lib\\EXTERNALLY-MANAGED      # 移除 uv 托管标记（副本归项目所有）",
    "runtime\\python\\python.exe -m pip install zstandard    # 装好后为 0.25.0",
    "",
    "# 安装完成后必须重启 GUI 与 Router（模块级 import 缓存了 _zstd = None）",
]))
story.append(Spacer(1, 4))

# --- 六、验证结果 ---
story += h1("六、验证结果")
story.append(info_table(
    [["计划任务模拟双击「启动模型切换器.bat」", "通过", "GUI 进程正常拉起，HTTP 200，/api/state 返回真实槽位数据"],
     ["启动聚合路由.bat（router-silent.vbs）", "通过", "Router 正常监听 127.0.0.1:15722"],
     ["项目自带 Python 独立性", "通过", "sys.executable / sys.prefix 均指向 runtime\\python"],
     ["zstd 压缩请求体（修复后）", "通过", "不再返回 415，正常解压（400 invalid_json 为故意发送的非法 JSON，用于避免真实上游调用）"],
     ["测试进程 / 计划任务 / 临时文件", "已清理", "机器恢复原状，仅保留运行中的 GUI + Router"]],
    [62 * mm, 17 * mm, 85 * mm], header=["验证项", "结果", "说明"]))

# --- 七、经验教训 ---
story += h1("七、经验教训")
lessons = [
    ("启动器路径不要硬编码构建环境",
     "硬编码 %USERPROFILE%\\.cache\\codex-runtimes\\... 这类沙箱路径，换机器必然失效。"
     "应优先使用脚本自身所在目录的相对路径（bat 的 %~dp0、VBS 的 ScriptFullName 所在目录），"
     "再逐级回退。"),
    ("隐藏窗口启动 = 静默失败黑洞",
     "VBS 用窗口样式 0 启动且不重定向输出，子进程任何报错都不可见。"
     "排查此类启动器问题时，要么先改成可见窗口/输出重定向到日志，要么直接手动执行其命令验证。"),
    ("裸命令 python 的解析结果因宿主而异",
     "cmd、WScript.Shell.Run（CreateProcess）、py 启动器对裸命令 python 的解析并不一致："
     "本次 ws.Run 命中 App Paths 别名解析到 Python 3.9，而 cmd 解析到 3.11。"
     "生产启动器应始终使用完整路径，避免依赖解析顺序。"),
    ("判断“环境坏了”前先排除会话差异",
     "agent 会话里 WSH 报“内存资源不足”，差点误判为系统 WSH 损坏；"
     "用计划任务在用户真实会话里对照运行同一脚本，立刻排除误判。"
     "跨环境排查时，结论必须回到目标环境复现确认。"),
    ("可选依赖 import 失败要显式处理",
     "try import zstandard 静默置 None 的设计让故障只能靠运行时 415 暴露。"
     "至少应在启动日志中打印缺失的可选依赖，并在文档中说明安装位置与重启要求。"),
    ("常驻进程装完依赖必须重启",
     "模块级 import 的依赖在进程启动时已缓存；pip 安装后不重启 Router/GUI 不生效，"
     "这本身也是本次 415 的复现条件之一。"),
]
for i, (t_, d_) in enumerate(lessons, 1):
    story.append(bullet("<b>%d. %s</b>　%s" % (i, t_, d_), "body2", "•"))

# --- 八、常用命令速查 ---
story += h1("八、附录：常用命令速查")
story.append(code_block([
    "runtime\\python\\python.exe codex_switcher.py gui                 # 启动 Web 界面",
    "runtime\\python\\python.exe codex_switcher.py router --start      # 启动 Router",
    "runtime\\python\\python.exe codex_switcher.py router --stop       # 停止 Router",
    "runtime\\python\\python.exe -m pip install <包名>                 # 为项目运行时装依赖",
    "runtime\\python\\python.exe --version                             # 查看运行时版本",
]))

# ================= 组装 =================
os.makedirs(TMP, exist_ok=True)

doc = BaseDocTemplate(OUT, pagesize=A4, leftMargin=M, rightMargin=M,
                      topMargin=18 * mm, bottomMargin=20 * mm,
                      title="Codex 模型切换器 排查经验总结", author="Kun")
frame = Frame(M, 20 * mm, PAGE_W - 2 * M, PAGE_H - 38 * mm, id="main",
              leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
doc.addPageTemplates([PageTemplate(id="page", frames=[frame])])
doc.build(story, canvasmaker=NumberedCanvas)
print("OK ->", OUT)
