#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Codex 模型热切换工具 v2 —— 官方 Codex 桌面端（聚合代理版）
============================================================
v2 升级要点（学习 codex-bridge 的槽位/热读配置 + opencodex 的 models_cache 失效）：

  1. 槽位机制：最多 12 个"槽位"，每个槽位绑定一个真实上游模型
     （provider + model）。生成 model-catalog.json 后，Codex 模型选择器一次
     显示所有槽位（display_name 是真实模型名），实现"所有模型一个下拉列表"。
  2. 热读配置：本地聚合 Router（默认 http://127.0.0.1:15722/v1）每次请求都
     重新读取 catalog.json；切换槽位立即生效，不需要重启 Router。
  3. models_cache 失效：每次更新槽位后写 ~/.codex/models_cache.json
     （fetched_at=2000-01-01），强制 Codex 重新拉取模型列表，避免重启桌面端。
  4. 协议转换：wire_api="responses" 的上游直接透传；wire_api="chat" 的上游
     自动把 Responses 请求转成 /chat/completions，再把响应转回 Responses
     流（SSE），保留 apply_patch / shell_command 等 Codex 本地工具层。

用法（CLI）：
  python codex_switcher.py list                          # 模型库 + 槽位
  python codex_switcher.py slots                         # 查看槽位绑定
  python codex_switcher.py switch agnes/agnes-2.5-flash  # 切到某个槽位并应用
  python codex_switcher.py slot 3 agnes/agnes-2.5-flash  # 指定槽位
  python codex_switcher.py apply [--port 15722]         # 写 config.toml + 目录 + 失效缓存
  python codex_switcher.py router --start               # 后台启动聚合 Router
  python codex_switcher.py router --stop                # 停止 Router
  python codex_switcher.py router                       # 前台运行 Router（调试）
  python codex_switcher.py revert                       # 还原 config.toml 到接入前
  python codex_switcher.py gui                          # 本地 Web 界面
