import io, re
p = "derive_app.py"
src = io.open(p, encoding="utf-8").read()
lines = src.split("\n")
# 1) 找 STYLE_SHEET = """ 到 DARK_STYLE_SHEET 块结束（下一行单独的 """）
start = next(i for i,l in enumerate(lines) if l.startswith('STYLE_SHEET = """'))
# 找到 DARK 块结尾
d = next(i for i,l in enumerate(lines) if l.startswith('DARK_STYLE_SHEET = """'))
end = d
while lines[end].strip() != '"""' or end == d:
    end += 1
# end 指到 DARK 块最后的 """
print("slice", start+1, end+1)
new_block = ['import theme as uitheme  # noqa: E402', '',
             '# 样式表由 theme.py 生成：深浅两套同一个模板，换色只换令牌',
             'STYLE_SHEET = uitheme.qss("light")',
             'DARK_STYLE_SHEET = uitheme.qss("dark")']
lines[start:end+1] = new_block
io.open(p, "w", encoding="utf-8", newline="\n").write("\n".join(lines))
print("done")
