# Minecraft CTM（Connected Textures）资料汇编

> 整理日期：2026-12-26　适用对象：Matoge_Hibiki 材质包 / MatogeDerive 派生工具
> 本文件只收录可外部查证的事实，出处逐条标注；标“待验证”的条目是文档之间互相矛盾或资料缺失的地方，不要当成结论。

---

## 0. 速览

- CTM = **OptiFine 资源包规范**（源自 MCPatcher），不是原版功能，也不是模组专有格式。
- 包内位置：`assets/minecraft/optifine/ctm/**/*.properties`；1.13 之前是 `assets/minecraft/mcpatcher/ctm/`。
- 一个 `.properties` = 一个方块/贴图的一次替换，声明 `method` + `tiles` + 匹配条件。
- 方法共 11 种基础 + 4 种 overlay 变体，图块数从 1 张到 47 张不等。
- 不装 OptiFine 时，**Continuity** 读同一套 `.properties`（超集）；**Fusion / Athena** 是完全不同的 JSON 体系。
- 47 张图的顺序**只由官方模板图定义**，不是 8 位邻居掩码的顺序——这一点最容易让自制生成器翻车。

---

## 1. 脉络与运行环境

| 时代 | 实现 | 位置 / 格式 |
|---|---|---|
| 1.6–1.12 | **MCPatcher**（CTM 原始出处，被 OptiFine 吸收） | `assets/minecraft/mcpatcher/ctm/` |
| 1.13+ | **OptiFine** 内置读取 | `assets/minecraft/optifine/ctm/` |
| Fabric / NeoForge / Forge（无 OptiFine） | **Continuity**、**Continuity: NeoForged** | 同一位置、同一 `.properties`，且是 OptiFine 规格的超集 |
| 全平台独立格式 | **Fusion (Connected Textures)**（SuperMartijn642） | `texture type` / `model type` JSON，不读 OptiFine CTM |
| Fabric/NeoForge 独立格式 | **Athena**（CTM Reborn 描述的那套） | `assets/<ns>/athena/<block>.json`，`"athena:loader": "athena:ctm"` |
| Forge 1.18.2 扩展 | **WesterosCTM** | 给 ConnectedTextureMod 增加 `westeros_ctm` 等额外类型（含“单张 12×4 模板图”写法） |

要点：**CTM 只在客户端生效**，且需要“读取器”（OptiFine 或 Continuity）。原版、Sodium 单独、Iris 单独都不读 CTM 文件夹。

出处：<https://optifine.readthedocs.io/ctm.html>、<http://sqwatermark.com/resguide/optifine/ctm/ctm.html>、<https://modrinth.com/mod/continuity>

---

## 2. 文件位置与加载规则

1. `.properties` 可放在 `optifine/ctm/` 的**任意层子目录**，子目录名不影响加载，只影响可读性与排序。
2. 同一方块被多个文件命中时：**按文件名字母序**取第一条命中。
3. 优先级硬规则：**`matchTiles` 的文件永远先于 `matchBlocks` 的文件**（Continuity 用 `prioritize` 属性把这条显式化，默认值 = “写了 `matchTiles` 就是 true”）。这条解释了“为什么我 alphabet 更靠前的 overlay 还是被覆盖”。
4. 文件名可推断匹配项：
   - `ctm/xxx/<name>.properties` → 默认 `matchTiles=<name>`
   - `ctm/xxx/block_<name>.properties` → 默认 `matchBlocks=<name>`
5. Continuity 额外从**所有命名空间**读 CTM 文件；OptiFine 只读 `minecraft` 命名空间。

出处：<https://optifine.readthedocs.io/ctm.html>、<https://github.com/PepperCode1/Continuity/wiki/Continuity-Connected-Textures-Specification>、<http://sqwatermark.com/resguide/optifine/ctm/overlay.html>

---

## 3. 公共属性全表

