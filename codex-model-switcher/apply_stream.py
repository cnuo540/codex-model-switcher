from pathlib import Path

HERE = Path(__file__).resolve().parent
TARGET = HERE / "codex_switcher.py"

lines = TARGET.read_text(encoding="utf-8").splitlines()

# Edit 1: stream parameter
for i, line in enumerate(lines):
    if r'"stream": False' in line:
        lines[i] = line.replace(r'"stream": False', r'"stream": bool(body.get("stream"))')
        print(f"Edit1: line {i+1} stream=False -> stream=bool(body...)")
        break
else:
    raise SystemExit("FAIL: stream=False not found")

# Edit 2: insert after "return payload, messages, custom_names"
insert_at = None
for i, line in enumerate(lines):
    if line.strip() == "return payload, messages, custom_names":
        insert_at = i + 1
        break
assert insert_at is not None, "FAIL: return payload not found"

stream_code = r'''
class _ChatStreamConverter:
    """把 chat /chat/completions 的 SSE 增量实时转成 Responses SSE。

    文本增量用 output_text.delta 逐段转发；工具调用在收尾阶段按
    response_to_sse 的完整事件序列补发。
    """

    def __init__(self, requested_model: str, sink):
        self.requested_model = requested_model
        self.sink = sink
        self.rid = "resp_" + uuid_hex()
        self.item_id = "msg_" + uuid_hex()
        self.text_parts: list[str] = []
        self.tool_calls: list[dict] = []
        self.usage: dict | None = None
        self.started = False
        self.finished = False
        self._in_progress_base = {
            "id": self.rid, "object": "response", "created_at": int(time.time()),
            "status": "in_progress", "model": requested_model, "output": [],
            "output_text": "", "parallel_tool_calls": True, "error": None,
            "incomplete_details": None, "usage": None,
        }

    def _start_if_needed(self) -> None:
        if self.started:
            return
        self.started = True
        base = dict(self._in_progress_base)
        self.sink(_sse_event("response.created", {"type": "response.created", "response": base}))
        self.sink(_sse_event("response.in_progress", {"type": "response.in_progress", "response": base}))

    def _send_text_delta(self, delta: str) -> None:
        self._start_if_needed()
        self.text_parts.append(delta)
        item = {"id": self.item_id, "type": "message", "role": "assistant",
                "status": "in_progress",
                "content": [{"type": "output_text", "text": "".join(self.text_parts), "annotations": []}]}
        self.sink(_sse_event("response.output_item.added",
                             {"type": "response.output_item.added", "output_index": 0, "item": item}))
        self.sink(_sse_event("response.content_part.added",
                             {"type": "response.content_part.added", "item_id": self.item_id,
                              "output_index": 0, "content_index": 0,
                              "part": {"type": "output_text", "text": "", "annotations": []}}))
        self.sink(_sse_event("response.output_text.delta",
                             {"type": "response.output_text.delta", "item_id": self.item_id,
                              "output_index": 0, "content_index": 0, "delta": delta}))

    def handle_delta(self, delta: dict) -> None:
        if self.finished or not isinstance(delta, dict):
            return
        if delta.get("type") == "message.delta":
            text = delta.get("delta") or ""
            if isinstance(text, list):
                text = "".join(str(p.get("text") or "") for p in text if isinstance(p, dict))
            if text:
                self._send_text_delta(text)
            return
        if delta.get("type") == "message.done":
            msg = delta.get("message") or {}
            content = msg.get("content")
            if isinstance(content, str) and content:
                self._send_text_delta(content)
            elif isinstance(content, list):
                for part in content:
                    if not isinstance(part, dict):
                        continue
                    if part.get("type") in ("text", "output_text") and part.get("text"):
                        self._send_text_delta(part.get("text") or "")
            self._emit_message_done()
            return
        if delta.get("type") == "message_stop":
            self._emit_message_done()
            return

    def _emit_message_done(self) -> None:
        if self.finished:
            return
        self._start_if_needed()
        text = "".join(self.text_parts)
        item = {"id": self.item_id, "type": "message", "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": text, "annotations": []}]}
        self.sink(_sse_event("response.output_text.done",
                             {"type": "response.output_text.done", "item_id": self.item_id,
                              "output_index": 0, "content_index": 0, "text": text}))
        self.sink(_sse_event("response.content_part.done",
                             {"type": "response.content_part.done", "item_id": self.item_id,
                              "output_index": 0, "content_index": 0,
                              "part": {"type": "output_text", "text": text, "annotations": []}}))
        self.sink(_sse_event("response.output_item.done",
                             {"type": "response.output_item.done", "output_index": 0, "item": item}))

    def handle_chat_chunk(self, obj: dict) -> None:
        if self.finished or not isinstance(obj, dict):
            return
        choice = (obj.get("choices") or [{}])[0]
        d = choice.get("delta") or {}
        if d.get("content"):
            self.handle_delta({"type": "message.delta", "delta": d["content"]})
        if d.get("tool_calls"):
            for tc in d["tool_calls"]:
                if not isinstance(tc, dict):
                    continue
                idx = tc.get("index", 0)
                while len(self.tool_calls) <= idx:
                    self.tool_calls.append({})
                fn = tc.get("function") or {}
                if fn.get("id"):
                    self.tool_calls[idx]["id"] = fn["id"]
                if fn.get("name"):
                    self.tool_calls[idx]["name"] = fn["name"]
                if fn.get("arguments"):
                    self.tool_calls[idx]["arguments"] = self.tool_calls[idx].get("arguments", "") + fn["arguments"]
        if choice.get("finish_reason"):
            self.handle_delta({"type": "message_stop"})
        if obj.get("usage"):
            self.usage = obj["usage"]

    def finish(self) -> dict:
        if self.finished:
            return self._final
        self.finished = True
        self._start_if_needed()
        if not self.text_parts:
            self._emit_message_done()
        for i, tc in enumerate(self.tool_calls):
            tc.setdefault("id", "call_" + uuid_hex())
            tc.setdefault("type", "function")
            tc.setdefault("name", "")
            tc.setdefault("arguments", "")
        text = "".join(self.text_parts)
        output = []
        if text:
            output.append({"id": self.item_id, "type": "message", "role": "assistant",
                           "status": "completed",
                           "content": [{"type": "output_text", "text": text, "annotations": []}]})
        for tc in self.tool_calls:
            name = tc.get("name") or ""
            args = tc.get("arguments") or ""
            call_id = tc.get("id") or "call_" + uuid_hex()
            output.append({"id": "fc_" + uuid_hex(), "type": "function_call",
                           "call_id": call_id, "name": name, "arguments": args, "status": "completed"})
        usage = self.usage or {}
        self._final = {
            "id": self.rid, "object": "response", "created_at": int(time.time()),
            "status": "completed", "model": self.requested_model, "output": output,
            "output_text": text, "parallel_tool_calls": True, "error": None,
            "incomplete_details": None,
            "usage": {
                "input_tokens": usage.get("prompt_tokens") or usage.get("input_tokens") or 0,
                "output_tokens": usage.get("completion_tokens") or usage.get("output_tokens") or 0,
                "total_tokens": usage.get("total_tokens") or 0,
            },
        }
        for idx, fc in enumerate(output[1:], 1):
            self.sink(_sse_event("response.output_item.added",
                                 {"type": "response.output_item.added", "output_index": idx, "item": fc}))
            self.sink(_sse_event("response.function_call_arguments.delta",
                                 {"type": "response.function_call_arguments.delta", "item_id": fc["id"],
                                  "output_index": idx, "delta": fc.get("arguments") or ""}))
            self.sink(_sse_event("response.function_call_arguments.done",
                                 {"type": "response.function_call_arguments.done", "item_id": fc["id"],
                                  "output_index": idx, "arguments": fc.get("arguments") or ""}))
            self.sink(_sse_event("response.output_item.done",
                                 {"type": "response.output_item.done", "output_index": idx, "item": fc}))
        self.sink(_sse_event("response.completed", {"type": "response.completed", "response": self._final}))
        self.sink("data: [DONE]\n\n")
        return self._final


def _sse_line_blocks(data: bytes) -> list[str]:
    """按 SSE 块拆分，保留 JSON data。"""
    blocks = []
    try:
        text = data.decode("utf-8", "replace")
    except Exception:
        return blocks
    current = []
    for line in text.splitlines():
        if line == "":
            if current:
                blocks.append("\n".join(current))
                current = []
        elif line.startswith("data:"):
            current.append(line[5:].strip() if line[5:6] == " " else line[5:].strip())
        elif line.startswith("data: "):
            current.append(line[6:].strip())
    if current:
        blocks.append("\n".join(current))
    return blocks


def _stream_chat_chunks(conn, resp, sink, requested_model: str) -> dict:
    """读取上游 chat SSE，实时转发并返回最终 Responses 对象。"""
    converter = _ChatStreamConverter(requested_model, sink)
    pending = b""
    while True:
        chunk = resp.read1(65536)
        if not chunk:
            break
        pending += chunk
        while True:
            idx = pending.find(b"\n\n")
            if idx < 0:
                break
            block = pending[:idx]
            pending = pending[idx + 2:]
            for data in _sse_line_blocks(block):
                try:
                    obj = json.loads(data)
                except Exception:
                    continue
                if not isinstance(obj, dict):
                    continue
                if obj.get("type") == "chat.completion.chunk":
                    converter.handle_chat_chunk(obj)
                elif obj.get("type") in ("message.delta", "message.done", "message_stop"):
                    converter.handle_delta(obj)
                elif obj.get("type") == "error":
                    raise RouterError(502, str(obj.get("error") or obj)[:800], "upstream_error")
    converter.handle_delta({"type": "message_stop"})
    return converter.finish()
'''
stream_lines = stream_code.splitlines()
for sl in reversed(stream_lines):
    lines.insert(insert_at, sl)
