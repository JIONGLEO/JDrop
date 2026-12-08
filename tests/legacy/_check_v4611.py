# -*- coding: utf-8 -*-
import ast, pathlib
s = pathlib.Path(r"E:\JDrop_V4.7.2\src\lan_drop.py").read_text(encoding="utf-8")
ast.parse(s)
print("ast OK")
for k in ['X-File-Kind', 'task["kind"]', '"kind": kind', 'open_conversation_external',
          '_start_ipc_server', '_can_push_update', 'conv=conversation', '_parse_launch_conv']:
    print(k, s.count(k))