| 键 | 类型 / 取值 | 默认 | 说明 |
|---|---|---|---|
| `method` | 字面量 | 必填 | 见第 4 节 |
| `tiles` | 空格分隔的图块 ID 列表 | 必填 | 支持 `name`、`name.png`、`8-11` 区间、`full/path.png`、`<skip>`、`<default>`；**索引按展开后顺序从 0 数**（`0 1 3-5` 是 5 个，不是 3 个） |
| `matchBlocks` | 方块 ID 列表 | 由文件名推断 | 支持带状态：`minecraft:oak_stairs:facing=east:half=bottom` |
| `matchTiles` | 贴图 ID 列表 | 由文件名推断 | 优先于 `matchBlocks`；也可匹配 CTM 自己产出的贴图（`optifine/ctm/xxx/1.png`） |
| `connect` | `block` / `tile` / `state` | 方块类为 `block`，贴图类为 `tile` | 旧文档还列了 `material`（同材质相连），现行 OptiDocs 已不列，**按不存在处理更安全** |
| `faces` | `top/bottom/north/south/east/west/sides/all` | 全部 | 对任意形状生效；有 `axis` 状态时会按轴旋转 |
| `biomes` | 群系 ID 列表 | — | 首字符为 `!` 时整表取反 |
| `heights` | 整数或区间 | — | 1.18+ 可为负；Continuity 支持 `-64..`、`..256`、`-16..128` 省略号写法 |
| `minHeight` / `maxHeight` | 整数 | — | `heights` 的旧写法 |
| `name` | 字符串 | — | 只对可命名方块实体（信标、熔炉、附魔台、漏斗…）生效 |
| `weight` | 整数 | 0 | **旧属性，实际解析器不读**（1.15.2 源码考证）；想控优先级用文件位置 / `prioritize` |
| `innerSeams` | bool | false | `ctm` / `ctm_compact` 支持：连接时是否画内边缘接缝；Continuity 把它扩到 `horizontal` / `vertical` / `top` / `h+v` / `v+h` |

方法专属属性见下表（`weights`、`randomLoops`、`symmetry`、`linked`、`width`、`height`、`connectTiles`、`connectBlocks`、`tintIndex`、`tintBlock`、`layer`、`ctm.<N>`）。

出处：<https://optifine.readthedocs.io/ctm.html>、<http://sqwatermark.com/resguide/optifinedoc/ctm.html>、<https://archives.mcbbs.co/read.php?tid=896135>

---

## 4. 方法全表（含必需键与图块数）

| method | 图块数 | 专属属性 | 典型用途 |
|---|---|---|---|
| `ctm` | 47（第 47 格不用） | `innerSeams` | 玻璃、整片石材 |
| `ctm_compact` | 5 | `innerSeams`、`ctm.<N>` | 同上，用 20 象限拼装省图；**玻璃板会出 bug（optifine#463）** |
| `horizontal` | 4 | — | 书架、栅栏式横向延伸 |
| `vertical` | 4 | — | 竖向墙、柱子 |
| `horizontal+vertical` | 7 | — | 先横后竖 |
| `vertical+horizontal` | 7 | — | 先竖后横 |
| `top` | 1 | — | 砂岩：只看上方决定侧面 |
| `random` | 任意 | `weights`、`randomLoops`、`symmetry`、`linked` | 打散重复感、草地变体 |
| `repeat` | `width × height` | `width`、`height`、`symmetry` | 大面积铺固定图案（地砖、地毯） |
| `fixed` | 1 | — | 强制单图 |
| `overlay` | 17（17–20 格不用） | `connectTiles`、`connectBlocks`、`tintIndex`、`tintBlock`、`layer` | 方块交界过渡（草蔓延到石头） |
| `overlay_ctm` | 17 | 同上 | overlay 的 ctm 版（还看角） |
| `overlay_random` / `overlay_repeat` / `overlay_fixed` | 对应基础方法 | 同上 | overlay 的随机/重复/固定版 |

组合规则：