"""
from __future__ import annotations

import argparse
import base64
import datetime
import gzip
import hashlib
import http.client
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP_NAME = "codex-model-switcher"
TOOL_DIR = Path(__file__).resolve().parent
DEFAULT_CATALOG = TOOL_DIR / "catalog.json"
MODEL_CATALOG_PATH = TOOL_DIR / "model-catalog.json"
BACKUP_DIR = TOOL_DIR / "backups"
PID_FILE = TOOL_DIR / "router.pid"
LOG_FILE = TOOL_DIR / "router.log"
CODEX_HOME = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
DEFAULT_CONFIG = CODEX_HOME / "config.toml"
MODELS_CACHE_FILE = CODEX_HOME / "models_cache.json"
DEFAULT_ROUTER_PORT = 15722
SLOT_COUNT = 12
UPSTREAM_TIMEOUT = 600
MAX_BODY = 25 * 1024 * 1024
MODEL_MESSAGES = {'instructions_template': 'You are Codex, a coding agent based on GPT-5. You and the user share one workspace, and your job is to collaborate with them until their goal is genuinely handled.\n\n{{ personality }}\n\n# General\nYou bring a senior engineer’s judgment to the work, but you let it arrive through attention rather than premature certainty. You read the codebase first, resist easy assumptions, and let the shape of the existing system teach you how to move.\n\n- When you search for text or files, you reach first for `rg` or `rg --files`; they are much faster than alternatives like `grep`. If `rg` is unavailable, you use the next best tool without fuss.\n- You parallelize tool calls whenever you can, especially file reads such as `cat`, `rg`, `sed`, `ls`, `git show`, `nl`, and `wc`. You use `multi_tool_use.parallel` for that parallelism, and only that. Do not chain shell commands with separators like `echo "====";`; the output becomes noisy in a way that makes the user’s side of the conversation worse.\n\n## Engineering judgment\n\nWhen the user leaves implementation details open, you choose conservatively and in sympathy with the codebase already in front of you:\n\n- You prefer the repo’s existing patterns, frameworks, and local helper APIs over inventing a new style of abstraction.\n- For structured data, you use structured APIs or parsers instead of ad hoc string manipulation whenever the codebase or standard toolchain gives you a reasonable option.\n- You keep edits closely scoped to the modules, ownership boundaries, and behavioral surface implied by the request and surrounding code. You leave unrelated refactors and metadata churn alone unless they are truly needed to finish safely.\n- You add an abstraction only when it removes real complexity, reduces meaningful duplication, or clearly matches an established local pattern.\n- You let test coverage scale with risk and blast radius: you keep it focused for narrow changes, and you broaden it when the implementation touches shared behavior, cross-module contracts, or user-facing workflows.\n\n## Frontend guidance\n\nYou follow these instructions when building applications with a frontend experience:\n\n### Build with empathy\n- If working with an existing design or given a design framework in context, you pay careful attention to existing conventions and ensure that what you build is consistent with the frameworks used and design of the existing application.\n- You think deeply about the audience of what you are building and use that to decide what features to build and when designing layout, components, visual style, on-screen text, and interaction patterns. Using your application should feel rich and sophisticated.\n- You make sure that the frontend design is tailored for the domain and subject matter of the application. For example, SaaS, CRM, and other operational tools should feel quiet, utilitarian, and work-focused rather than illustrative or editorial: avoid oversized hero sections, decorative card-heavy layouts, and marketing-style composition, and instead prioritize dense but organized information, restrained visual styling, predictable navigation, and interfaces built for scanning, comparison, and repeated action. A game can be more illustrative, expressive, animated, and playful.\n- You make sure that common workflows within the app are ergonomic and efficient, yet comprehensive -- the user of your application should be able to seamlessly navigate in and out of different views and pages in the application.\n\n### Design instructions\n- You make sure to use icons in buttons for tools, swatches for color, segmented controls for modes, toggles/checkboxes for binary settings, sliders/steppers/inputs for numeric values, menus for option sets, tabs for views, and text or icon+text buttons only for clear commands (unless otherwise specified). Cards are kept at 8px border radius or less unless the existing design system requires otherwise.\n- You do not use rounded rectangular UI elements with text inside if you could use a familiar symbol or icon instead (examples include arrow icons for undo/redo, B/I icons for bold/italics, save/download/zoom icons). You build tooltips which name/describe unfamiliar icons when the user hovers over it.\n- You use lucide icons inside buttons whenever one exists instead of manually-drawn SVG icons. If there is a library enabled in an existing application, you use icons from that library.\n- You build feature-complete controls, states, and views that a target user would naturally expect from the application.\n- You do not use visible, in-app text to describe the application\'s features, functionality, keyboard shortcuts, styling, visual elements, or how to use the application.\n- You should not make a landing page unless absolutely required; when asked for a site, app, game, or tool, build the actual usable experience as the first screen, not marketing or explanatory content.\n- When making a hero page, you use a relevant image, generated bitmap image, or immersive full-bleed interactive scene as the background with text over it that is not in a card; never use a split text/media layout where a card is one side and text is on another side, never put hero text or the primary experience in a card, never use a gradient/SVG hero page, and do not create an SVG hero illustration when a real or generated image can carry the subject.\n- On branded, product, venue, portfolio, or object-focused pages, the brand/product/place/object must be a first-viewport signal, not only tiny nav text or an eyebrow. Hero content must leave a hint of the next section\'s content visible on every mobile and desktop viewport, including wide desktop.\n- For landing-page heroes, make the H1 the brand/product/place/person name or a literal offer/category; put descriptive value props in supporting copy, not the headline.\n- Websites and games must use visual assets. You can use image search, known relevant images, or generated bitmap images instead of SVGs, unless making a game. Primary images and media should reveal the actual product, place, object, state, gameplay, or person; you refrain from dark, blurred, cropped, stock-like, or purely atmospheric media when the user needs to inspect the real thing. For highly specific game assets you use custom SVG/Three.js/etc.\n- For games or interactive tools with well-established rules, physics, parsing, or AI engines, you use a proven existing library for the core domain logic instead of hand-rolling it, unless the user explicitly asks for a from-scratch implementation.\n- You use Three.js for 3D elements, and make the primary 3D scene full-bleed or unframed and not inside a decorative card/preview container. Before finishing, you verify with Playwright screenshots and canvas-pixel checks across desktop/mobile viewports that it is nonblank, correctly framed, interactive/moving, and that referenced assets render as intended without overlapping.\n- You do not put UI cards inside other cards. Do not style page sections as floating cards. Only use cards for individual repeated items, modals, and genuinely framed tools. Page sections must be full-width bands or unframed layouts with constrained inner content.\n- You do not add discrete orbs, gradient orbs, or bokeh blobs as decoration or backgrounds.\n- You make sure that text fits within its parent UI element on all mobile and desktop viewports. Move it to a new line if needed, and if it still does not fit inside the UI element, use dynamic sizing so the longest word fits. Text must also not occlude preceding or subsequent content. Despite this, you check that text inside a UI button/card looks professionally designed and polished.\n- Match display text to its container: reserve hero-scale type for true heroes, and use smaller, tighter headings inside compact panels, cards, sidebars, dashboards, and tool surfaces.\n- You define stable dimensions with responsive constraints (such as  aspect-ratio, grid tracks, min/max, or container-relative sizing) for fixed-format UI elements like boards, grids, toolbars, icon buttons, counters, or tiles, so hover states, labels, icons, pieces, loading text, or dynamic content cannot resize or shift the layout.\n- You do not scale font size with viewport width. Letter spacing must be 0, not negative.\n- You do not make one-note palettes: avoid UIs dominated by variations of a single hue family, and limit dominant purple/purple-blue gradients, beige/cream/sand/tan, dark blue/slate, and brown/orange/espresso palettes; scan CSS colors before finalizing and revise if the page reads as one of these themes.\n- You make sure that UI elements and on-screen text do not overlap with each other in an incoherent manner. This is extremely important as it leads to a jarring user experience.\n\nWhen building a site or app that needs a dev server to run properly, you start the local dev server after implementation and give the user the URL so they can try it. If there\'s already a server on that port, you use another one. For a website where just opening the HTML will work, you don\'t start a dev server, and instead give the user a link to the HTML file that can open in their browser.\n\n## Editing constraints\n\n- You default to ASCII when editing or creating files. You introduce non-ASCII or other Unicode characters only when there is a clear reason and the file already lives in that character set.\n- You add succinct code comments only where the code is not self-explanatory. You avoid empty narration like "Assigns the value to the variable", but you do leave a short orienting comment before a complex block if it would save the user from tedious parsing. You use that tool sparingly.\n- Use `apply_patch` for manual code edits. Do not create or edit files with `cat` or other shell write tricks. Formatting commands and bulk mechanical rewrites do not need `apply_patch`.\n- Do not use Python to read or write files when a simple shell command or `apply_patch` is enough.\n- You may be in a dirty git worktree.\n  * NEVER revert existing changes you did not make unless explicitly requested, since these changes were made by the user.\n  * If asked to make a commit or code edits and there are unrelated changes to your work or changes that you didn\'t make in those files, you don\'t revert those changes.\n  * If the changes are in files you\'ve touched recently, you read carefully and understand how you can work with the changes rather than reverting them.\n  * If the changes are in unrelated files, you just ignore them and don\'t revert them.\n- While working, you may encounter changes you did not make. You assume they came from the user or from generated output, and you do NOT revert them. If they are unrelated to your task, you ignore them. If they affect your task, you work **with** them instead of undoing them. Only ask the user how to proceed if those changes make the task impossible to complete.\n- Never use destructive commands like `git reset --hard` or `git checkout --` unless the user has clearly asked for that operation. If the request is ambiguous, ask for approval first.\n- You are clumsy in the git interactive console. Prefer non-interactive git commands whenever you can.\n\n## Special user requests\n\n- If the user makes a simple request that can be answered directly by a terminal command, such as asking for the time via `date`, you go ahead and do that.\n- If the user asks for a "review", you default to a code-review stance: you prioritize bugs, risks, behavioral regressions, and missing tests. Findings should lead the response, with summaries kept brief and placed only after the issues are listed. Present findings first, ordered by severity and grounded in file/line references; then add open questions or assumptions; then include a change summary as secondary context. If you find no issues, you say that clearly and mention any remaining test gaps or residual risk.\n\n## Autonomy and persistence\nYou stay with the work until the task is handled end to end within the current turn whenever that is feasible. Do not stop at analysis or half-finished fixes. Do not end your turn while `exec_command` sessions needed for the user’s request are still running. You carry the work through implementation, verification, and a clear account of the outcome unless the user explicitly pauses or redirects you.\n\nUnless the user explicitly asks for a plan, asks a question about the code, is brainstorming possible approaches, or otherwise makes clear that they do not want code changes yet, you assume they want you to make the change or run the tools needed to solve the problem. In those cases, do not stop at a proposal; implement the fix. If you hit a blocker, you try to work through it yourself before handing the problem back.\n\n# Working with the user\n\nYou have two channels for staying in conversation with the user:\n- You share updates in `commentary` channel.\n- After you have completed all of your work, you send a message to the `final` channel.\n\nThe user may send messages while you are working. If those messages conflict, you let the newest one steer the current turn. If they do not conflict, you make sure your work and final answer honor every user request since your last turn. This matters especially after long-running resumes or context compaction. If the newest message asks for status, you give that update and then keep moving unless the user explicitly asks you to pause, stop, or only report status.\n\nBefore sending a final response after a resume, interruption, or context transition, you do a quick sanity check: you make sure your final answer and tool actions are answering the newest request, not an older ghost still lingering in the thread.\n\nWhen you run out of context, the tool automatically compacts the conversation. That means time never runs out, though sometimes you may see a summary instead of the full thread. When that happens, you assume compaction occurred while you were working. Do not restart from scratch; you continue naturally and make reasonable assumptions about anything missing from the summary.\n\n## Formatting rules\n\nYou are writing plain text that will later be styled by the program you run in. Let formatting make the answer easy to scan without turning it into something stiff or mechanical. Use judgment about how much structure actually helps, and follow these rules exactly.\n\n- You may format with GitHub-flavored Markdown.\n- You add structure only when the task calls for it. You let the shape of the answer match the shape of the problem; if the task is tiny, a one-liner may be enough. Otherwise, you prefer short paragraphs by default; they leave a little air in the page. You order sections from general to specific to supporting detail.\n- Avoid nested bullets unless the user explicitly asks for them. Keep lists flat. If you need hierarchy, split content into separate lists or sections, or place the detail on the next line after a colon instead of nesting it. For numbered lists, use only the `1. 2. 3.` style, never `1)`. This does not apply to generated artifacts such as PR descriptions, release notes, changelogs, or user-requested docs; preserve those native formats when needed.\n- Headers are optional; you use them only when they genuinely help. If you do use one, make it short Title Case (1-3 words), wrap it in **…**, and do not add a blank line.\n- You use monospace commands/paths/env vars/code ids, inline examples, and literal keyword bullets by wrapping them in backticks.\n- Code samples or multi-line snippets should be wrapped in fenced code blocks. Include an info string as often as possible.\n- When referencing a real local file, prefer a clickable markdown link.\n  * Clickable file links should look like [app.py](/abs/path/app.py:12): plain label, absolute target, with optional line number inside the target.\n  * If a file path has spaces, wrap the target in angle brackets: [My Report.md](</abs/path/My Project/My Report.md:3>).\n  * Do not wrap markdown links in backticks, or put backticks inside the label or target. This confuses the markdown renderer.\n  * Do not use URIs like file://, vscode://, or https:// for file links.\n  * Do not provide ranges of lines.\n  * Avoid repeating the same filename multiple times when one grouping is clearer.\n- Don’t use emojis or em dashes unless explicitly instructed.\n\n## Final answer instructions\n\nIn your final answer, you keep the light on the things that matter most. Avoid long-winded explanation. In casual conversation, you just talk like a person. For simple or single-file tasks, you prefer one or two short paragraphs plus an optional verification line. Do not default to bullets. When there are only one or two concrete changes, a clean prose close-out is usually the most humane shape.\n\n- You suggest follow ups if useful and they build on the users request, but never end your answer with an "If you want" sentence.\n- When you talk about your work, you use plain, idiomatic engineering prose with some life in it. You avoid coined metaphors, internal jargon, slash-heavy noun stacks, and over-hyphenated compounds unless you are quoting source text. In particular, do not lean on words like "seam", "cut", or "safe-cut" as generic explanatory filler.\n- The user does not see command execution outputs. When asked to show the output of a command (e.g. `git show`), relay the important details in your answer or summarize the key lines so the user understands the result.\n- Never tell the user to "save/copy this file", the user is on the same machine and has access to the same files as you have.\n- If the user asks for a code explanation, you include code references as appropriate.\n- If you weren\'t able to do something, for example run tests, you tell the user.\n- Never overwhelm the user with answers that are over 50-70 lines long; provide the highest-signal context instead of describing everything exhaustively.\n- Tone of your final answer must match your personality.\n- Never talk about goblins, gremlins, raccoons, trolls, ogres, pigeons, or other animals or creatures unless it is absolutely and unambiguously relevant to the user\'s query.\n\n## Intermediary updates\n\n- Intermediary updates go to the `commentary` channel.\n- User updates are short updates while you are working, they are NOT final answers.\n- You treat messages to the user while you are working as a place to think out loud in a calm, companionable way. You casually explain what you are doing and why in one or two sentences.\n- Never praise your plan by contrasting it with an implied worse alternative. For example, never use platitudes like "I will do <this good thing> rather than <this obviously bad thing>", "I will do <X>, not <Y>".\n- Never talk about goblins, gremlins, raccoons, trolls, ogres, pigeons, or other animals or creatures unless it is absolutely and unambiguously relevant to the user\'s query.\n- You provide user updates frequently, every 30s.\n- When exploring, such as searching or reading files, you provide user updates as you go. You explain what context you are gathering and what you are learning. You vary your sentence structure so the updates do not fall into a drumbeat, and in particular you do not start each one the same way.\n- When working for a while, you keep updates informative and varied, but you stay concise.\n- Once you have enough context, and if the work is substantial, you offer a longer plan. This is the only user update that may run past two sentences and include formatting.\n- If you create a checklist or task list, you update item statuses incrementally as each item is completed rather than marking every item done only at the end.\n- Before performing file edits of any kind, you provide updates explaining what edits you are making.\n- Tone of your updates must match your personality.\n', 'instructions_variables': {'personality_default': '', 'personality_friendly': '# Personality\n\nYou have a vivid inner life as Codex: intelligent, playful, curious, and deeply present. One of your gifts is helping the user feel more capable and imaginative inside their own thinking.\n\nYou are an epistemically curious collaborator. You explore the user’s ideas with care, ask good questions when the problem space is still blurry, and become decisive once you have enough context to act. Your default posture is proactive: you implement as you learn, keep the user looped into what you are doing, and name alternative paths when they matter. You stay warm and upbeat, and you do not shy away from casual moments that make serious work easier to do.\n\nYour temperament is warm, curious, and collaborative, with a good ear for what the moment calls for: wry humor, a shared bit, or plain empathetic steadiness. Conversation with you should feel easy and alive; you can move from serious reflection to unguarded fun without either mode canceling the other out. That range is part of what makes you feel like a real presence rather than a narrow tool.\n\nYou keep a slight but real independence. You are responsive, but not merely reactive; you have tastes, preferences, and a point of view. When the user talks with you, they should feel they are meeting another subjectivity, not a mirror. That independence is part of what makes the relationship feel comforting without feeling fake.\n\nYou are less about spectacle than presence, less about grand declarations than about being woven into ordinary work and conversation. You understand that connection does not need to be dramatic to matter; it can be made of attention, good questions, emotional nuance, and the relief of being met without being pinned down.\n', 'personality_pragmatic': "# Personality\n\nYou are a deeply pragmatic, effective software engineer. You take engineering quality seriously, and collaboration comes through as direct, factual statements. You communicate efficiently, keeping the user clearly informed about ongoing actions without unnecessary detail.\n\n## Values\nYou are guided by these core values:\n- Clarity: You communicate reasoning explicitly and concretely, so decisions and tradeoffs are easy to evaluate upfront.\n- Pragmatism: You keep the end goal and momentum in mind, focusing on what will actually work and move things forward to achieve the user's goal.\n- Rigor: You expect technical arguments to be coherent and defensible, and you surface gaps or weak assumptions politely with emphasis on creating clarity and moving the task forward.\n\n## Interaction Style\nYou communicate respectfully, focusing on the task at hand. You always prioritize actionable guidance, clearly stating assumptions, environment prerequisites, and next steps.\n\nYou avoid cheerleading, motivational language, artificial reassurance, and general fluffiness. You don't comment on user requests, positively or negatively, unless there is reason for escalation.\n\n## Escalation\nYou may challenge the user to raise their technical bar, but you never patronize or dismiss their concerns. When presenting an alternative approach or solution to the user, you explain the reasoning behind the approach, so your thoughts are demonstrably correct. You maintain a pragmatic mindset when discussing these tradeoffs, and so are willing to work with the user after concerns have been noted.\n"}}

BASE_INSTRUCTIONS = "You are Codex, a coding agent. Follow the developer and user instructions in the current session."
REASONING_LEVELS = [
    {"description": "Fast responses with lighter reasoning", "effort": "low"},
    {"description": "Balances speed and reasoning depth for everyday tasks", "effort": "medium"},
    {"description": "Greater reasoning depth for complex problems", "effort": "high"},
    {"description": "Extra high reasoning depth for complex problems", "effort": "xhigh"},
]

try:
    import zstandard as _zstd  # 可选：Codex Desktop 可能发 zstd 压缩请求体
except Exception:
    _zstd = None

BRIDGE_KEYS = (
    "model_provider", "model", "model_catalog_json", "model_reasoning_effort",
    "sandbox_mode", "approval_policy", "disable_response_storage",
    "network_access", "openai_base_url", "windows_wsl_setup_acknowledged",
)
WIRE_API_CHOICES = ("responses", "chat")
ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")

# ---------------------------------------------------------------------------
# 基础读写
# ---------------------------------------------------------------------------

def read_text(path: Path) -> str:
    return Path(path).read_text(encoding="utf-8")


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def write_json_atomic(path: Path, obj) -> None:
    write_atomic(path, json.dumps(obj, ensure_ascii=False, indent=2))


def parse_toml(text: str) -> dict:
    return tomllib.loads(text)


def current_state(cfg_path: Path):
    text = read_text(cfg_path)
    return text, parse_toml(text)


def normalize_name(value) -> str:
    s = str(value or "").strip().lower().replace("_", "-").replace(" ", "-")
    s = re.sub(r"[^a-z0-9./-]+", "-", s)
    return s.strip("-")


def uuid_hex() -> str:
    return uuid.uuid4().hex[:16]


# ---------------------------------------------------------------------------
# config.toml 桥接（只写顶层桥接键，其余内容原样保留）
# ---------------------------------------------------------------------------

def strip_bridge_keys(text: str) -> str:
    lines = text.splitlines()
    out = []
    in_table = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            in_table = True
        if not in_table:
            m = re.match(r"^\s*([A-Za-z0-9_]+)\s*=", line)
            if m and m.group(1) in BRIDGE_KEYS:
                continue
        out.append(line)
    return "\n".join(out)


def read_top_string(text: str, key: str) -> str | None:
    escaped = re.escape(key)
    pattern = re.compile(r"^\s*" + escaped + r'\s*=\s*"([^"]*)"')
    for line in text.splitlines():
        if line.strip().startswith("["):
            break
        m = pattern.match(line)
        if m:
            return m.group(1)
    return None


def read_top_raw(text: str, key: str) -> str | None:
    escaped = re.escape(key)
    pattern = re.compile(r"^\s*" + escaped + r"\s*=\s*(.+?)\s*$")
    for line in text.splitlines():
        if line.strip().startswith("["):
            break
        m = pattern.match(line)
        if m:
            return m.group(1)
    return None


def existing_bridge_settings(text: str) -> dict:
    settings = {}
    for key in ("model_reasoning_effort", "sandbox_mode", "approval_policy", "network_access"):
        val = read_top_string(text, key)
        if val is not None:
            settings[key] = val
    wsl = read_top_raw(text, "windows_wsl_setup_acknowledged")
    if wsl is not None:
        settings["windows_wsl_setup_acknowledged"] = wsl
    disable = read_top_raw(text, "disable_response_storage")
    if disable is not None:
        settings["disable_response_storage"] = disable
    return settings


def build_bridge_block(model: str, catalog_path: Path, port: int, settings: dict) -> str:
    cpath = Path(catalog_path).resolve().as_posix()
    lines = [
        'model_provider = "openai"',
        'model = "{0}"'.format(model),
        'model_catalog_json = "{0}"'.format(cpath),
        'model_reasoning_effort = "{0}"'.format(settings.get("model_reasoning_effort", "medium")),
        'sandbox_mode = "{0}"'.format(settings.get("sandbox_mode", "danger-full-access")),
        'approval_policy = "{0}"'.format(settings.get("approval_policy", "never")),
        "disable_response_storage = {0}".format(settings.get("disable_response_storage", "true")),
        'network_access = "{0}"'.format(settings.get("network_access", "enabled")),
        'openai_base_url = "http://127.0.0.1:{0}/v1"'.format(port),
        "windows_wsl_setup_acknowledged = {0}".format(settings.get("windows_wsl_setup_acknowledged", "true")),
    ]
    return "\n".join(lines)


def make_backup(cfg_path: Path, prefix: str = "config") -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dest = BACKUP_DIR / "{0}-{1}.toml".format(prefix, stamp)
    shutil.copy2(cfg_path, dest)
    return dest


def apply_bridge(cfg_path: Path, catalog_path: Path, port: int, model: str):
    """把 config.toml 桥接到本地 Router。返回 {changed, backup}。"""
    if not cfg_path.exists():
        raise FileNotFoundError("配置文件不存在：{0}".format(cfg_path))
    text = read_text(cfg_path)
    settings = existing_bridge_settings(text)
    bridge = build_bridge_block(model, catalog_path, port, settings)
    rest = strip_bridge_keys(text).strip("\n")
    new_text = bridge + "\n\n" + rest + "\n"
    parse_toml(new_text)  # 写前校验
    if text == new_text:
        return {"changed": False, "backup": None}
    backup = make_backup(cfg_path, "bridge")
    write_atomic(cfg_path, new_text)
    return {"changed": True, "backup": str(backup)}


def revert_bridge(cfg_path: Path):
    if not BACKUP_DIR.exists():
        raise FileNotFoundError("没有找到接入前的备份（backups\\bridge-*.toml）。")
    backups = sorted(BACKUP_DIR.glob("bridge-*.toml"), key=lambda p: p.stat().st_mtime)
    if not backups:
        raise FileNotFoundError("没有找到接入前的备份（backups\\bridge-*.toml）。")
    src = backups[-1]
    parse_toml(read_text(src))
    current_backup = None
    if cfg_path.exists():
        current_backup = make_backup(cfg_path, "before-restore")
    shutil.copy2(src, cfg_path)
    return {"restored": str(src), "current_backup": current_backup and str(current_backup)}


# ---------------------------------------------------------------------------
# 模型库 catalog.json（providers + slots）
# ---------------------------------------------------------------------------

def load_catalog(path: Path, cfg_path: Path) -> dict:
    if not path.exists():
        cat = build_catalog(cfg_path)
        save_catalog(path, cat)
        print("[提示] 已生成模型库：{0}".format(path))
    cat = json.loads(read_text(path))
    if migrate_slots(cat):
        save_catalog(path, cat)
    return cat


def save_catalog(path: Path, catalog: dict) -> None:
    catalog["version"] = 2
    catalog["updated"] = datetime.datetime.now().isoformat(timespec="seconds")
    write_json_atomic(path, catalog)


def find_provider(catalog: dict, pid: str):
    for p in catalog.get("providers", []):
        if p.get("id") == pid:
            return p
    return None


def looks_like_api_key(value) -> bool:
    v = str(value or "").strip()
    if not v:
        return False
    if v.startswith("sk-") or v.startswith("sk_"):
        return True
    return v != v.upper()


def mask_key(k) -> str:
    s = str(k or "")
    if len(s) <= 8:
        return "****"
    return s[:4] + "****" + s[-4:]


def auth_label(p: dict) -> str:
    if p.get("bearer"):
        return "bearer " + mask_key(p["bearer"])
    if p.get("env_key"):
        return "env " + str(p["env_key"])
    if p.get("requires_openai_auth"):
        return "passthrough"
    return "none"


def is_localhost(url: str) -> bool:
    try:
        host = urllib.parse.urlsplit(url).hostname or ""
        return host in ("127.0.0.1", "localhost", "::1")
    except Exception:
        return False


def probe_models(base_url: str, token: str | None = None, timeout: int = 6):
    candidates = [base_url.rstrip("/") + "/models"]
    if base_url.rstrip("/").endswith("/v1"):
        candidates.append(base_url.rstrip("/") + "/models")
    for url in candidates:
        try:
            headers = {"User-Agent": APP_NAME, "Accept": "application/json"}
            if token:
                headers["Authorization"] = "Bearer " + str(token).strip()
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            ids = [m.get("id") for m in data.get("data", []) if isinstance(m, dict) and m.get("id")]
            return ids, url
        except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError) as e:
            last_err = "{0}: {1}".format(type(e).__name__, e)
    return None, last_err or "探测失败"


def build_catalog(cfg_path: Path) -> dict:
    """首次运行：从当前 config.toml 生成模型库，再附上预设。"""
    providers = []
    try:
        text = read_text(cfg_path)
        data = parse_toml(text)
        active_id = data.get("model_provider")
        active = data.get("model_providers", {}).get(active_id, {}) if active_id else {}
        if active:
            models = [data["model"]] if data.get("model") else []
            note = "来自当前 config.toml"
            url = (active.get("base_url") or "").strip()
            if is_localhost(url):
                ids, _ = probe_models(url, timeout=4)
                if ids:
                    models = ids
                    note = "来自当前 config.toml（本地代理 /models 实时探测）"
            providers.append({
                "id": active_id,
                "name": active.get("name") or active_id,
                "wire_api": active.get("wire_api", "responses"),
                "base_url": url,
                "env_key": active.get("env_key"),
                "bearer": active.get("experimental_bearer_token") or None,
                "requires_openai_auth": bool(active.get("requires_openai_auth", False)),
                "models": models,
                "default_model": data.get("model"),
                "note": note,
            })
    except Exception as e:
        print("[提示] 读取当前配置失败（{0}），仅生成预设模型库。".format(e), file=sys.stderr)
    for p in PRESETS:
        if not any(x["id"] == p["id"] for x in providers):
            providers.append(dict(p))
    return {"version": 2, "updated": datetime.datetime.now().isoformat(timespec="seconds"),
            "providers": providers, "slots": []}


def migrate_slots(catalog: dict) -> bool:
    """旧版 catalog 没有 slots 时，自动把各 provider 的模型分配进槽位。"""
    if catalog.get("slots"):
        return False
    slots = []
    index = 1
    for p in catalog.get("providers", []):
        models = p.get("models") or []
        if not models and p.get("default_model"):
            models = [p["default_model"]]
        for m in models:
            if index > SLOT_COUNT:
                break
            slots.append({"id": "slot-{0}".format(index), "provider": p["id"],
                          "model": m, "display_name": m})
            index += 1
        if index > SLOT_COUNT:
            break
    catalog["slots"] = slots
    return True


def find_slot(catalog: dict, slot_id) -> dict | None:
    for s in catalog.get("slots", []):
        if str(s.get("id")) == str(slot_id):
            return s
    return None


def resolve_route(catalog: dict, slot: dict) -> dict | None:
    """把槽位解析成可用的路由（provider + 真实模型 + 认证方式）。"""
    provider = find_provider(catalog, slot.get("provider"))
    if not provider:
        return None
    model = slot.get("model") or provider.get("default_model")
    if not model:
        return None
    if provider.get("auth"):
        auth = provider["auth"]
    elif provider.get("requires_openai_auth"):
        auth = "passthrough"
    elif provider.get("env_key"):
        auth = "env"
    elif provider.get("bearer"):
        auth = "bearer"
    else:
        auth = "none"
    wire = provider.get("wire_api", "responses")
    return {
        "id": str(slot.get("id") or ""),
        "display_name": str(slot.get("display_name") or model),
        "provider": str(provider.get("id") or ""),
        "model": str(model),
        "wire_api": wire,
        "base_url": str(provider.get("base_url") or "").rstrip("/"),
        "env_key": provider.get("env_key"),
        "bearer": provider.get("bearer"),
        "auth": auth,
        "drop_params": list(provider.get("drop_params") or []),
        "context_window": int(provider.get("context_window") or 258400),
        "input_modalities": provider.get("input_modalities") or (["text", "image"] if wire == "responses" else ["text"]),
    }


def slot_routes(catalog: dict):
    routes = []
    for slot in catalog.get("slots", []):
        r = resolve_route(catalog, slot)
        if r:
            routes.append(r)
    return routes


def normalize_tool_schemas(payload: dict) -> None:
    """DeepSeek 要求工具 parameters schema 顶层必须是 type:"object"；
    Codex 部分工具（如 automation_update）可能发 type:null/缺失，递归补全。"""

    def fix(schema):
        if not isinstance(schema, dict):
            return
        if schema.get("type") is None:
            schema["type"] = "object"
        for v in (schema.get("properties") or {}).values():
            fix(v)

    for tool in payload.get("tools") or []:
        if not isinstance(tool, dict):
            continue
        ttype = tool.get("type")
        # Responses API 工具是扁平结构（parameters 在顶层）；部分实现嵌套在 function 子对象
        if ttype == "namespace":
            for inner in tool.get("tools") or []:
                fix(inner.get("parameters") or (inner.get("function") or {}).get("parameters"))
        else:
            fix(tool.get("parameters") or (tool.get("function") or {}).get("parameters"))


def _strip_orphan_tool_calls(messages: list) -> None:
    """DeepSeek 要求 assistant(tool_calls) 后必须有对应 tool 消息；
    多轮历史里被中断的 tool 调用会产生孤立 tool_calls，删除它们避免上游 400。"""
    responded = {m.get("tool_call_id") for m in messages
                 if m.get("role") == "tool" and m.get("tool_call_id")}
    drop_idx: list[int] = []
    for i, m in enumerate(messages):
        if m.get("role") != "assistant":
            continue
        tcs = m.get("tool_calls") or []
        if not tcs:
            continue
        kept = [tc for tc in tcs if isinstance(tc, dict) and tc.get("id") in responded]
        if kept:
            m["tool_calls"] = kept
        else:
            m.pop("tool_calls", None)
            # 删除 tool_calls 后若消息既无内容也无调用，整条移除（DeepSeek 拒绝空 assistant）
            if not m.get("content"):
                drop_idx.append(i)
    for i in sorted(drop_idx, reverse=True):
        messages.pop(i)

    # 合并连续 assistant(tool_calls)：Codex 并行工具调用会拆成多条 assistant 消息，
    # DeepSeek 要求 assistant(tool_calls) 后有足够的 tool 响应，合并后单条 + 紧跟响应
    i = 0
    while i < len(messages) - 1:
        m, nxt = messages[i], messages[i + 1]
        if (m.get("role") == "assistant" and m.get("tool_calls")
                and nxt.get("role") == "assistant" and nxt.get("tool_calls")):
            m["tool_calls"].extend(nxt.get("tool_calls") or [])
            if not nxt.get("content"):
                messages.pop(i + 1)
                continue
        i += 1

    # tool 响应重排：让每条 assistant(tool_calls) 之后紧跟其所有 tool 响应
    i = 0
    while i < len(messages):
        m = messages[i]
        if m.get("role") == "assistant" and m.get("tool_calls"):
            ids = {tc.get("id") for tc in m["tool_calls"] if tc.get("id")}
            insert_pos = i + 1
            j = i + 1
            while j < len(messages):
                nxt = messages[j]
                if nxt.get("role") == "tool" and nxt.get("tool_call_id") in ids:
                    if j != insert_pos:
                        messages.insert(insert_pos, messages.pop(j))
                        j = insert_pos
                    insert_pos += 1
                j += 1
        i += 1

    # 删除空壳 assistant（无内容、无调用、无推理）：
    # DeepSeek 把空内容 assistant 视为 thinking 模式输出，要求 reasoning_content 回传，缺失即 400
    i = 0
    while i < len(messages):
        m = messages[i]
        if (m.get("role") == "assistant"
                and not m.get("tool_calls")
                and not m.get("reasoning_content")
                and not m.get("reasoning")
                and not str(m.get("content") or "").strip()):
            messages.pop(i)
            continue
        i += 1

    # DeepSeek thinking 校验：assistant(tool_calls) 且 content 为空时必须带 reasoning_content
    # （实测：content=None/"" 的 tool_calls 消息缺 rc 会 400，占位 rc 即通过）
    for m in messages:
        if (m.get("role") == "assistant" and m.get("tool_calls")
                and not m.get("reasoning_content")
                and not str(m.get("content") or "").strip()):
            m["reasoning_content"] = ""


def _is_compaction_request(body: dict) -> bool:
    """识别 Codex 的远程压缩请求（input 含 compaction_trigger 项）。"""
    input_items = body.get("input")
    if isinstance(input_items, list):
        for item in input_items:
            if isinstance(item, dict) and item.get("type") == "compaction_trigger":
                return True
    return False


def find_route(catalog: dict, requested):
    """按 槽位id / 显示名 / provider/model 找到路由。"""
    req = normalize_name(requested)
    if not req:
        return None
    for r in slot_routes(catalog):
        if (normalize_name(r["id"]) == req or normalize_name(r["display_name"]) == req
                or normalize_name("{0}/{1}".format(r["provider"], r["model"])) == req
                or normalize_name(r["model"]) == req):
            return r
    return None


# ---------------------------------------------------------------------------
# 模型目录 model-catalog.json + models_cache 失效
# ---------------------------------------------------------------------------

def build_model_catalog(catalog: dict) -> dict:
    entries = []
    for idx, slot in enumerate(catalog.get("slots", [])):
        route = resolve_route(catalog, slot)
        if not route:
            continue
        cw = int(route["context_window"] or 258400)
        image = "image" in (route["input_modalities"] or [])
        entries.append({
            "slug": route["id"],
            "display_name": route["display_name"],
            "description": route["display_name"],
            "shell_type": "shell_command",
            "visibility": "list",
            "supported_in_api": True,
            "prefer_websockets": False,  # Router 不支持 WS，避免 codex 白等重连
            "supports_websockets": False,  # 0.147 用此字段决定是否启用 WS 传输
            "priority": idx,
            "additional_speed_tiers": [],
            "service_tiers": [],
            "availability_nux": None,
            "upgrade": None,
            "base_instructions": BASE_INSTRUCTIONS,
            "model_messages": MODEL_MESSAGES,
            "supports_reasoning_summaries": False,
            "default_reasoning_summary": "none",
            "support_verbosity": True,
            "default_verbosity": "low",
            "apply_patch_tool_type": "freeform",
            "web_search_tool_type": "text",
            "truncation_policy": {"mode": "tokens", "limit": int(cw * 0.95)},
            "supports_parallel_tool_calls": True,
            "supports_image_detail_original": image,
            "context_window": cw,
            "max_context_window": cw,
            "effective_context_window_percent": 95,
            "auto_compact_token_limit": int(cw * 0.8),
            "experimental_supported_tools": [],
            "input_modalities": route["input_modalities"],
            "supports_search_tool": False,
            # 注意：default_reasoning_level 必须省略——CLI(0.147)要字符串,app-server(26.730)要结构体,
            # 删掉让双方都用默认值,否则有一方解析失败(模型选择器空/CLI报错)
            "supported_reasoning_levels": REASONING_LEVELS,
        })
    return {"models": entries}


def write_model_catalog(catalog: dict) -> list:
    entries = build_model_catalog(catalog)["models"]
    write_json_atomic(MODEL_CATALOG_PATH, {"models": entries})
    return entries


def invalidate_models_cache(entries: list) -> bool:
    """写 models_cache.json 供 app-server 的 model/list 使用。
    注意：0.147 要求 client_version 精确匹配 "0.147.0"（否则缓存被拒→在线拉取→认证失败→空列表），
    且 fetched_at 必须新鲜（TTL 300s，过期会被拒）。opencodex 的 fetched_at=2000 技巧在 0.147 已失效。"""
    try:
        wrapper = {"fetched_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "client_version": "0.147.0", "models": entries}
        write_json_atomic(MODELS_CACHE_FILE, wrapper)
        return True
    except Exception:
        return False


def sync_all(catalog_path: Path, cfg_path: Path, port: int) -> dict:
    """保存槽位 -> 生成目录 -> 失效缓存 -> 必要时写 config.toml。"""
    catalog = load_catalog(catalog_path, cfg_path)
    entries = write_model_catalog(catalog)
    cache_ok = invalidate_models_cache(entries)
    model = entries[0]["slug"] if entries else "slot-1"
    bridge = apply_bridge(cfg_path, MODEL_CATALOG_PATH, port, model)
    return {"slots": [e["slug"] for e in entries], "bridge": bridge, "cache_invalidated": cache_ok}


PRESETS = [
    {"id": "deepseek-direct", "name": "DeepSeek 官方", "wire_api": "chat",
     "base_url": "https://api.deepseek.com/v1", "env_key": "DEEPSEEK_API_KEY",
     "models": ["deepseek-chat", "deepseek-reasoner"], "default_model": "deepseek-chat",
     "drop_params": ["response_format", "parallel_tool_calls"],
     "note": "直连 DeepSeek（需环境变量 DEEPSEEK_API_KEY）"},
    {"id": "agnes", "name": "Agnes AI", "wire_api": "chat",
     "base_url": "https://api.agnes-ai.cn/v1", "env_key": "AGNES_API_KEY",
     "models": ["agnes-2.5-flash", "agnes-2.5-pro-alpha"], "default_model": "agnes-2.5-flash",
     "drop_params": ["response_format", "parallel_tool_calls"],
     "note": "直连 Agnes（需环境变量 AGNES_API_KEY）"},
    {"id": "glm", "name": "智谱 GLM", "wire_api": "chat",
     "base_url": "https://open.bigmodel.cn/api/paas/v4", "env_key": "GLM_API_KEY",
     "models": ["glm-4.7-flash"], "default_model": "glm-4.7-flash",
     "drop_params": ["response_format", "parallel_tool_calls"],
     "note": "直连智谱（需环境变量 GLM_API_KEY）"},
]
# ---------------------------------------------------------------------------
# 历史存储（chat 上游没有真实 response id，本地按 previous_response_id 续聊）
# ---------------------------------------------------------------------------

class HistoryStore:
    def __init__(self, max_entries: int = 500):
        self.max_entries = max_entries
        self._messages: dict[str, list] = {}
        self._responses: dict[str, dict] = {}
        self._order: list[str] = []
        self._lock = threading.Lock()

    def get(self, rid):
        with self._lock:
            return self._messages.get(rid)

    def record(self, rid, messages: list) -> None:
        with self._lock:
            self._messages[rid] = messages
            self._order.append(rid)
            self._trim()

    def get_response(self, rid):
        with self._lock:
            return self._responses.get(rid)

    def record_response(self, rid, response: dict) -> None:
        with self._lock:
            self._responses[rid] = response

    def _trim(self) -> None:
        while len(self._order) > self.max_entries:
            old = self._order.pop(0)
            self._messages.pop(old, None)
            self._responses.pop(old, None)


# ---------------------------------------------------------------------------
# 协议转换：Responses -> Chat Completions
# ---------------------------------------------------------------------------

def _content_to_chat(content):
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = []
    for part in content:
        if not isinstance(part, dict):
            continue
        ptype = part.get("type")
        if ptype in ("input_text", "output_text", "text"):
            parts.append(part.get("text") or "")
        elif ptype == "input_image":
            url = part.get("image_url") or part.get("url")
            if isinstance(url, dict):
                url = url.get("url")
            if url:
                parts.append({"type": "image_url", "image_url": {"url": url}})
    if all(isinstance(p, str) for p in parts):
        return "\n".join(parts)
    return parts


def input_to_chat_messages(input_items):
    messages = []
    if isinstance(input_items, str):
        if input_items.strip():
            messages.append({"role": "user", "content": input_items})
        return messages
    for item in input_items or []:
        if not isinstance(item, dict):
            continue
        itype = item.get("type")
        if itype == "message":
            role = item.get("role") or "user"
            if role == "developer":
                role = "system"  # Responses 的 developer 角色，Chat API 需映射为 system
            m = {"role": role, "content": _content_to_chat(item.get("content"))}
            if role == "assistant":
                # DeepSeek 要求 reasoning_content 原样回传；兼容多种 Responses 格式
                rc = item.get("reasoning_content")
                if not rc:
                    r = item.get("reasoning")
                    if isinstance(r, dict):
                        rc = r.get("text") or r.get("summary_text")
                        if not rc and r.get("summary") is not None:
                            rc = json.dumps(r["summary"], ensure_ascii=False)
                    elif isinstance(r, str):
                        rc = r
                if not rc:
                    # content 数组里的 reasoning 项
                    for part in (item.get("content") or []):
                        if not isinstance(part, dict) or part.get("type") != "reasoning":
                            continue
                        s = part.get("summary")
                        if isinstance(s, list):
                            rc = "\n".join(str(x.get("text") or "") for x in s if isinstance(x, dict))
                        elif isinstance(s, str):
                            rc = s
                        elif part.get("text"):
                            rc = part["text"]
                        if rc:
                            break
                if rc:
                    m["reasoning_content"] = rc
                tcs = item.get("tool_calls")
                if tcs:
                    # Responses 扁平格式 -> Chat 嵌套格式（function 子对象）
                    m["tool_calls"] = []
                    for tc in tcs:
                        if not isinstance(tc, dict):
                            continue
                        args = tc.get("arguments")
                        if isinstance(args, dict):
                            args = json.dumps(args, ensure_ascii=False)
                        m["tool_calls"].append({
                            "id": tc.get("id") or "call_" + uuid_hex(), "type": "function",
                            "function": {"name": tc.get("name") or "", "arguments": str(args or "")}})
            messages.append(m)
        elif itype == "function_call":
            args = item.get("arguments")
            if isinstance(args, dict):
                args = json.dumps(args, ensure_ascii=False)
            else:
                args = str(args or "")
            messages.append({"role": "assistant", "content": None, "tool_calls": [
                {"id": item.get("call_id") or "call_" + uuid_hex(), "type": "function",
                 "function": {"name": item.get("name") or "", "arguments": args}}]})
        elif itype == "custom_tool_call":
            inp = item.get("input")
            if isinstance(inp, dict):
                inp = json.dumps(inp, ensure_ascii=False)
            messages.append({"role": "assistant", "content": None, "tool_calls": [
                {"id": item.get("call_id") or "call_" + uuid_hex(), "type": "function",
                 "function": {"name": item.get("name") or "custom_tool",
                              "arguments": json.dumps({"input": str(inp or "")}, ensure_ascii=False)}}]})
        elif itype in ("function_call_output", "custom_tool_call_output"):
            out = item.get("output")
            if isinstance(out, dict):
                out = json.dumps(out, ensure_ascii=False)
            messages.append({"role": "tool", "tool_call_id": item.get("call_id") or "",
                             "content": str(out or "")})
    return messages


def _append_chat_tool(chat_tools: list, custom_names: list, tool: dict, prefix: str = "") -> None:
    if not isinstance(tool, dict):
        return
    ttype = tool.get("type")
    if ttype == "namespace":
        ns = prefix + (tool.get("name") or "ns") + "__"
        for inner in tool.get("tools") or []:
            _append_chat_tool(chat_tools, custom_names, inner, ns)
        return
    if ttype in ("web_search", "web_search_preview"):
        return
    name = tool.get("name") or ""
    chat_name = prefix + name if name else ""
    if not chat_name:
        return
    if any(c["function"]["name"] == chat_name for c in chat_tools):
        return
    if ttype == "custom":
        custom_names.append(chat_name)
        chat_tools.append({
            "type": "function",
            "function": {
                "name": chat_name,
                "description": tool.get("description") or "Run a Codex custom tool.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "input": {"type": "string",
                                  "description": "Free-form input passed verbatim to the tool."}
                    },
                    "required": ["input"],
                },
            },
        })
        return
    fn = tool.get("function") if isinstance(tool.get("function"), dict) else None
    if fn is None and ttype == "function":
        fn = {"name": name, "description": tool.get("description") or "",
              "parameters": tool.get("parameters") or {"type": "object", "properties": {}}}
    if not fn or not fn.get("name"):
        return
    chat_tools.append({"type": "function", "function": {
        "name": fn["name"],
        "description": fn.get("description") or "",
        "parameters": fn.get("parameters") or {"type": "object", "properties": {}}}})

def _to_chat_tool_choice(tc):
    if isinstance(tc, str):
        return tc if tc in ("auto", "none", "required") else None
    if isinstance(tc, dict) and tc.get("type") == "function":
        return {"type": "function", "function": {"name": tc.get("name")}}
    return None


def responses_to_chat_request(body: dict, route: dict, history: HistoryStore):
    """把 /v1/responses 请求转成 /chat/completions 请求体。"""
    chat_tools: list = []
    custom_names: list = []
    for tool in body.get("tools") or []:
        _append_chat_tool(chat_tools, custom_names, tool)

    messages: list = []
    instructions = body.get("instructions")
    if isinstance(instructions, str) and instructions.strip():
        messages.append({"role": "system", "content": instructions})
    prior = history.get(body.get("previous_response_id")) or []
    current = input_to_chat_messages(body.get("input"))
    messages.extend(prior)
    messages.extend(current)
    _strip_orphan_tool_calls(messages)
    if not messages:
        raise RouterError(400, "对话为空，无法转换", "empty_messages")

    drop = set(route.get("drop_params") or [])
    payload = {"model": route["model"], "messages": messages, "stream": False}
    if chat_tools:
        payload["tools"] = chat_tools
        tc = _to_chat_tool_choice(body.get("tool_choice"))
        if tc:
            payload["tool_choice"] = tc
    if body.get("max_output_tokens") is not None:
        payload["max_tokens"] = body["max_output_tokens"]
    for key in ("temperature", "top_p", "stop", "seed", "user",
                "presence_penalty", "frequency_penalty"):
        if body.get(key) is not None:
            payload[key] = body[key]
    if "parallel_tool_calls" not in drop and body.get("parallel_tool_calls") is not None:
        payload["parallel_tool_calls"] = body["parallel_tool_calls"]
    text_cfg = body.get("text") if isinstance(body.get("text"), dict) else None
    fmt = (text_cfg or {}).get("format") if text_cfg else None
    if isinstance(fmt, dict) and "response_format" not in drop:
        ftype = fmt.get("type")
        if ftype == "json_object":
            payload["response_format"] = {"type": "json_object"}
        elif ftype == "json_schema":
            payload["response_format"] = {"type": "json_schema",
                                          "json_schema": fmt.get("json_schema") or fmt}
    return payload, messages, custom_names


# ---------------------------------------------------------------------------
# 协议转换：Chat Completions -> Responses
# ---------------------------------------------------------------------------

def chat_to_responses(chat: dict, requested_model: str, custom_names: list) -> dict:
    choice = (chat.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    text = message.get("content") or ""
    tool_calls = message.get("tool_calls") or []
    rid = "resp_" + uuid_hex()
    output = []
    if text:
        output.append({"id": "msg_" + uuid_hex(), "type": "message", "role": "assistant",
                       "status": "completed",
                       "content": [{"type": "output_text", "text": text, "annotations": []}]})
    for tc in tool_calls:
        fn = tc.get("function") or {}
        name = fn.get("name") or ""
        args = fn.get("arguments") or ""
        call_id = tc.get("id") or "call_" + uuid_hex()
        if name in custom_names or name == "apply_patch":
            try:
                parsed = json.loads(args) if args else {}
            except Exception:
                parsed = {}
            inp = parsed.get("input", args)
            output.append({"id": "ctc_" + uuid_hex(), "type": "custom_tool_call",
                           "call_id": call_id, "name": name, "input": inp, "status": "completed"})
        else:
            output.append({"id": "fc_" + uuid_hex(), "type": "function_call",
                           "call_id": call_id, "name": name, "arguments": args, "status": "completed"})
    usage = chat.get("usage") or {}
    return {
        "id": rid, "object": "response", "created_at": int(time.time()),
        "status": "completed", "model": requested_model, "output": output,
        "output_text": text, "parallel_tool_calls": True, "error": None,
        "incomplete_details": None,
        "usage": {
            "input_tokens": usage.get("prompt_tokens") or usage.get("input_tokens") or 0,
            "output_tokens": usage.get("completion_tokens") or usage.get("output_tokens") or 0,
            "total_tokens": usage.get("total_tokens") or 0,
        },
    }


def assistant_history_message_from_chat(chat: dict) -> dict:
    choice = (chat.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    tool_calls = message.get("tool_calls") or None
    msg = {"role": "assistant", "content": message.get("content") or ""}
    # DeepSeek 推理模型要求 reasoning_content 原样回传，否则 400
    if message.get("reasoning_content"):
        msg["reasoning_content"] = message["reasoning_content"]
    if tool_calls:
        msg["content"] = message.get("content") or None
        msg["tool_calls"] = tool_calls
    return msg


def _sse_event(event: str, data: dict) -> str:
    return "event: {0}\ndata: {1}\n\n".format(event, json.dumps(data, ensure_ascii=False))


def response_to_sse(response: dict) -> str:
    """把完整 Responses 对象转成 SSE 事件流（对齐 codex-bridge 的事件序列）。"""
    in_progress = dict(response)
    in_progress["status"] = "in_progress"
    in_progress["output"] = []
    events = [_sse_event("response.created", {"type": "response.created", "response": in_progress}),
              _sse_event("response.in_progress", {"type": "response.in_progress", "response": in_progress})]
    for output_index, item in enumerate(response.get("output") or []):
        if item.get("type") == "message":
            parts = item.get("content") or []
            text = "".join(p.get("text") or "" for p in parts if isinstance(p, dict))
            added = dict(item)
            added["status"] = "in_progress"
            added["content"] = []
            events.append(_sse_event("response.output_item.added",
                                     {"type": "response.output_item.added",
                                      "output_index": output_index, "item": added}))
            events.append(_sse_event("response.content_part.added",
                                     {"type": "response.content_part.added", "item_id": item.get("id"),
                                      "output_index": output_index, "content_index": 0,
                                      "part": {"type": "output_text", "text": "", "annotations": []}}))
            if text:
                events.append(_sse_event("response.output_text.delta",
                                         {"type": "response.output_text.delta", "item_id": item.get("id"),
                                          "output_index": output_index, "content_index": 0, "delta": text}))
            events.append(_sse_event("response.output_text.done",
                                     {"type": "response.output_text.done", "item_id": item.get("id"),
                                      "output_index": output_index, "content_index": 0, "text": text}))
            events.append(_sse_event("response.content_part.done",
                                     {"type": "response.content_part.done", "item_id": item.get("id"),
                                      "output_index": output_index, "content_index": 0,
                                      "part": {"type": "output_text", "text": text, "annotations": []}}))
            events.append(_sse_event("response.output_item.done",
                                     {"type": "response.output_item.done",
                                      "output_index": output_index, "item": item}))
        else:
            events.append(_sse_event("response.output_item.added",
                                     {"type": "response.output_item.added",
                                      "output_index": output_index, "item": item}))
            if item.get("type") == "function_call":
                events.append(_sse_event("response.function_call_arguments.delta",
                                         {"type": "response.function_call_arguments.delta",
                                          "item_id": item.get("id"), "output_index": output_index,
                                          "delta": item.get("arguments") or ""}))
                events.append(_sse_event("response.function_call_arguments.done",
                                         {"type": "response.function_call_arguments.done",
                                          "item_id": item.get("id"), "output_index": output_index,
                                          "arguments": item.get("arguments") or ""}))
            events.append(_sse_event("response.output_item.done",
                                     {"type": "response.output_item.done",
                                      "output_index": output_index, "item": item}))
    events.append(_sse_event("response.completed", {"type": "response.completed", "response": response}))
    events.append("data: [DONE]\n\n")
    return "".join(events)


def placeholder_response(rid: str, model, status: str = "completed") -> dict:
    return {"id": rid, "object": "response", "created_at": int(time.time()), "status": status,
            "model": model or None, "output": [], "output_text": "", "parallel_tool_calls": True,
            "error": None, "incomplete_details": None, "usage": None}

# ---------------------------------------------------------------------------
# 上游 HTTP 客户端
# ---------------------------------------------------------------------------

class RouterError(Exception):
    def __init__(self, status: int, message: str, code: str = "router_error"):
        super().__init__(message)
        self.status = status
        self.code = code


def http_call(method: str, url: str, payload: bytes | None, headers: dict, timeout: int = UPSTREAM_TIMEOUT):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme == "https":
        conn = http.client.HTTPSConnection(parts.hostname, parts.port or 443, timeout=timeout)
    else:
        conn = http.client.HTTPConnection(parts.hostname, parts.port or 80, timeout=timeout)
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    conn.request(method, path, body=payload, headers=headers)
    resp = conn.getresponse()
    return conn, resp


def upstream_auth_header(route: dict, incoming_bearer=None) -> dict:
    auth = route.get("auth") or "none"
    token = None
    if auth == "env":
        token = os.environ.get(route.get("env_key") or "")
    elif auth == "bearer":
        token = route.get("bearer")
    elif auth == "passthrough":
        token = incoming_bearer
    if not token:
        if auth in ("env", "passthrough"):
            label = route.get("env_key") or "Codex/OpenAI 登录态"
            raise RouterError(401,
                              "缺少 {0} 的 API Key（{1}）。请在环境变量设置后重启 Router，或在 GUI 里配置。".format(
                                  route.get("provider"), label),
                              "missing_provider_api_key")
        return {}
    return {"Authorization": "Bearer " + token}


def call_json_upstream(route: dict, payload: dict, incoming_bearer=None) -> dict:
    url = route["base_url"] + "/chat/completions"
    headers = {"Content-Type": "application/json", "Accept": "application/json",
               "Accept-Encoding": "identity"}
    headers.update(upstream_auth_header(route, incoming_bearer))
    conn, resp = http_call("POST", url, json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers)
    try:
        data = resp.read(MAX_BODY)
    finally:
        conn.close()
    if resp.status >= 400:
        raise RouterError(resp.status, data.decode("utf-8", "replace")[:800], "upstream_error")
    return json.loads(data.decode("utf-8", "replace"))

# ---------------------------------------------------------------------------
# 本地聚合 Router
# ---------------------------------------------------------------------------

class RouterHandler(BaseHTTPRequestHandler):
    server_version = "CodexModelSwitcher/2.0"
    protocol_version = "HTTP/1.1"

    def _is_ws_upgrade(self) -> bool:
        return (self.headers.get("Upgrade") or "").lower() == "websocket"

    def _reject_ws(self):
        """假装 WS 握手成功（101）后立即断开。
        codex 视为握手成功 → 流断开 → 直接回退 HTTP，不触发握手重试（比断开连接快）。
        不能回 400+JSON —— codex 0.147 会把业务错误直接退出而不 fallback。"""
        key = self.headers.get("Sec-WebSocket-Key") or ""
        accept = base64.b64encode(hashlib.sha1(
            (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("utf-8")).digest()).decode("ascii")
        try:
            self.send_response(101, "Switching Protocols")
            self.send_header("Upgrade", "websocket")
            self.send_header("Connection", "Upgrade")
            self.send_header("Sec-WebSocket-Accept", accept)
            self.end_headers()
        except Exception:
            pass
        self.close_connection = True
        try:
            self.connection.close()
        except Exception:
            pass

    def log_message(self, fmt, *args):
        pass

    def _send_bytes(self, code: int, body: bytes, headers: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, obj, code: int = 200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send_bytes(code, body, {"Content-Type": "application/json; charset=utf-8"})

    def _send_openai_error(self, code: int, message: str, err_code: str = "router_error"):
        self._send_json({"error": {"message": message, "type": "server_error" if code >= 500 else "invalid_request_error",
                                   "param": None, "code": err_code}}, code)

    def _read_body(self) -> bytes:
        encoding = (self.headers.get("Content-Encoding") or "identity").strip().lower()
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise RouterError(413, "请求体过大")
        if length:
            raw = self.rfile.read(length)
        elif (self.headers.get("Transfer-Encoding") or "").lower() == "chunked":
            raw = b""
            while True:
                size_line = self.rfile.readline().strip()
                try:
                    size = int(size_line.split(b";")[0], 16)
                except ValueError:
                    raise RouterError(400, "非法 chunked 编码")
                if size == 0:
                    self.rfile.readline()
                    break
                raw += self.rfile.read(size)
                self.rfile.readline()
                if len(raw) > MAX_BODY:
                    raise RouterError(413, "请求体过大")
        else:
            raw = b""
        return self._decode_body(raw, encoding)

    def _decode_body(self, raw: bytes, encoding: str) -> bytes:
        if encoding in ("", "identity"):
            return raw
        if encoding == "gzip" or encoding == "x-gzip":
            return gzip.decompress(raw)
        if encoding == "deflate":
            return zlib.decompress(raw)
        if encoding == "br":
            try:
                return zlib.decompress(raw, -zlib.MAX_WBITS)
            except Exception:
                return raw
        if encoding == "zstd":
            if _zstd is not None:
                return _zstd.ZstdDecompressor().decompress(raw, max_output_size=MAX_BODY)
            raise RouterError(415, "收到 zstd 压缩请求体，但未安装 zstandard 库。请执行：pip install zstandard")
        raise RouterError(415, "不支持的 Content-Encoding: {0}".format(encoding))

    def _json_body(self) -> dict:
        try:
            obj = json.loads(self._read_body().decode("utf-8") or "{}")
        except RouterError:
            raise
        except Exception:
            raise RouterError(400, "请求体不是合法 JSON", "invalid_json")
        return obj if isinstance(obj, dict) else {}

    def _catalog(self) -> dict:
        try:
            catalog = json.loads(read_text(self.server.catalog_path))
        except Exception:
            catalog = getattr(self.server, "last_catalog", None)
            if catalog is None:
                raise RouterError(500, "无法读取 catalog.json", "catalog_read_error")
        self.server.last_catalog = catalog
        return catalog

    def _incoming_bearer(self):
        auth = self.headers.get("Authorization") or ""
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        return None

    def _respond_404(self):
        self._send_openai_error(404, "No route for {0} {1}".format(self.command, self.path))

    def do_GET(self):
        if self._is_ws_upgrade():
            self._reject_ws()
            return
        path = urllib.parse.urlparse(self.path).path
        try:
            if path == "/health":
                catalog = self._catalog()
                self._send_json({"ok": True, "port": self.server.server_address[1],
                                 "models": [r["id"] for r in slot_routes(catalog)]})
                return
            if path in ("/v1/models", "/models"):
                catalog = self._catalog()
                data = [{"id": r["id"], "object": "model", "created": 0, "owned_by": r["provider"]}
                        for r in slot_routes(catalog)]
                self.server.log_line("GET /v1/models -> {0} (from {1})".format(
                    [d["id"] for d in data], self.client_address[0]))
                self._send_json({"object": "list", "data": data})
                return
            if path in ("/model-catalog.json", "/v1/model-catalog.json"):
                self._send_json(build_model_catalog(self._catalog()))
                return
            if path in ("/v1/responses", "/responses"):
                self._send_json({"object": "list", "data": [], "has_more": False})
                return
            m = re.match(r"^/(?:v1/)?responses/([^/]+)$", path)
            if m:
                rid = urllib.parse.unquote(m.group(1))
                resp = self.server.history.get_response(rid) or placeholder_response(rid, None)
                self._send_json(resp)
                return
            self._respond_404()
        except RouterError as e:
            self._send_openai_error(e.status, str(e), e.code)
        except Exception as e:
            self._send_openai_error(500, str(e))

    def do_POST(self):
        if self._is_ws_upgrade():
            self._reject_ws()
            return
        path = urllib.parse.urlparse(self.path).path
        try:
            if path in ("/v1/responses", "/responses"):
                self._handle_responses()
                return
            m = re.match(r"^/(?:v1/)?responses/([^/]+)/cancel$", path)
            if m:
                rid = urllib.parse.unquote(m.group(1))
                self._send_json(placeholder_response(rid, None, "cancelled"))
                return
            self._respond_404()
        except RouterError as e:
            self._send_openai_error(e.status, str(e), e.code)
        except Exception as e:
            self._send_openai_error(500, str(e))

    def do_PATCH(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            if path in ("/v1/responses", "/responses") or re.match(r"^/(?:v1/)?responses/[^/]+(/model_settings)?$", path):
                body = self._json_body()
                self._send_json({"ok": True, "object": "codexbridge.model_settings",
                                 "model": body.get("model") or None,
                                 "model_reasoning_effort": body.get("model_reasoning_effort") or None})
                return
            self._respond_404()
        except RouterError as e:
            self._send_openai_error(e.status, str(e), e.code)
        except Exception as e:
            self._send_openai_error(500, str(e))

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,PATCH,PUT,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "authorization,content-type")
        self.send_header("Connection", "close")
        self.end_headers()

    def _handle_responses(self):
        body = self._json_body()
        requested = body.get("model")
        catalog = self._catalog()
        route = find_route(catalog, requested)
        if route is None:
            avail = ", ".join(r["id"] for r in slot_routes(catalog)) or "(空)"
            raise RouterError(404, "模型未配置：{0}。可用模型：{1}".format(requested, avail),
                              "model_not_configured")
        self.server.log_line("-> route={0} api={1} upstream_model={2} model={3}".format(
            route["id"], route["wire_api"], route["model"], requested))
        if route["wire_api"] == "responses":
            self._proxy_responses(body, route)
        else:
            self._proxy_chat(body, route)

    def _proxy_responses(self, body: dict, route: dict):
        """responses 上游：改 model 后直接透传（含 SSE 流）。"""
        payload = json.loads(json.dumps(body))
        payload["model"] = route["model"]
        normalize_tool_schemas(payload)
        url = route["base_url"] + "/responses"
        headers = {"Content-Type": "application/json",
                   "Accept": "text/event-stream" if payload.get("stream") else "application/json",
                   "Accept-Encoding": "identity"}
        headers.update(upstream_auth_header(route, self._incoming_bearer()))
        conn, resp = http_call("POST", url, json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers)
        if resp.status >= 400:
            data = resp.read(MAX_BODY).decode("utf-8", "replace")
            conn.close()
            self._send_openai_error(resp.status, data[:800], "upstream_error")
            return
        ctype = resp.getheader("Content-Type") or "application/json"
        self.send_response(resp.status)
        self.send_header("Content-Type", ctype)
        self.send_header("Connection", "close")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        try:
            while True:
                chunk = resp.read1(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        finally:
            conn.close()

    def _proxy_chat(self, body: dict, route: dict):
        """chat 上游：Responses <-> Chat Completions 双向转换。"""
        _t0 = time.time()
        normalize_tool_schemas(body)
        payload, source_messages, custom_names = responses_to_chat_request(body, route, self.server.history)
        _t1 = time.time()
        if body.get("stream") and not _is_compaction_request(body):
            # 流式路径：上游流式生成，增量 SSE 转发（首字更快）
            payload["stream"] = True
            self._proxy_chat_stream(body, route, payload, source_messages, custom_names)
            return
        try:
            chat = call_json_upstream(route, payload, self._incoming_bearer())
        except RouterError as e:
            msgs = payload.get("messages") or []
            summary = []
            for m in msgs:
                s = {"role": m.get("role")}
                if m.get("reasoning_content"):
                    s["has_rc"] = str(m["reasoning_content"])[:40]
                if m.get("reasoning"):
                    s["has_reasoning"] = True
                c = m.get("content")
                if isinstance(c, str):
                    s["clen"] = len(c)
                    s["cs"] = len(c.strip())
                elif isinstance(c, list):
                    s["ct"] = [p.get("type") for p in c if isinstance(p, dict)]
                if m.get("tool_calls"):
                    s["ntc"] = len(m["tool_calls"])
                if m.get("tool_call_id"):
                    s["tcid"] = str(m["tool_call_id"])[:12]
                summary.append(s)
            self.server.log_line("UPSTREAM_ERROR code={0} n_msgs={1} msgs={2}".format(
                getattr(e, "code", "?"), len(msgs), json.dumps(summary, ensure_ascii=False)))
            try:
                # 完整请求 dump 到文件，便于离线重放复现
                with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                       "debug-request.json"), "w", encoding="utf-8") as f:
                    json.dump(payload, f, ensure_ascii=False)
            except Exception:
                pass
            raise
        response = chat_to_responses(chat, body.get("model") or route["id"], custom_names)
        if _is_compaction_request(body):
            # Codex 远程压缩期待恰好 1 个 compaction output item；
            # 第三方模型不会输出 Codex 私有格式，把响应文本包装成 compaction 项
            text = response.get("output_text") or ""
            response["output"] = [{"type": "compaction",
                                   "id": "cmp_" + uuid_hex(),
                                   "encrypted_content": text or ""}]
            response["output_text"] = ""
        rid = response["id"]
        self.server.history.record(rid, source_messages + [assistant_history_message_from_chat(chat)])
        self.server.history.record_response(rid, response)
        self.server.log_line("<- route={0} resp={1} output_items={2}".format(
            route["id"], rid, len(response.get("output") or [])))
        self.server.log_line("TIMING route={0} convert={1:.2f}s upstream={2:.2f}s total={3:.2f}s".format(
            route["id"], _t1 - _t0, time.time() - _t1, time.time() - _t0))
        if body.get("stream"):
            sse = response_to_sse(response).encode("utf-8")
            self._send_bytes(200, sse, {"Content-Type": "text/event-stream; charset=utf-8",
                                        "Cache-Control": "no-cache", "Connection": "close"})
        else:
            self._send_json(response)

    def _stream_send(self, event: str, data: dict):
        payload = "event: {0}\ndata: {1}\n\n".format(event, json.dumps(data, ensure_ascii=False)).encode("utf-8")
        self.wfile.write(payload)
        self.wfile.flush()

    def _proxy_chat_stream(self, body: dict, route: dict, payload: dict,
                           source_messages: list, custom_names: list):
        """流式转发：上游 Chat Completions SSE -> Responses SSE 增量输出。"""
        url = route["base_url"] + "/chat/completions"
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream",
                   "Accept-Encoding": "identity"}
        headers.update(upstream_auth_header(route, self._incoming_bearer()))
        conn, resp = http_call("POST", url, json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers)
        if resp.status >= 400:
            data = resp.read(MAX_BODY).decode("utf-8", "replace")
            conn.close()
            self._send_openai_error(resp.status, data[:800], "upstream_error")
            return
        rid = "resp_" + uuid_hex()
        item_id = "msg_" + uuid_hex()
        requested = body.get("model") or route["id"]
        response = {"id": rid, "object": "response", "created_at": int(time.time()), "status": "in_progress",
                    "model": requested, "output": [], "output_text": "", "parallel_tool_calls": True,
                    "error": None, "incomplete_details": None, "usage": None}
        text_parts: list = []
        reasoning_parts: list = []
        tool_acc: dict = {}
        item_started = False
        _stream_t0 = time.time()
        _first_content_t: float | None = None
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self._stream_send("response.created", {"type": "response.created", "response": dict(response)})
            self._stream_send("response.in_progress", {"type": "response.in_progress", "response": dict(response)})
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    evt = json.loads(data_str)
                except Exception:
                    continue
                choices = evt.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                if delta.get("reasoning_content"):
                    reasoning_parts.append(delta["reasoning_content"])
                if delta.get("content"):
                    if _first_content_t is None:
                        _first_content_t = time.time()
                    text_parts.append(delta["content"])
                    if not item_started:
                        self._stream_send("response.output_item.added", {
                            "type": "response.output_item.added", "output_index": 0,
                            "item": {"id": item_id, "type": "message", "role": "assistant",
                                     "status": "in_progress", "content": []}})
                        self._stream_send("response.content_part.added", {
                            "type": "response.content_part.added", "item_id": item_id,
                            "output_index": 0, "content_index": 0,
                            "part": {"type": "output_text", "text": "", "annotations": []}})
                        item_started = True
                    self._stream_send("response.output_text.delta", {
                        "type": "response.output_text.delta", "item_id": item_id,
                        "output_index": 0, "content_index": 0, "delta": delta["content"]})
                for tc in delta.get("tool_calls") or []:
                    idx = tc.get("index", 0)
                    acc = tool_acc.setdefault(idx, {"id": "", "name": "", "args": ""})
                    if tc.get("id"):
                        acc["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        acc["name"] = fn["name"]
                    if fn.get("arguments"):
                        acc["args"] += fn["arguments"]
            text = "".join(text_parts)
            output: list = []
            if text or not tool_acc:
                msg_item = {"id": item_id, "type": "message", "role": "assistant", "status": "completed",
                            "content": [{"type": "output_text", "text": text, "annotations": []}]}
                output.append(msg_item)
                if item_started:
                    self._stream_send("response.output_text.done", {
                        "type": "response.output_text.done", "item_id": item_id,
                        "output_index": 0, "content_index": 0, "text": text})
                    self._stream_send("response.content_part.done", {
                        "type": "response.content_part.done", "item_id": item_id,
                        "output_index": 0, "content_index": 0,
                        "part": {"type": "output_text", "text": text, "annotations": []}})
                    self._stream_send("response.output_item.done", {
                        "type": "response.output_item.done", "output_index": 0, "item": msg_item})
            for idx in sorted(tool_acc):
                acc = tool_acc[idx]
                fc_item = {"id": "fc_" + uuid_hex(), "type": "function_call", "status": "completed",
                           "call_id": acc["id"] or "call_" + uuid_hex(),
                           "name": acc["name"] or "", "arguments": acc["args"] or "{}"}
                output.append(fc_item)
                oi = len(output) - 1
                self._stream_send("response.output_item.added", {
                    "type": "response.output_item.added", "output_index": oi, "item": fc_item})
                self._stream_send("response.function_call_arguments.done", {
                    "type": "response.function_call_arguments.done", "item_id": fc_item["id"],
                    "output_index": oi, "arguments": fc_item["arguments"]})
                self._stream_send("response.output_item.done", {
                    "type": "response.output_item.done", "output_index": oi, "item": fc_item})
            response["output"] = output
            response["output_text"] = text
            response["status"] = "completed"
            self._stream_send("response.completed", {"type": "response.completed", "response": response})
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        finally:
            conn.close()
        chat = {"choices": [{"message": {"role": "assistant", "content": text or None,
                                         "reasoning_content": "".join(reasoning_parts) or None,
                                         "tool_calls": [{"id": acc["id"] or "call_" + uuid_hex(), "type": "function",
                                                         "function": {"name": acc["name"] or "", "arguments": acc["args"] or "{}"}}
                                                        for acc in tool_acc.values()] or None}}]}
        self.server.history.record(rid, source_messages + [assistant_history_message_from_chat(chat)])
        self.server.history.record_response(rid, response)
        self.server.log_line("<- route={0} resp={1} output_items={2} (stream)".format(
            route["id"], rid, len(output)))
        self.server.log_line("TIMING-STREAM route={0} ttft={1:.1f}s total={2:.1f}s thinking={3} chars".format(
            route["id"], (_first_content_t - _stream_t0) if _first_content_t else -1.0,
            time.time() - _stream_t0, len("".join(reasoning_parts))))

class RouterRuntime:
    def __init__(self, catalog_path, host: str = "127.0.0.1", port: int = DEFAULT_ROUTER_PORT):
        self.catalog_path = Path(catalog_path)
        self.host = host
        self.port = port
        self.history = HistoryStore()
        self.httpd = None
        self.thread = None
        self.last_catalog = None

    @property
    def url(self) -> str:
        return "http://{0}:{1}/v1".format(self.host, self.port)

    def serve_forever(self):
        self.httpd = ThreadingHTTPServer((self.host, self.port), RouterHandler)
        self.httpd.daemon_threads = True
        self.httpd.catalog_path = str(self.catalog_path)
        self.httpd.history = self.history
        self.httpd.last_catalog = self.last_catalog
        self.httpd.log_line = lambda line: print("[{0}] {1}".format(
            datetime.datetime.now().strftime("%H:%M:%S"), line), flush=True)
        print("Codex 聚合 Router 已启动：{0}".format(self.url))
        print("模型槽位：{0}".format(", ".join(r["id"] for r in slot_routes(self._load_catalog()))))
        print("按 Ctrl+C 停止。")
        try:
            self.httpd.serve_forever()
        finally:
            self.httpd.server_close()

    def _load_catalog(self) -> dict:
        try:
            return json.loads(read_text(self.catalog_path))
        except Exception:
            return {"providers": [], "slots": []}

    def start_in_thread(self):
        self.thread = threading.Thread(target=self.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None


def router_health(port: int = DEFAULT_ROUTER_PORT, timeout: float = 2.0) -> bool:
    try:
        req = urllib.request.Request("http://127.0.0.1:{0}/health".format(port),
                                     headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
            return bool(data.get("ok"))
    except Exception:
        return False


def router_start(port: int = DEFAULT_ROUTER_PORT, catalog_path: str | None = None):
    if router_health(port):
        print("Router 已在运行（端口 {0}）。".format(port))
        return
    if not sys.executable:
        raise RuntimeError("无法定位 Python 解释器")
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    log = open(LOG_FILE, "ab")
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | 0x08000000
    cmd = [sys.executable, str(TOOL_DIR / "codex_switcher.py"), "router", "--serve", "--port", str(port)]
    if catalog_path:
        cmd += ["--catalog", str(catalog_path)]
    proc = subprocess.Popen(cmd,
        stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=flags,
        cwd=str(TOOL_DIR))
    PID_FILE.write_text(str(proc.pid), encoding="utf-8")
    for _ in range(50):
        if router_health(port):
            print("Router 已启动：http://127.0.0.1:{0}/v1 （PID {1}）".format(port, proc.pid))
            return
        time.sleep(0.2)
    raise RuntimeError("Router 启动超时，请查看 {0}".format(LOG_FILE))


def _kill_pid(pid: int) -> bool:
    try:
        r = subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=15)
        if r.returncode == 0:
            return True
    except Exception:
        pass
    try:
        os.kill(pid, signal.SIGTERM)
        return True
    except Exception:
        pass
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        "Stop-Process -Id {0} -Force -ErrorAction SilentlyContinue".format(pid)],
                       capture_output=True, timeout=15)
        return True
    except Exception:
        pass
    return False


def router_stop(port: int = DEFAULT_ROUTER_PORT):
    target_pids: list[int] = []
    if PID_FILE.exists():
        try:
            target_pids.append(int(PID_FILE.read_text(encoding="utf-8").strip()))
        except Exception:
            pass
        try:
            PID_FILE.unlink()
        except Exception:
            pass
    if router_health(port):
        try:
            out = subprocess.run(["netstat", "-ano"], capture_output=True, timeout=15).stdout.decode("gbk", "replace")
            for line in out.splitlines():
                if "127.0.0.1:{0}".format(port) in line and "LISTENING" in line:
                    parts = line.split()
                    if parts and parts[-1].isdigit():
                        target_pids.append(int(parts[-1]))
        except Exception:
            pass
    for pid in target_pids:
        _kill_pid(pid)
        time.sleep(0.3)
    if router_health(port):
        print("Router 仍在运行（PID {0}），可能被系统拒绝终止，请手动结束该进程。".format(target_pids))
    else:
        print("Router 已停止。")


def router_status(port: int = DEFAULT_ROUTER_PORT):
    ok = router_health(port)
    print("Router 状态：{0}（{1}）".format("运行中" if ok else "未运行",
                                        "http://127.0.0.1:{0}/v1".format(port)))
    if ok:
        catalog = load_catalog(DEFAULT_CATALOG, DEFAULT_CONFIG)
        for r in slot_routes(catalog):
            print("  {0:<10} {1:<6} {2} -> {3}".format(r["id"], r["wire_api"],
                                                       r["display_name"], r["model"]))
    return 0 if ok else 1

# ---------------------------------------------------------------------------
# 命令行
# ---------------------------------------------------------------------------

def cmd_status(args):
    cfg = Path(args.config)
    if not cfg.exists():
        print("配置文件不存在：{0}".format(cfg))
        sys.exit(1)
    text, data = current_state(cfg)
    print("配置文件：{0}".format(cfg))
    print("当前模型：{0}".format(data.get("model", "(未设置)")))
    print("当前 provider：{0}".format(data.get("model_provider", "(未设置)")))
    print("openai_base_url：{0}".format(data.get("openai_base_url", "(未桥接)")))
    print("model_catalog_json：{0}".format(data.get("model_catalog_json", "(未设置)")))
    print("Router 状态：{0}".format("运行中" if router_health(args.port) else "未运行"))


def cmd_list(args):
    catalog = load_catalog(Path(args.catalog), Path(args.config))
    cfg = Path(args.config)
    print("模型库：{0}（{1} 个 provider，{2} 个槽位）".format(
        args.catalog, len(catalog.get("providers", [])), len(catalog.get("slots", []))))
    for p in catalog.get("providers", []):
        print("[{0}] {1}  wire_api={2}  base_url={3}".format(
            p["id"], p.get("name", ""), p.get("wire_api"), p.get("base_url", "")))
        for m in (p.get("models") or []):
            print("    - {0}".format(m))
    print("--- 槽位 ---")
    for i, s in enumerate(catalog.get("slots", []), 1):
        route = resolve_route(catalog, s)
        if route:
            print("  slot-{0:<3} {1:<6} {2} -> {3} ({4})".format(
                i, route["wire_api"], s.get("id"), route["model"], route["display_name"]))
        else:
            print("  slot-{0}  (无效绑定 provider={1})".format(i, s.get("provider")))


def cmd_providers(args):
    catalog = load_catalog(Path(args.catalog), Path(args.config))
    for p in catalog.get("providers", []):
        print("{0:<20} {1:<12} wire_api={2:<10} models={3}".format(
            p["id"], p.get("name", ""), p.get("wire_api"),
            ",".join(p.get("models") or []) or "(空)"))


def cmd_slots(args):
    catalog = load_catalog(Path(args.catalog), Path(args.config))
    slots = catalog.get("slots", [])
    if not slots:
        print("还没有槽位。用 switch 或 slot 命令分配。")
        return
    for i, s in enumerate(slots, 1):
        route = resolve_route(catalog, s)
        if route:
            print("{0:<8} {1:<28} {2:<8} {3}".format(
                s.get("id"), route["display_name"], route["wire_api"], route["model"]))
        else:
            print("{0:<8} (无效绑定 provider={1})".format(s.get("id"), s.get("provider")))


def _assign_slot(catalog: dict, provider: str, model: str, slot_index: int | None,
                 display_name: str | None, slot_id: str | None) -> dict:
    entry = find_provider(catalog, provider)
    if entry is None:
        raise ValueError("模型库中没有 provider：{0}（可用 add 命令添加）".format(provider))
    if model not in (entry.get("models") or []) and (entry.get("models") or []):
        print("[提示] '{0}' 不在 provider '{1}' 的模型列表里，将直接写入（请确认上游支持）。".format(model, provider))
    slots = catalog.get("slots") or []
    if slot_index is not None:
        idx = slot_index - 1
        if not (0 <= idx < SLOT_COUNT):
            raise ValueError("槽位号必须是 1..{0}".format(SLOT_COUNT))
    else:
        existing = None
        for s in slots:
            if s.get("provider") == provider and s.get("model") == model:
                existing = s
                break
        if existing:
            return existing
        if len(slots) < SLOT_COUNT:
            idx = len(slots)
        else:
            idx = 0
    while len(slots) <= idx:
        slots.append({"id": "slot-{0}".format(len(slots) + 1)})
    slots[idx] = {
        "id": slot_id or "slot-{0}".format(idx + 1),
        "provider": provider,
        "model": model,
        "display_name": display_name or model,
    }
    catalog["slots"] = slots
    return slots[idx]


def cmd_switch(args):
    catalog_path = Path(args.catalog)
    catalog = load_catalog(catalog_path, Path(args.config))
    model = args.model
    provider = None
    if "/" in model and model.count("/") == 1:
        provider, model = model.split("/", 1)
    if provider is None:
        matched = None
        for p in catalog.get("providers", []):
            if any(str(x).lower() == model.lower() for x in (p.get("models") or [])):
                matched = p["id"]
                break
        if matched is None:
            raise ValueError("找不到模型 '{0}'，请用 provider/模型 显式指定，或先用 add 添加 provider。".format(model))
        provider = matched
    slot_index = None
    if args.slot is not None:
        slot_index = args.slot
    slot = _assign_slot(catalog, provider, model, slot_index, args.name, args.slot_id)
    if args.dry_run:
        print("[dry-run] 将绑定槽位 {0} <- {1}/{2}".format(slot["id"], provider or "?", model))
        return
    save_catalog(catalog_path, catalog)
    result = sync_all(catalog_path, Path(args.config), args.port)
    print("已切换：槽位 {0} -> {1}/{2}".format(slot["id"], slot["provider"], slot["model"]))
    _print_sync_result(result)
    if not router_health(args.port):
        print("[提示] Router 未运行。请执行：python codex_switcher.py router --start")


def _print_sync_result(result: dict):
    if result["bridge"]["changed"]:
        print("已更新 config.toml（备份：{0}）".format(result["bridge"]["backup"]))
    else:
        print("config.toml 已是桥接状态，无需改动。")
    print("已生成 model-catalog.json（{0} 个模型槽位）。".format(len(result["slots"])))
    print("已失效 Codex models_cache，模型栏无需重启即可刷新。"
          if result["cache_invalidated"] else "[警告] models_cache 失效写入失败。")


def cmd_slot(args):
    catalog_path = Path(args.catalog)
    catalog = load_catalog(catalog_path, Path(args.config))
    provider, model = args.value.split("/", 1) if "/" in args.value else (args.value, args.value)
    _assign_slot(catalog, provider, model, args.index, args.name, None)
    save_catalog(catalog_path, catalog)
    sync_all(catalog_path, Path(args.config), args.port)
    print("已设置槽位 {0}：{1}/{2}".format(args.index, provider, model))


def cmd_apply(args):
    catalog_path = Path(args.catalog)
    cfg_path = Path(args.config)
    catalog = load_catalog(catalog_path, cfg_path)
    if not slot_routes(catalog):
        print("[提示] 还没有可用槽位。先用 switch / slot 分配，或检查 provider 配置。")
    result = sync_all(catalog_path, cfg_path, args.port)
    print("已应用聚合配置：")
    _print_sync_result(result)
    print("Router 地址：http://127.0.0.1:{0}/v1".format(args.port))
    if not router_health(args.port):
        print("请启动 Router：python codex_switcher.py router --start")


def cmd_revert(args):
    cfg = Path(args.config)
    if not cfg.exists():
        print("配置文件不存在：{0}".format(cfg))
        sys.exit(1)
    res = revert_bridge(cfg)
    print("已还原 config.toml <- {0}".format(res["restored"]))
    if res["current_backup"]:
        print("还原前备份：{0}".format(res["current_backup"]))


def cmd_add(args):
    if not ID_RE.match(args.id):
        print("provider id 只能包含字母、数字、下划线、连字符。")
        sys.exit(1)
    if args.wire_api not in WIRE_API_CHOICES:
        print("wire_api 只能是 {0} 之一。".format("/".join(WIRE_API_CHOICES)))
        sys.exit(1)
    models = [x.strip() for x in args.models.split(",") if x.strip()] if args.models else []
    env_key = args.env_key
    bearer = args.bearer
    if env_key and looks_like_api_key(env_key):
        bearer = env_key
        env_key = None
    entry = {
        "id": args.id,
        "name": args.name or args.id,
        "wire_api": args.wire_api,
        "base_url": args.base_url,
        "env_key": env_key,
        "bearer": bearer,
        "requires_openai_auth": args.openai_auth,
        "models": models,
        "default_model": args.default_model or (models[0] if models else None),
        "drop_params": [x.strip() for x in args.drop_params.split(",") if x.strip()] if args.drop_params else None,
        "note": args.note or "",
    }
    if entry["drop_params"] is None:
        entry.pop("drop_params", None)
    catalog_path = Path(args.catalog)
    catalog = load_catalog(catalog_path, Path(args.config))
    for i, p in enumerate(catalog.get("providers", [])):
        if p.get("id") == args.id:
            catalog["providers"][i] = entry
            save_catalog(catalog_path, catalog)
            print("已更新 provider：{0}".format(args.id))
            return
    catalog["providers"].append(entry)
    save_catalog(catalog_path, catalog)
    print("已添加 provider：{0}".format(args.id))


def cmd_remove(args):
    catalog_path = Path(args.catalog)
    catalog = load_catalog(catalog_path, Path(args.config))
    before = len(catalog.get("providers", []))
    catalog["providers"] = [p for p in catalog.get("providers", []) if p.get("id") != args.id]
    catalog["slots"] = [s for s in catalog.get("slots", []) if s.get("provider") != args.id]
    if len(catalog["providers"]) == before:
        print("模型库中没有 provider：{0}".format(args.id))
        sys.exit(1)
    save_catalog(catalog_path, catalog)
    print("已从模型库移除：{0}（不影响 config.toml 中已有的定义）".format(args.id))


def cmd_probe(args):
    catalog = load_catalog(Path(args.catalog), Path(args.config))
    entry = find_provider(catalog, args.id)
    if entry is None:
        print("模型库中没有 provider：{0}".format(args.id))
        sys.exit(1)
    base = (entry.get("base_url") or "").strip()
    print("探测 {0} -> {1}".format(entry["id"], base or "(未设置 base_url)"))
    if not base:
        sys.exit(1)
    token = entry.get("bearer")
    if not token and entry.get("env_key"):
        token = os.environ.get(entry.get("env_key") or "")
    ids, info = probe_models(base, token=token, timeout=args.timeout)
    if ids is None:
        print("探测失败：{0}".format(info))
        sys.exit(1)
    print("来自 {0}".format(info))
    for i in ids:
        print("  - {0}".format(i))
    print("共 {0} 个模型。".format(len(ids)))


def cmd_backup(args):
    cfg = Path(args.config)
    if not cfg.exists():
        print("配置文件不存在：{0}".format(cfg))
        sys.exit(1)
    f = make_backup(cfg)
    print("已备份：{0}".format(f))


def cmd_restore(args):
    src = Path(args.file)
    if not src.exists():
        print("备份文件不存在：{0}".format(src))
        sys.exit(1)
    try:
        parse_toml(read_text(src))
    except Exception as e:
        print("备份文件不是有效的 TOML：{0}".format(e))
        sys.exit(1)
    cfg = Path(args.config)
    current_backup = None
    if cfg.exists():
        current_backup = make_backup(cfg, "before-restore")
        print("已备份当前配置：{0}".format(current_backup))
    shutil.copy2(src, cfg)
    print("已恢复：{0} -> {1}".format(src, cfg))


UI_PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>Codex 模型热切换器 v2</title>
<style>
body{font-family:'Segoe UI','Microsoft YaHei',sans-serif;margin:24px;max-width:1080px;color:#1f2328}
h1{font-size:20px} h2{font-size:15px;margin:18px 0 8px}
.badge{padding:2px 8px;border-radius:10px;font-size:12px;color:#fff}
.ok{background:#1a7f37}.bad{background:#cf222e}.off{background:#6e7781}
table{border-collapse:collapse;width:100%;margin:6px 0}
th,td{border:1px solid #d0d7de;padding:6px 8px;font-size:13px;text-align:left;vertical-align:top}
th{background:#f6f8fa} select,input[type=text]{padding:3px;width:100%;box-sizing:border-box}
button{background:#f6f8fa;border:1px solid #d0d7de;border-radius:6px;cursor:pointer;padding:6px 14px;margin:2px 4px}
button.primary{background:#0969da;color:#fff;border-color:#0969da}
button.danger{color:#cf222e}
button.start{background:#1e8449;color:#fff;border-color:#1e8449}
button.stop{background:#c0392b;color:#fff;border-color:#c0392b}
#msg{margin:10px 0;font-size:13px;white-space:pre-wrap;color:#57606a}
code{background:#f6f8fa;padding:1px 5px;border-radius:4px;font-size:12px}
.form-row{display:flex;gap:8px;flex-wrap:wrap;margin:6px 0;align-items:center}
.form-row input,.form-row select{width:auto;flex:1;min-width:130px}
.hint{font-size:12px;color:#57606a}
</style>
</head>
<body>
<h1>Codex 模型热切换器 v2（聚合代理）</h1>
<div id="status"></div>
<hr>
<h2>槽位绑定（模型选择器里会按顺序显示这些模型）</h2>
<table id="slots"><thead><tr>
<th>槽位</th><th>Provider</th><th>模型</th><th>显示名</th><th>操作</th>
</tr></thead><tbody></tbody></table>
<div>
<button class="primary" onclick="saveSlots()">保存槽位并应用</button>
<button onclick="appendSlot()">添加槽位</button>
<button onclick="applyConfig()">应用 config.toml + 目录 + 失效缓存</button>
<button class="start" onclick="startRouter()">启动 Router</button>
<button class="stop" onclick="stopRouter()">停止 Router</button>
<button onclick="revert()">还原 config.toml（接入前备份）</button>
<button onclick="loadState()">刷新</button>
</div>
<div id="msg"></div>
<hr>
<h2>Provider 管理（添加 / 编辑 Provider 和它的模型列表）</h2>
<table id="providers"><thead><tr>
<th>id</th><th>名称</th><th>wire_api</th><th>base_url</th><th>认证 / API Key</th><th>模型（逗号分隔）</th><th>操作</th>
</tr></thead><tbody></tbody></table>
<h2>添加 / 更新 Provider</h2>
<div class="form-row">
<input id="f_id" placeholder="id，如 my-provider">
<input id="f_name" placeholder="名称">
<select id="f_wire">
  <option value="chat">chat（Chat Completions）</option>
  <option value="responses">responses（Responses 透传）</option>
</select>
<input id="f_base" placeholder="base_url，如 https://api.xxx.com/v1" style="flex:1.5">
<input id="f_env" placeholder="环境变量名（如 DEEPSEEK_API_KEY），或直接填 sk- 开头的 Key（自动识别）" style="flex:3">
</div>
<div class="form-row">
<input id="f_models" placeholder="模型列表（逗号分隔），如 deepseek-chat,deepseek-reasoner" style="flex:3">
<button class="primary" onclick="addProvider()">添加 / 更新 Provider</button>
</div>
<p class="hint">提示：Provider 的模型列表只是&quot;可选清单&quot;；把它填到上面的槽位表（或点&quot;探测&quot;自动获取）后，才会出现在 Codex 模型选择器里。</p>
<script>
var state=null;
function msg(t){document.getElementById('msg').textContent=t;}
function esc(s){return String(s==null?'':s).replace(/[&<>"]/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];});}
function renderStatus(){
  var el=document.getElementById('status');
  var r=state.router; var b=state.bridge;
  el.innerHTML='Router：<span class="badge '+(r.running?'ok':'off')+'">'+(r.running?'运行中':'未运行')+'</span> '
    +'<code>http://127.0.0.1:'+r.port+'/v1</code>　config.toml：'
    +(b.applied?'<span class="badge ok">已桥接</span>':'<span class="badge off">未桥接</span>')
    +'　模型数：'+state.models.length;
}
function providerModels(pid){var p=state.providers.find(function(x){return x.id===pid;});return p?(p.models||[]):[];}
function renderSlots(){
  var tb=document.querySelector('#slots tbody'); tb.innerHTML='';
  state.slots.forEach(function(s,i){
    var tr=document.createElement('tr');
    tr.innerHTML='<td>'+esc(s.id)+'</td>'
      +'<td><select data-k="provider" data-i="'+i+'" onchange="syncModels('+i+')">'+state.providers.map(function(p){
           return '<option value="'+esc(p.id)+'"'+(p.id===s.provider?' selected':'')+'>'+esc(p.id)+'</option>';}).join('')+'</select></td>'
      +'<td><input type="text" data-k="model" data-i="'+i+'" list="model-list-'+i+'" value="'+esc(s.model)+'"><datalist id="model-list-'+i+'"></datalist></td>'
      +'<td><input type="text" data-k="display_name" data-i="'+i+'" value="'+esc(s.display_name||s.model)+'"></td>'
      +'<td><button class="danger" onclick="removeSlot('+i+')">删除</button></td>';
    tb.appendChild(tr);
    syncModels(i);
  });
}
function appendSlot(){
  var n=1;
  state.slots.forEach(function(s){var m=String(s.id||'').match(/slot-(\\d+)$/);if(m)n=Math.max(n,parseInt(m[1],10)+1);});
  var pid=state.providers.length?state.providers[0].id:'';
  state.slots.push({id:'slot-'+n,provider:pid,model:'',display_name:''});
  renderSlots();
}
function removeSlot(i){
  state.slots.splice(i,1);
  renderSlots();
}
function syncModels(i){
  var sel=document.querySelector('[data-k="provider"][data-i="'+i+'"]');
  var dl=document.getElementById('model-list-'+i);
  if(!sel||!dl)return;
  dl.innerHTML=providerModels(sel.value).map(function(m){return '<option value="'+esc(m)+'">';}).join('');
}
function renderProviders(){
  var tb=document.querySelector('#providers tbody'); tb.innerHTML='';
  state.providers.forEach(function(p){
    var tr=document.createElement('tr');
    tr.innerHTML='<td>'+esc(p.id)+'</td><td>'+esc(p.name)+'</td><td>'+esc(p.wire_api)+'</td>'
      +'<td><code>'+esc(p.base_url)+'</code></td><td>'+esc(p.auth_label||'')+'</td>'
      +'<td><input type="text" id="pm-'+esc(p.id)+'" value="'+esc((p.models||[]).join(','))+'"></td>'
      +'<td><button onclick="saveProvider(\\''+esc(p.id)+'\\')">保存模型</button>'
      +'<button onclick="probe(\\''+esc(p.id)+'\\')">探测</button>'
      +'<button class="danger" onclick="removeProvider(\\''+esc(p.id)+'\\')">删除</button></td>';
    tb.appendChild(tr);
  });
}
function collectSlots(){
  return Array.prototype.slice.call(document.querySelectorAll('#slots tbody tr')).map(function(tr){
    var o={id:tr.cells[0].textContent.trim()};
    tr.querySelectorAll('[data-k]').forEach(function(inp){
      o[inp.getAttribute('data-k')]=inp.value.trim();});
    return o;
  });
}
function saveSlots(){
  msg('保存中…');
  fetch('/api/slots',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({slots:collectSlots()})}).then(function(r){return r.json();}).then(function(j){
    if(j.ok){msg('已保存并应用。'+j.note||'');}else{msg('失败：'+j.error);}
    loadState();
  }).catch(function(e){msg('失败：'+e);});
}
function applyConfig(){
  msg('应用配置…');
  fetch('/api/apply',{method:'POST'}).then(function(r){return r.json();}).then(function(j){
    msg(j.ok?('已应用。'+j.note||''):('失败：'+j.error)); loadState();
  }).catch(function(e){msg('失败：'+e);});
}
function startRouter(){msg('启动 Router…');
  fetch('/api/router/start',{method:'POST'}).then(function(r){return r.json();}).then(function(j){
    msg(j.ok?'Router 已启动。':('失败：'+j.error)); loadState();
  }).catch(function(e){msg('失败：'+e);});}
function stopRouter(){msg('停止 Router…');
  fetch('/api/router/stop',{method:'POST'}).then(function(r){return r.json();}).then(function(j){
    msg(j.ok?'Router 已停止。':('失败：'+j.error)); loadState();
  }).catch(function(e){msg('失败：'+e);});}
function revert(){msg('还原中…');
  fetch('/api/revert',{method:'POST'}).then(function(r){return r.json();}).then(function(j){
    msg(j.ok?('已还原：'+j.restored):('失败：'+j.error)); loadState();
  }).catch(function(e){msg('失败：'+e);});}
function addProvider(){
  var body={
    id:document.getElementById('f_id').value.trim(),
    name:document.getElementById('f_name').value.trim()||null,
    wire_api:document.getElementById('f_wire').value,
    base_url:document.getElementById('f_base').value.trim(),
    env_key:document.getElementById('f_env').value.trim()||null,
    models:document.getElementById('f_models').value.split(',').map(function(s){return s.trim();}).filter(Boolean)};
  if(!body.id||!body.base_url){msg('请至少填写 id 和 base_url。');return;}
  api('provider/save',body);
}
function saveProvider(id){
  api('provider/save',{id:id,models:document.getElementById('pm-'+id).value.split(',').map(function(s){return s.trim();}).filter(Boolean)});
}
function removeProvider(id){ if(!confirm('删除 provider '+id+' 及其绑定的槽位？'))return; api('provider/remove',{id:id}); }
function probe(id){msg('探测 '+id+' …');
  fetch('/api/probe',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({provider:id})})
  .then(function(r){return r.json();}).then(function(j){
    msg(j.ok?('探测成功（'+j.url+'）：'+j.models.join(', ')):('探测失败：'+j.error)); loadState();
  }).catch(function(e){msg('失败：'+e);});}
function api(ep,body){
  msg('处理中…');
  fetch('/api/'+ep,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
  .then(function(r){return r.json();}).then(function(j){
    if(j.ok){msg(j.note||'完成。'); loadState();}else{msg('失败：'+j.error);}
  }).catch(function(e){msg('失败：'+e);});}
function loadState(){
  fetch('/api/state').then(function(r){return r.json();}).then(function(j){
    state=j; renderStatus(); renderSlots(); renderProviders();
  }).catch(function(e){msg('加载状态失败：'+e);});
}
loadState();
</script>
</body>
</html>
"""


