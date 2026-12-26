import io
p = "theme.py"
s = io.open(p, encoding="utf-8").read()
s = s.replace('    "surface2": "#f8fafc",', '    "surface2": "#f8fafc",\n    "field": "#ffffff",')
s = s.replace('    "surface2": "#1f242b",', '    "surface2": "#1f242b",\n    "field": "#20262e",')
s = s.replace("""QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {
    background: $surface;""", """QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {
    background: $field;""")
io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print(io.open(p, encoding="utf-8").read().count("$field"))