- `overlay` 想和其他方法共存，**必须按字母序在前**（`overlay*` 天然排在 `random`/`repeat` 前面，这也是命名暗示）。
- `ctm_compact` **不能**与任何 overlay 方法组合。
- `ctm.<N>=xxx`：`ctm_compact` 的特例补丁，`N` 是 47 模板里的索引，用来单独换掉某一格的默认拼装结果，不必退回全套 47 张。

### `random` 的四个细节

- `weights`：数量可不等，少了按已给权重均值补，多了忽略；权重不必归一。
- `randomLoops`：0–9，重复随机函数以增强随机性，调高会拖慢区块加载。
- `symmetry`：`none` / `opposite` / `all`，只对标准六面体生效（不吃栅栏、玻璃板）。
- `linked`：同一根“柱状”方块列使用同一随机种子（高草上下两半对齐）。要求多个文件都写 `linked=true` 且图块数、权重完全一致。

### `overlay` 的细节

- `connectTiles` / `connectBlocks` 决定“和谁”做过渡；不写就是和所有方块过渡。
- `tintIndex` 默认 -1（不染色）；要草色过渡必须同时写 `tintBlock`，否则取不到群系色。
- `layer`：OptiDocs 写 `cutout`（默认）| `translucent`；森罗万象版写 `cutout_mipped`（默认）| `cutout` | `translucent`。**两处不一致，实测为准**。

出处：<https://optifine.readthedocs.io/ctm.html>、<http://sqwatermark.com/resguide/optifinedoc/ctm.html>、<http://sqwatermark.com/resguide/optifine/ctm/ctm_compact.html>

---

## 5. 图块布局详解

### 5.1 `ctm` 的 47 格（12 列 × 4 行）

编号 0–46 使用，**右下角第 47 格留空**。左半边是外角、直边、端头，右半边是内角与三面/四面连接。

本地模板：`docs/ctm_templates/optifine_ctm_47_template.png`（另一份同内容的 `_alt` 版本备用）

### 5.2 为什么是 47

8 邻域理论上有 256 种，但**角只有当两个相邻边都有方块时才有意义**，有效组合收敛到 47。常用掩码位序（通用自动拼接约定，**不是 OptiFine 索引顺序**）：
N=1, NE=2, E=4, SE=8, S=16, SW=32, W=64, NW=128。

⚠️ OptiFine 的 0–46 编号与这套掩码**没有直接对应关系**，只由官方模板图定义。自研生成器不要按掩码顺序输出 47 张，要用官方模板或成熟转换工具核对。

### 5.3 `ctm_compact` 的 20 象限

5 张图各被横竖各切一刀 → 20 个象限，编号 0–19：`0.png`=0-3、`1.png`=4-7、`2.png`=8-11、`3.png`=12-15、`4.png`=16-19（每张内部左上/右上/左下/右下）。

用象限重新拼装即可得到 47 张。已核实的两个例子：

- **CTM #1（向右连接）** = 象限 `0, 13, 2, 15`（左侧 0.png 左半 + 右侧 3.png 右半）
- **CTM #16（L 形内角，向上+向右）** = 象限 `8, 17, 2, 15`

本地图：`docs/ctm_templates/ctm_compact_quadrants.png`

> “脑洞型” CTM（靠非标准拼接做花纹的）无法用 compact 还原，这是 compact 的固有上限。

### 5.4 `overlay` 的 21 格（7 列 × 3 行）

0–16 使用，17–20 保留空位。本地图：`docs/ctm_templates/ctm_overlay_21_template.png`

### 5.5 `horizontal` / `vertical` / `h+v` / `v+h` 的条带

- `horizontal`、`vertical`：1×4 长条，索引 0–3（3 = 两端都不连的“孤立”）。
- `horizontal+vertical`、`vertical+horizontal`：1×7 长条，索引 0–6。

本地模板：`docs/ctm_templates/optifine_hv_template.png`（四种方法的条带 + L 形用法示意）

---

## 6. 复制即用示例

