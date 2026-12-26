# 双材质演示：两种木板相邻会怎样

`Matoge_CTM_TwoWood/` —— 橡木板 + 深色橡木板，各一套 `ctm_compact` 5 图。

## 结论：CTM 不会把两种不同方块连成一片

连接判定由 `connect` 决定，默认 `block`：

| connect | 连接条件 |
|---|---|
| `block`（方块类默认） | 相邻方块的 **ID 相同** |
| `tile`（贴图类默认） | 相邻方块用的 **贴图文件相同** |
| `state` | 方块 + 方块状态都相同 |
| `material` | 材料相同（旧版属性，现行文档已不列） |

`oak_planks` 与 `dark_oak_planks` 既不同 ID、也不同贴图，所以两种判定都不成立 →
两块各自在自己的开口边画边框 → **交界处出现两条背靠背的边（双缝）**，宽度是整个轮廓
边框的两倍。把两个 ID 写进同一个 `.properties` 也不会改变这一点，因为每块仍然只跟
"自己这个 ID" 比较。

## 三条可走的路

| 方案 | 效果 | 代价 |
|---|---|---|
| 接受双缝，把缝宽减半 | 交界读起来像一条正常板缝 | 外圈轮廓的边也一起变细 |
| `connect=tile` + 两个 ID 共用同一张贴图 | 真正无缝，一片到底 | 只适用于"不同 ID 同贴图"（模组方块常见），纯原版两种木板做不到 |
| `method=overlay` 过渡层 | 交界处叠一条过渡边（草→土那种逻辑），视觉上"接"起来 | 要另画 17 张 overlay 图；`ctm_compact` 不能和 overlay 组合 |

## 包内结构

```
Matoge_CTM_TwoWood/
├─ pack.mcmeta                                     pack_format 15
└─ assets/minecraft/
   ├─ textures/block/oak_planks.png                两份基色（自包含）
   ├─ textures/block/dark_oak_planks.png
   └─ optifine/ctm/
      ├─ oak/{0..4}.png + oak_planks.properties            matchBlocks=minecraft:oak_planks
      └─ dark_oak/{0..4}.png + dark_oak_planks.properties  matchBlocks=minecraft:dark_oak_planks
```

## 复现

```powershell
python docs\ctm_demo\_build_two_wood_demo.py
```

产出 `preview_two_wood.png`（上：标准缝宽的双缝；下：缝宽减半）和
`preview_two_wood_zoom.png`（交界处 2 倍放大，能看清"亮棱—暗缝—暗缝—亮棱"这两道边）。
