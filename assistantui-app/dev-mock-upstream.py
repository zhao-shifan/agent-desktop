# -*- coding: utf-8 -*-
"""本地测试用假上游：127.0.0.1:8803/v1/chat/completions，OpenAI SSE 格式。
仅用于联调自测，模拟 LangGraph 链路的流式输出。"""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        question = ""
        for m in body.get("messages", []):
            if m.get("role") == "user":
                question = str(m.get("content", ""))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Connection", "close")
        self.end_headers()

        def evt(delta):
            self.wfile.write(
                ("data: " + json.dumps({"choices": [{"delta": delta}]}, ensure_ascii=False) + "\n\n").encode()
            )

        reply = (
            f"你好呀主人～我是小凡（测试上游）。你刚才说：「{question}」。\n\n"
            "## 导出功能自测\n\n"
            "下面是一段 **加粗**、*斜体*、`行内代码` 与 [链接](https://example.com)。\n\n"
            "| 项目 | 数值 | 说明 |\n|---|---|---|\n| 流式 | 正常 | token 级输出 |\n| 导出 | 四种 | docx/xlsx/pdf/txt |\n\n"
            "```python\n"
            "def hello():\n    print('小凡导出测试')\n"
            "```\n\n"
            "- 列表项一\n- 列表项二\n\n"
            "> 这是一段引用块。\n\n"
            "1. 有序一\n2. 有序二\n\n以上内容用于验证 docx / pdf / xlsx / txt 导出。"
        )
        for ch in reply:
            evt({"content": ch})
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")


ThreadingHTTPServer(("127.0.0.1", 8803), H).serve_forever()