```properties
# ① 标准 47：铁块全连接
method=ctm
tiles=0-46
matchTiles=iron_block

# ② 5 张图跑 8 方向 + 单格补丁
method=ctm_compact
tiles=0-4
innerSeams=true
ctm.16=special_corner
matchBlocks=minecraft:iron_block

# ③ 书架式左右连接
method=horizontal
tiles=0-3
matchTiles=bookshelf

# ④ 砂岩式只看上方
method=top
tiles=0
matchTiles=sandstone

# ⑤ 随机地面（带权重与对称）
method=random
tiles=0-3
weights=10 1 10 5
symmetry=opposite
matchTiles=stone

# ⑥ 2×2 图案大面积平铺
method=repeat
width=2
height=2
tiles=0-3
matchTiles=deepslate_tiles

# ⑦ 草蔓延到石头的过渡层（完整版）
method=overlay
tiles=0-16
matchTiles=stone
connectTiles=minecraft:grass_block_top
faces=top
tintIndex=0
tintBlock=minecraft:grass_block
layer=cutout

# ⑧ 高草上下半段随机对齐
method=random
tiles=grass_top1 grass_top2 grass_top3
weights=1 2 3
linked=true
```

---

## 7. 踩坑清单与已知 bug

1. **overlay 不显示**：`connectBlocks` 写了旧 ID（1.13 前 `grass`，现在方块是 `grass_block`，贴图才是 `grass_block_top`）；或漏了 `faces=top`；或被 `matchTiles` 的别的文件抢先。
2. **文件被“无故覆盖”**：忘了 `matchTiles` 的绝对优先规则。
3. **`.properties` 里混了两个方法的专属键**：解析行为未定义，通常整条失效。
4. **`ctm_compact` + 玻璃板**：官方已知问题 <https://github.com/sp614x/optifine/issues/463>，加 `faces=sides` 也修不干净，**玻璃板请用 47 格 ctm**。
5. **overlay 闪烁 / 偏移**：<https://github.com/sp614x/optifine/issues/1780>，与 tint 索引指向 + 相邻方块更新有关。
6. **`weight` 写了没用**：解析器不读。
7. **`tiles` 区间少写一个数**：整组索引错位一格，症状是“某个拐角永远是直边”。
8. **CTM 与 natural.properties / 随机纹理打架**：方块本身已有 random 时，overlay 会被干扰（跨节交叉影响）。

---

## 8. 运行环境对照

| 能力 | OptiFine | Continuity (Fabric/Quilt/Forge/NeoForge) | Fusion | Athena / CTM Reborn |
|---|---|---|---|---|
| OptiFine `.properties` CTM | ✅ | ✅（超集） | ❌ | ❌ |
| 自发光 / 自定义渲染层 | ✅ | ✅（1.21.1 起 custom block layers 在 26.1 被移除） | ✅（自有格式） | — |
| Sodium 共存 | ❌（替代它） | ✅（Sodium 0.6+ 自带 Fabric Rendering API，不需要 Indium） | ✅ | ✅ |
| 覆盖原版模型 | 会改玻璃板模型 | 不改模型（默认按贴图朝向） | 不改 | — |
| 关键差异 | — | `orient` 默认 `TEXTURE`；混合 h+v 连接更严格 | 判据/优先级/自发光更灵活 | `connect_to` 支持 tag、and/or/xor |

出处：<https://modrinth.com/mod/continuity>、<https://bravith.com/mods/continuity/installation-guide>、<https://modrinth.com/mod/fusion-connected-textures/version/1.3.0-fabric-mc1.21.5>、<https://modscraper.app/minecraft/mods/74774>

---

## 9. Continuity 规格增量（写“OptiFine + Continuity 双兼容”包时必读）