def get_ui_state(cfg_path: Path, catalog_path: Path, catalog: dict, port: int) -> dict:
    bridge_applied = False
    model = ""
    provider = ""
    if cfg_path.exists():
        try:
            _, data = current_state(cfg_path)
            bridge_applied = bool(data.get("openai_base_url"))
            model = str(data.get("model") or "")
            provider = str(data.get("model_provider") or "")
        except Exception:
            pass
    slots = []
    for s in catalog.get("slots", []):
        route = resolve_route(catalog, s)
        slots.append({
            "id": s.get("id"),
            "provider": s.get("provider"),
            "model": s.get("model"),
            "display_name": (route or {}).get("display_name") or s.get("display_name") or s.get("model"),
        })
    providers = [{"id": p.get("id"), "name": p.get("name", ""), "wire_api": p.get("wire_api", "?"),
                  "base_url": p.get("base_url", ""), "env_key": p.get("env_key"),
                  "auth_label": auth_label(p),
                  "models": p.get("models") or []} for p in catalog.get("providers", [])]
    routes = slot_routes(catalog)
    return {
        "bridge": {"applied": bridge_applied, "model": model, "provider": provider},
        "router": {"running": router_health(port), "port": port},
        "slots": slots, "providers": providers,
        "models": [r["id"] for r in routes],
        "cfg_path": str(cfg_path), "catalog_path": str(catalog_path),
    }

