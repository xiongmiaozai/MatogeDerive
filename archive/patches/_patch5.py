import io
p = "derive_app.py"
s = io.open(p, encoding="utf-8").read()

# 1) 新增同步方法（放在 remove_keep_rule 前）
anchor = "    def remove_keep_rule(self) -> None:"
helper = '''    def _sync_keep_empty(self) -> None:
        """规则列表为空时显示说明页，避免左栏杵一个空白框。"""
        stack = getattr(self, "keep_stack", None)
        if stack is not None:
            stack.setCurrentIndex(0 if self.list_keep.count() else 1)

'''
assert anchor in s
s = s.replace(anchor, helper + anchor, 1)

# 2) 三处调用点
s = s.replace("""        self.list_keep.takeItem(row)
        self._save_keep_rules()""",
              """        self.list_keep.takeItem(row)
        self._sync_keep_empty()
        self._save_keep_rules()""")
s = s.replace("""        self.list_keep.clear()
        self._save_keep_rules()""",
              """        self.list_keep.clear()
        self._sync_keep_empty()
        self._save_keep_rules()""")
s = s.replace("""        for rule in project.get("keep_rules") or []:
            self._append_keep_rule(str(rule), save=False)""",
              """        for rule in project.get("keep_rules") or []:
            self._append_keep_rule(str(rule), save=False)
        self._sync_keep_empty()""")
io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("ok", s.count("_sync_keep_empty"))
