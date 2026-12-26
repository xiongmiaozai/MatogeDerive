import io
p = "derive_app.py"
s = io.open(p, encoding="utf-8").read()
pairs = [
    ('self.lbl_checked.setStyleSheet("color:#0a7a45;")', 'self.lbl_checked.setObjectName("okLabel")'),
    ('        hint.setStyleSheet("color:#888;")', '        hint.setObjectName("mutedLabel")'),
    ('self.lbl_hint.setStyleSheet("color:#888;")', 'self.lbl_hint.setObjectName("mutedLabel")'),
    ('self.lbl_preview_path.setStyleSheet("color:#666;")', 'self.lbl_preview_path.setObjectName("mutedLabel")'),
    ('self.lbl_preview_note.setStyleSheet("color:#888;")', 'self.lbl_preview_note.setObjectName("mutedLabel")'),
    ('size_label.setStyleSheet("color:#666;")', 'size_label.setObjectName("imageCaption")'),
    ('image.setStyleSheet("border:1px solid #ddd; background:#fafafa;")', 'image.setObjectName("imageWell")'),
]
for a, b in pairs:
    print(s.count(a), a.strip()[:50])
    s = s.replace(a, b)
io.open(p, "w", encoding="utf-8", newline="\n").write(s)