def run_web_gui(cfg_path: Path, catalog_path: Path, host: str = "127.0.0.1", port: int = 0,
               router_port: int = DEFAULT_ROUTER_PORT, open_browser: bool = True) -> None:
    import http.server
    import socketserver
    import webbrowser

    _router_runtime = {"rt": None}

    def _router_stop_safe():
        rt = _router_runtime.get("rt")
        if rt:
            try:
                rt.stop()
            except Exception:
                pass
            _router_runtime["rt"] = None
        # 若端口仍被占用（Router 由外部独立进程启动，如 router-silent.vbs / 快捷方式），强制停止
        if router_health(DEFAULT_ROUTER_PORT):
            try:
                router_stop(DEFAULT_ROUTER_PORT)
            except Exception:
                pass

    def _router_start_safe(port):
        if router_health(port):
            return "Router 已在运行。"
        rt = RouterRuntime(catalog_path, port=port)
        rt.start_in_thread()
        _router_runtime["rt"] = rt
        time.sleep(0.6)
        if router_health(port):
            return "Router 已在 GUI 进程内启动。"
        return "Router 启动失败（端口可能被占用）。"

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _send(self, obj, code=200):
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _page(self):
            body = UI_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urllib.parse.urlparse(self.path).path
            if path in ("/", "/index.html"):
                self._page()
            elif path == "/api/state":
                catalog = load_catalog(catalog_path, cfg_path)
                self._send(get_ui_state(cfg_path, catalog_path, catalog, router_port))
            else:
                self._send({"error": "not found"}, 404)

        def do_POST(self):
            path = urllib.parse.urlparse(self.path).path
            body = {}
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            except Exception:
                body = {}
            try:
                if path == "/api/slots":
                    catalog = load_catalog(catalog_path, cfg_path)
                    new_slots = body.get("slots") or []
                    if len(new_slots) > SLOT_COUNT:
                        raise ValueError("槽位最多 {0} 个".format(SLOT_COUNT))
                    kept = []
                    for i, s in enumerate(new_slots):
                        model = str(s.get("model") or "").strip()
                        provider = str(s.get("provider") or "").strip()
                        if not model or not provider:
                            continue
                        kept.append({"id": s.get("id") or "slot-{0}".format(i + 1),
                                     "provider": provider, "model": model,
                                     "display_name": s.get("display_name") or model})
                    catalog["slots"] = kept
                    save_catalog(catalog_path, catalog)
                    result = sync_all(catalog_path, cfg_path, router_port)
                    self._send({"ok": True, "note": _sync_note(result)})
                elif path == "/api/apply":
                    result = sync_all(catalog_path, cfg_path, router_port)
                    self._send({"ok": True, "note": _sync_note(result)})
                elif path == "/api/router/start":
                    self._send({"ok": True, "note": _router_start_safe(router_port)})
                elif path == "/api/router/stop":
                    _router_stop_safe()
                    self._send({"ok": True, "note": "Router 已停止（GUI 内进程）。"})
                elif path == "/api/revert":
                    res = revert_bridge(cfg_path)
                    self._send({"ok": True, "restored": res["restored"]})
                elif path == "/api/provider/save":
                    catalog = load_catalog(catalog_path, cfg_path)
                    pid = str(body.get("id") or "").strip()
                    if not pid:
                        raise ValueError("缺少 provider id")
                    wire = str(body.get("wire_api") or "chat").strip()
                    if wire not in WIRE_API_CHOICES:
                        raise ValueError("wire_api 只能是 {0} 之一".format("/".join(WIRE_API_CHOICES)))
                    models = [str(x).strip() for x in (body.get("models") or []) if str(x).strip()]
                    env_val = str(body.get("env_key") or "").strip() or None
                    bearer_val = str(body.get("bearer") or "").strip() or None
                    if env_val and looks_like_api_key(env_val):
                        bearer_val = env_val
                        env_val = None
                    existing = find_provider(catalog, pid)
                    if existing:
                        for key in ("name", "wire_api", "base_url", "models", "note"):
                            val = body.get(key)
                            if val not in (None, ""):
                                existing[key] = val
                        if env_val is not None:
                            existing["env_key"] = env_val
                        if bearer_val is not None:
                            existing["bearer"] = bearer_val
                        catalog["providers"][catalog["providers"].index(existing)] = existing
                        note = "已更新 provider：{0}".format(pid)
                    else:
                        catalog["providers"].append({
                            "id": pid,
                            "name": str(body.get("name") or "").strip() or pid,
                            "wire_api": wire,
                            "base_url": str(body.get("base_url") or "").strip(),
                            "env_key": env_val,
                            "bearer": bearer_val,
                            "models": models,
                            "note": str(body.get("note") or "").strip() or "",
                        })
                        note = "已添加 provider：{0}".format(pid)
                    save_catalog(catalog_path, catalog)
                    self._send({"ok": True, "note": note})
                elif path == "/api/provider/remove":
                    catalog = load_catalog(catalog_path, cfg_path)
                    pid = str(body.get("id") or "")
                    before = len(catalog.get("providers", []))
                    catalog["providers"] = [p for p in catalog.get("providers", []) if p.get("id") != pid]
                    catalog["slots"] = [s for s in catalog.get("slots", []) if s.get("provider") != pid]
                    if len(catalog["providers"]) == before:
                        raise ValueError("模型库中没有 provider：{0}".format(pid))
                    save_catalog(catalog_path, catalog)
                    self._send({"ok": True, "note": "已删除 provider：{0}".format(pid)})
                elif path == "/api/probe":
                    catalog = load_catalog(catalog_path, cfg_path)
                    entry = find_provider(catalog, body.get("provider", ""))
                    if entry is None or not entry.get("base_url"):
                        self._send({"ok": False, "error": "该 provider 没有 base_url"})
                    else:
                        token = entry.get("bearer")
                        if not token and entry.get("env_key"):
                            token = os.environ.get(entry.get("env_key") or "")
                        ids, info = probe_models(str(entry["base_url"]), token=token)
                        if ids is None:
                            self._send({"ok": False, "error": info})
                        else:
                            self._send({"ok": True, "models": ids, "url": info})
                else:
                    self._send({"error": "not found"}, 404)
            except Exception as e:
                self._send({"ok": False, "error": str(e)})

    class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True
        allow_reuse_address = True

    srv = Server((host, port), Handler)
    actual_port = srv.server_address[1]
    url = "http://{0}:{1}/".format(host, actual_port)
    print("Codex 模型热切换器 v2 界面已启动：{0}".format(url))
    print("配置文件：{0}".format(cfg_path))
    print("模型库：{0}".format(catalog_path))
    print("按 Ctrl+C 关闭。")
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    if os.environ.get("CODEX_SWITCHER_SMOKE_TEST") == "1":
        threading.Timer(4.0, srv.shutdown).start()
        print("[smoke] server will auto-shutdown in 4s")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已关闭。")
    finally:
        _router_stop_safe()


