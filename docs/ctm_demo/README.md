# Matoge CTM 演示包 · oak_planks

用 `Matoge_Hibiki 1024x` 的 `oak_planks.png` 做的一套最小可用 CTM，验证
`method=ctm_compact`（5 图）的连接效果。所有图都是脚本从母包贴图现算的，可复现。

## 包里有什么

```
Matoge_CTM_Demo/
├─ pack.mcmeta                                   pack_format 15（1.20.1）
└─ assets/minecraft/
   ├─ textures/block/oak_planks.png              基色（从 1024x 母包拷贝，自包含）
   └─ optifine/ctm/planks/
      ├─ oak_planks.properties                   method=ctm_compact / tiles=0-4
      ├─ 0.png  孤立：四边全包
      ├─ 1.png  横向中段：包上下
      ├─ 2.png  纵向中段：包左右
      ├─ 3.png  内角：四个角各一小块收口
      └─ 4.png  满连：不画边
```

`oak_planks.properties`：

```properties
method=ctm_compact
tiles=0-4
matchBlocks=minecraft:oak_planks
innerSeams=false
```

## 怎么测

1. 把 `Matoge_CTM_Demo` 整个文件夹（或同名 zip）丢进 `.minecraft/resourcepacks/`。
2. 客户端需要 **OptiFine** 或 **Continuity**（纯原版 / 只有 Sodium 不带渲染 API 时不会生效）。
3. Options → Video Settings → Quality → **Connected Textures: Fancy**（OptiFine）或
   Continuity 的对应开关。
4. 加载这个包，摆一段橡木板：4×4 实心块、十字形、两格一条、单独一格。
   - 实心块内部应当**看不到任何格子线**，只有最外圈有一道倒角边框；
   - 十字形的四个凹角应当收得干净，没有断头线；
   - 单独一格 / 两格一条的端头应当是完整边框。

## 注意事项

- 这套边框是按"开口边"画的：连通处无缝、断开处有边。所以它替换的是方块外观，
  **不会**解决 1×1 贴图在大面积上重复的问题——要压重复感得配 `method=random`
  或 `repeat`（另写 properties，别和这条混在一个文件里）。
- 演示包自带 `oak_planks.png` 基色。若和 Matoge_Hibiki 主包同时加载，把本包排在
  主包**上面**，否则会被主包的基色盖掉。
- 只有基色，没有 `_n` / `_s`：CTM 散图能不能吃到同目录法线/高光还没实机验证
  （见 `docs/CTM-资料汇编.md` 第 11 节第 9 条）。

## 复现

```powershell
python docs\ctm_demo\_build_plank_ctm_demo.py
```

脚本里可调：`BAND`（缝宽，默认 1024/36）、`DARK_STR` / `LIGHT_STR`（缝/棱强度）、
预览图分辨率 `BS`、以及演示用的 `grid` 摆放。
