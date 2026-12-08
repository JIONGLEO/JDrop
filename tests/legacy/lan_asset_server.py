# -*- coding: utf-8 -*-
"""临时局域网文件服务：供 MacBook 拉取 JDrop mac 安装包（用完即停）。"""
import http.server, os

os.chdir(r"E:\JDrop\V4.8.4\dist")


class H(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


http.server.ThreadingHTTPServer(("0.0.0.0", 8899), H).serve_forever()