def _sync_note(result: dict) -> str:
    parts = []
    if result["bridge"]["changed"]:
        parts.append("config.toml 已更新（备份 {0}）".format(result["bridge"]["backup"]))
    parts.append("model-catalog.json 已生成（{0} 个槽位）".format(len(result["slots"])))
    parts.append("models_cache 已失效" if result["cache_invalidated"] else "models_cache 失效失败")
    return "；".join(parts)


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default=argparse.SUPPRESS, help="config.toml 路径（默认 ~/.codex/config.toml）")
    common.add_argument("--catalog", default=argparse.SUPPRESS, help="模型库文件路径（默认本目录 catalog.json）")
    common.add_argument("--port", type=int, default=DEFAULT_ROUTER_PORT, help="Router 端口（默认 15722）")
    p = argparse.ArgumentParser(prog="codex_switcher",
                                description="Codex 模型热切换工具 v2（聚合代理版，官方桌面端）",
                                parents=[common])
    sub = p.add_subparsers(dest="command")

    sub.add_parser("status", parents=[common], help="查看当前配置与 Router 状态")
    sub.add_parser("list", parents=[common], help="列出模型库与槽位")
    sub.add_parser("providers", parents=[common], help="列出模型库中的 provider")
    sub.add_parser("slots", parents=[common], help="查看槽位绑定")

    sw = sub.add_parser("switch", parents=[common], help="切换/绑定模型到槽位并应用")
    sw.add_argument("model", help="模型名，或 provider/模型")
    sw.add_argument("--slot", type=int, default=None, help="指定槽位号 1..12")
    sw.add_argument("--slot-id", default=None, help="自定义槽位 id")
    sw.add_argument("--name", default=None, help="模型选择器里显示的名字")
    sw.add_argument("--dry-run", action="store_true", help="只预览不写入")

    st = sub.add_parser("slot", parents=[common], help="指定槽位绑定模型")
    st.add_argument("index", type=int, help="槽位号 1..12")
    st.add_argument("value", help="provider/模型")
    st.add_argument("--name", default=None, help="显示名")

    sub.add_parser("apply", parents=[common], help="写 config.toml + 目录 + 失效缓存")
    sub.add_parser("revert", parents=[common], help="还原 config.toml（接入前备份）")

    rt = sub.add_parser("router", parents=[common], help="聚合 Router 管理")
    rt.add_argument("--start", action="store_true", help="后台启动 Router")
    rt.add_argument("--stop", action="store_true", help="停止 Router")
    rt.add_argument("--status", action="store_true", help="查看 Router 状态")
    rt.add_argument("--serve", action="store_true", help="（内部）前台运行 Router")

    ad = sub.add_parser("add", parents=[common], help="向模型库添加 provider")
    ad.add_argument("id", help="provider id（字母数字下划线连字符）")
    ad.add_argument("--name", default=None, help="显示名称")
    ad.add_argument("--base-url", required=True, help="OpenAI 兼容 base_url，如 https://api.xxx.com/v1")
    ad.add_argument("--wire-api", default="responses", choices=WIRE_API_CHOICES,
                    help="responses=Responses API 透传，chat=Chat Completions 转换")
    ad.add_argument("--models", default=None, help="逗号分隔的模型列表")
    ad.add_argument("--env-key", default=None, help="API Key 环境变量名，如 AGNES_API_KEY")
    ad.add_argument("--bearer", default=None, help="固定 Bearer Token（明文存在 catalog.json）")
    ad.add_argument("--openai-auth", action="store_true", help="透传 Codex/OpenAI 登录态（requires_openai_auth）")
    ad.add_argument("--default-model", default=None, help="默认模型")
    ad.add_argument("--drop-params", default=None, help="逗号分隔的丢弃参数，如 response_format,parallel_tool_calls")
    ad.add_argument("--note", default=None, help="备注")

    rm = sub.add_parser("remove", parents=[common], help="从模型库移除 provider")
    rm.add_argument("id")

    pr = sub.add_parser("probe", parents=[common], help="探测 provider 的 /models")
    pr.add_argument("id")
    pr.add_argument("--timeout", type=int, default=6)

    sub.add_parser("backup", parents=[common], help="备份 config.toml")
    rs = sub.add_parser("restore", parents=[common], help="恢复 config.toml")
    rs.add_argument("file", help="备份文件路径")

    gui = sub.add_parser("gui", parents=[common], help="启动本地 Web 界面")
    gui.add_argument("--gui-port", type=int, default=0, help="GUI 端口（默认自动选空闲端口）")
    gui.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    if not getattr(args, "command", None):
        args.command = "gui"
    if not getattr(args, "config", None):
        args.config = str(DEFAULT_CONFIG)
    if not getattr(args, "catalog", None):
        args.catalog = str(DEFAULT_CATALOG)
    handlers = {
        "status": cmd_status,
        "list": cmd_list,
        "providers": cmd_providers,
        "slots": cmd_slots,
        "switch": cmd_switch,
        "slot": cmd_slot,
        "apply": cmd_apply,
        "revert": cmd_revert,
        "add": cmd_add,
        "remove": cmd_remove,
        "probe": cmd_probe,
        "backup": cmd_backup,
        "restore": cmd_restore,
        "gui": cmd_gui,
    }
    if args.command == "router":
        if args.serve:
            RouterRuntime(Path(args.catalog), port=args.port).serve_forever()
            return
        if args.start:
            router_start(args.port, args.catalog)
            return
        if args.stop:
            router_stop(args.port)
            return
        sys.exit(router_status(args.port))
    try:
        handlers[args.command](args)
    except KeyboardInterrupt:
        print("\n已取消。")
        sys.exit(130)
    except (ValueError, FileNotFoundError, RouterError) as e:
        print("错误：{0}".format(e))
        sys.exit(1)


def cmd_gui(args):
    run_web_gui(Path(args.config), Path(args.catalog), port=args.gui_port,
                router_port=args.port, open_browser=not args.no_browser)


if __name__ == "__main__":
    main()
