import re, sys
sys.path.insert(0, r"E:\JDrop_V4.7.2\src")
import ui_icons
ks = set(ui_icons.all_keys())
used = set()
for f in ("lan_drop.py", "ui_components.py"):
    t = open(r"E:\JDrop_V4.7.2\src\\" + f, encoding="utf-8").read()
    used |= set(re.findall(r'ui_icons\.photo\(\s*[^,]+,\s*"([a-z_]+)"', t))
    used |= set(re.findall(r'_icon_button\(\s*[^,]+,\s*"([a-z_]+)"', t))
    used |= set(re.findall(r'"icon":\s*"([a-z_]+)"', t))
    used |= set(re.findall(r'_nav_icon\([^)]*"([a-z_]+)"', t))
    used |= set(re.findall(r'\{"message": "([a-z]+)", "transfer": "([a-z]+)", "settings": "([a-z]+)"\}', t) and
               [x for tup in re.findall(r'\{"message": "([a-z]+)", "transfer": "([a-z]+)", "settings": "([a-z]+)"\}', t) for x in tup])
print("used:", sorted(used))
print("missing:", sorted(used - ks))