- **命名空间**：任意 namespace 都加载；`tiles` 里写了命名空间时路径解析规则会变（不展开 `8-11` 区间，`assets/minecraft/` 前缀不剥离）。
- **`orient`**：`NONE` / `STATE_AXIS` / `TEXTURE`。ctm 系默认 `TEXTURE`，对应 OptiFine 的 `NONE`；`horizontal`/`vertical` 系默认 `TEXTURE`，对应 OptiFine 的 `STATE_AXIS`。官方建议尽量别用 `STATE_AXIS`（原木等方块会错向）。
- **`prioritize`**：显式控制“先应用谁”，把 OptiFine 隐式的 matchTiles 优先规则打开/关闭。
- **`optifineOnly`**：true 时 Continuity 跳过该文件，用来放只在 OptiFine 下才正确的配置。
- **`resourceCondition`**：按“哪个包提供了某个资源”决定是否加载（内置包常用，ZIP 包一般不要用）。
- **`heights`**：支持 `..` 区间写法。
- **新增 overlay 方法**：`overlay_horizontal`、`overlay_vertical`、`overlay_horizontal+vertical`（别名 `overlay_h+v`）、`overlay_vertical+horizontal`（别名 `overlay_v+h`）。
- **`repeat`** 也吃 `symmetry`；`horizontal`/`top` 等也吃 `innerSeams`。

出处：<https://github.com/PepperCode1/Continuity/wiki/Continuity-Connected-Textures-Specification>

---

## 10. 学习路径与工具

**权威规格**

1. OptiDocs 官方（最准，逐方法模板 + 每条属性）：<https://optifine.readthedocs.io/ctm.html>
2. Continuity 规格增量：<https://github.com/PepperCode1/Continuity/wiki/Continuity-Connected-Textures-Specification>
3. MCBBS 存档的官方文档全译：<https://archives.mcbbs.co/read.php?tid=896135>

**中文实战教程（森罗万象，按顺序读最顺）**

- 目录：<http://sqwatermark.com/resguide/optifine/ctm/>
- CTM 方法入门：<http://sqwatermark.com/resguide/optifine/ctm/ctm.html>
- 简化 CTM（20 象限原理）：<http://sqwatermark.com/resguide/optifine/ctm/ctm_compact.html>
- 横向 / 竖向：`.../ctm/horizontal.html`、`.../ctm/vertical.html`
- 随机纹理：`.../ctm/random.html`
- 重复图案：`.../ctm/repeat.html`
- overlay 过渡：`.../ctm/overlay.html`、变体：`.../ctm/overlay-variants.html`
- 优先级：`.../ctm/weight.html`　杂项：`.../ctm/misc.html`
- 完整官方文档中文版：<http://sqwatermark.com/resguide/optifinedoc/ctm.html>

**工具**

- **Ewan Howell CTM Converter**：47 模板图 ⇄ 47 张散图互转，做包最省事：<https://ewanhowell.com/tools/ctmconverter>
- Photoshop 手工法（12×分辨率宽 × 4×高，划 48 格，右下角不用）：<http://www.shturl.cc/7dc083985c04662ccf4934978b017d26>

**本地模板（本次已存到项目里）**

- `docs/ctm_templates/optifine_ctm_47_template.png` — 47 格官方编号图
- `docs/ctm_templates/optifine_hv_template.png` — horizontal / vertical / h+v / v+h 条带 + L 形示意
- `docs/ctm_templates/ctm_compact_quadrants.png` — 5 张图 → 20 象限编号（自绘）
- `docs/ctm_templates/ctm_overlay_21_template.png` — overlay 7×3 网格，17–20 空位（自绘）
- `docs/ctm_templates/_gen_templates.py` — 上面两张自绘图的可复现脚本

---

## 11. 对 MatogeDerive 的落地清单

**扫描与校验**

