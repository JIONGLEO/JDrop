# -*- coding: utf-8 -*-
"""临时本地文件服务：供 GitHub Release 页面内 fetch 上传大资产（仅 127.0.0.1）。"""
import http.server, functools, os

os.chdir(r"E:\JDrop\V4.8.4\dist")


class H(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        super().end_headers()

    def log_message(self, *a):
        pass


http.server.ThreadingHTTPServer(("127.0.0.1", 8899), H).serve_forever()