print(f"Edit2: inserted {len(stream_lines)} lines after line {insert_at}")

# Re-read
full_text = "\n".join(lines)
lines = full_text.splitlines()

# Edit 3: replace _proxy_chat
proxy_start = None
router_start = None
for i, line in enumerate(lines):
    if "    def _proxy_chat(self, body: dict, route: dict):" in line:
        proxy_start = i
    if proxy_start is not None and i > proxy_start and line.strip() == "class RouterRuntime:":
        router_start = i
        break
assert proxy_start is not None and router_start is not None, "FAIL: proxy_chat anchors"
print(f"Edit3: replacing lines {proxy_start + 1}..{router_start}")

new_proxy = """    def _proxy_chat(self, body: dict, route: dict):
        \"""chat 上游：Responses <-> Chat Completions 双向转换。\"""
        normalize_tool_schemas(body)
        payload, source_messages, custom_names = responses_to_chat_request(body, route, self.server.history)
        stream_to_client = bool(body.get("stream"))
        try:
            if stream_to_client:
                url = route["base_url"] + "/chat/completions"
                headers = {"Content-Type": "application/json", "Accept": "text/event-stream",
                           "Accept-Encoding": "identity"}
                headers.update(upstream_auth_header(route, self._incoming_bearer()))
                conn, resp = http_call("POST", url, json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers)
                if resp.status >= 400:
                    data = resp.read(MAX_BODY).decode("utf-8", "replace")
                    conn.close()
                    raise RouterError(resp.status, data[:800], "upstream_error")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()

                def sink(data: str) -> None:
                    self.wfile.write(data.encode("utf-8"))
                    self.wfile.flush()

                try:
                    response = _stream_chat_chunks(conn, resp, sink, body.get("model") or route["id"])
                finally:
                    conn.close()
            else:
                chat = call_json_upstream(route, payload, self._incoming_bearer())
                response = chat_to_responses(chat, body.get("model") or route["id"], custom_names)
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
                with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                       "debug-request.json"), "w", encoding="utf-8") as f:
                    json.dump(payload, f, ensure_ascii=False)
            except Exception:
                pass
            raise
        if _is_compaction_request(body):
            text = response.get("output_text") or ""
            response["output"] = [{"type": "compaction",
                                   "id": "cmp_" + uuid_hex(),
                                   "encrypted_content": text or ""}]
            response["output_text"] = ""
        rid = response["id"]
        if stream_to_client:
            chat = {"choices": [{"message": {"content": response.get("output_text") or ""}}]}
        self.server.history.record(rid, source_messages + [assistant_history_message_from_chat(chat)])
        self.server.history.record_response(rid, response)
        self.server.log_line("<- route={0} resp={1} output_items={2}".format(
            route["id"], rid, len(response.get("output") or [])))
        if stream_to_client:
            return
        if body.get("stream"):
            sse = response_to_sse(response).encode("utf-8")
            self._send_bytes(200, sse, {"Content-Type": "text/event-stream; charset=utf-8",
                                        "Cache-Control": "no-cache", "Connection": "close"})
        else:
            self._send_json(response)"""

lines[proxy_start:router_start] = new_proxy.splitlines()

TARGET.write_text("\n".join(lines) + "\n", encoding="utf-8")
print("Written successfully")

import py_compile
try:
    py_compile.compile(str(TARGET), doraise=True)
    print("SYNTAX OK")
except py_compile.PyCompileError as e:
    print(f"SYNTAX ERROR: {e}")