1. 递归找 `assets/**/optifine/ctm/**/*.properties` 与遗留 `mcpatcher/ctm/**`。
2. 解析 `tiles`：展开 `a-b` 区间、按出现顺序算索引；识别 `<skip>` / `<default>`；带命名空间的路径单独走 Continuity 规则。
3. 按 `method` 校验图块数：`ctm`=47、`ctm_compact`=5（+`ctm.<N>` 追加）、`horizontal`/`vertical`=4、`h+v`/`v+h`=7、`top`/`fixed`=1、`repeat`=`width×height`、`overlay`=17。
4. 校验同组 PNG：全部存在、边长一致、为 2 的幂；缺图或尺寸不一致直接报契约级错误（和现有 seam/法线口径一致：数值类只留痕，契约类必报）。

**派生（缩放 / 版本迁移）**

5. `optifine/ctm/` 整树透传；散图**同比缩放**，绝不合并成大图、不重排编号。
6. `.properties` 文本不改（除非做版本迁移时方块 ID 变了）；`mcpatcher/ctm` 老路径在 1.13+ 是否仍被读取**需实机验证**，Continuity 只认 `optifine/ctm`，迁移时建议统一迁到 `optifine/ctm`。
7. 迁移时改 ID 的映射要落到 `matchBlocks` / `matchTiles` / `connectBlocks` / `connectTiles` / `tintBlock` 五个字段，不只改方块名。
8. 47 → 5 的反向压缩（可选功能）：只对来源是 compact 拼装、且 20 象限一致性通过校验的组做，否则保持 47。

**待实机验证的疑点**

9. CTM 散图能否自动吃同目录的 `<tile>_n.png` / `_s.png`（LabPBR 法线/高光）。验证法：给一个 `ctm_compact` 组的 `0.png` 配一张明显偏移的 `0_n.png`，开 Iris + 光影看高光是否跟着走。
10. `layer` 默认值到底是 `cutout` 还是 `cutout_mipped`（OptiDocs 与森罗万象冲突）。
11. `connect=material` 在目标版本是否仍被解析。

---

## 12. 已落地的演示：橡木板 ctm_compact

位置：`docs/ctm_demo/`

| 文件 | 内容 |
|---|---|
| `Matoge_CTM_Demo/` + `.zip` | 可直接丢进 resourcepacks 的演示包（1.20.1，pack_format 15） |
| `preview_before_after.png` | 同一摆放：无 CTM（每格自带边框）vs 有 CTM（只留轮廓） |
| `preview_5tiles.png` | 5 张图各自的含义 |
| `_build_plank_ctm_demo.py` | 从 `oak_planks.png` 现算 5 张图 + 渲染对照图，可复现 |
| `README.md` | 安装与验证步骤 |

做法要点（可复用到别的方块）：

- 边框按"开口边"画：贴边深缝 + 往里一条亮棱（`profiles()` 里的 `seam` / `ridge`），所以连通处自然无缝。
- `1.png` 只包上下、`2.png` 只包左右、`0.png` 四边全包、`4.png` 不画边、`3.png` 只在四个角补一小块（长度 ≈ 3 个缝宽）——`3.png` 不是"画一段长边"，它只负责把相邻两块边框在凹角处对不齐的那个缺口补上。
- 预览渲染器按标准 5 图规则拼象限（每个角看 上/侧/对角 三个邻居），因此预览与游戏内表现同源，不需要开游戏就能验拐角。

### 双材质（两个不同方块相邻）

`docs/ctm_demo/Matoge_CTM_TwoWood/` + `TwoWood_说明.md`：橡木 vs 深色橡木，各一套 5 图。

- `connect` 默认 `block`（相邻方块 **ID 相同**才连），`tile` 看**贴图文件相同**，`state` 看方块+状态；`material` 是旧属性，现行文档已不列。
- 两种木板既不同 ID 也不同贴图 → 各自在开口边画边 → **交界是两条背靠背的边（双缝）**，宽度是轮廓边框的两倍。写进同一个 `.properties` 也不合并。
- 想无缝只有三条路：缝宽减半（折中）、`connect=tile` + 两 ID 共用同一贴图（纯原版做不到）、`method=overlay` 过渡层（`ctm_compact` 不能与 overlay 组合）。
