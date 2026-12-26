import json, ast, re, sys
sys.path.insert(0, r"D:\mc\光影开发\05_工具\多分辨率转化")
d = json.load(open("bedrock_data.json", encoding="utf-8"))
print("bedrock_data.json:")
for k, v in d.items():
    if isinstance(v, dict):
        print(f"  {k:<20} {len(v)} 条")
    elif isinstance(v, list):
        print(f"  {k:<20} {len(v)} 项  {v}")
    else:
        print(f"  {k:<20} {str(v)[:60]}")
# version_adapt 表规模
src = open("version_adapt.py", encoding="utf-8").read()
for name in ("EXPLICIT", "NEEDS_DECISION", "REGEX_RULES", "SPLIT_RULES", "MOON_ORDER"):
    m = re.search(rf"^{name}\s*=\s*([\{{\[])", src, re.M)
    if not m:
        continue
    i = m.start(1)
    depth = 0
    for j in range(i, len(src)):
        if src[j] in "{[": depth += 1
        elif src[j] in "}]":
            depth -= 1
            if depth == 0:
                seg = src[i:j+1]
                break
    try:
        obj = ast.literal_eval(seg)
        print(f"  version_adapt.{name:<14} {len(obj)} 条")
    except Exception as e:
        print(f"  version_adapt.{name}: 解析失败 {e}")
