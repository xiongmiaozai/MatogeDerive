# -*- coding: utf-8 -*-
"""贴图中英名称对照（只用于界面显示与搜索，不参与任何像素处理）。

命名规律来自 Minecraft 原版贴图：`<材质/颜色>_<主体>_<部件/状态>`。
所以翻译做成"精确长词优先 + 单词回退"的分词拼接，而不是逐张手工列举；
未命中就返回空串，界面退回只显示英文，绝不猜一个错的中文名。
"""

from __future__ import annotations

import re

# 长词优先：这些整体名不许被拆开（拆了会出现"石头砖墙"之类的错译）。
EXACT: dict[str, str] = {
    # 石族
    "stone": "石头", "stone_bricks": "石砖", "stone_brick": "石砖", "smooth_stone": "平滑石头",
    "cobblestone": "圆石", "mossy_cobblestone": "苔石", "stone_slab": "石头台阶",
    "granite": "花岗岩", "polished_granite": "磨制花岗岩",
    "diorite": "闪长岩", "polished_diorite": "磨制闪长岩",
    "andesite": "安山岩", "polished_andesite": "磨制安山岩",
    "deepslate": "深板岩", "cobbled_deepslate": "深板岩圆石", "polished_deepslate": "磨制深板岩",
    "deepslate_bricks": "深板岩砖", "deepslate_tiles": "深板岩瓦",
    "tuff": "凝灰岩", "calcite": "方解石", "dripstone_block": "滴水石块",
    "bedrock": "基岩", "obsidian": "黑曜石", "crying_obsidian": "哭泣的黑曜石",
    "netherrack": "下界岩", "soul_sand": "灵魂沙", "soul_soil": "灵魂土",
    "magma": "岩浆块", "magma_block": "岩浆块", "glowstone": "荧石", "sea_lantern": "海晶灯",
    "end_stone": "末地石", "end_stone_bricks": "末地石砖", "purpur_block": "紫珀块",
    "prismarine": "海晶石", "prismarine_bricks": "海晶石砖", "dark_prismarine": "暗海晶石",
    "sand": "沙子", "red_sand": "红沙", "gravel": "沙砾", "clay": "黏土", "dirt": "泥土",
    "coarse_dirt": "砂土", "rooted_dirt": "缠根泥土", "mud": "泥巴", "mud_bricks": "泥砖",
    "farmland": "耕地", "grass_block": "草方块", "grass_path": "土径", "dirt_path": "土径",
    "mycelium": "菌丝体", "podzol": "灰化土", "snow": "雪", "ice": "冰", "packed_ice": "浮冰",
    "blue_ice": "蓝冰", "frosted_ice": "霜冰", "sponge": "海绵", "wet_sponge": "湿海绵",
    "honey_block": "蜂蜜块", "slime_block": "黏液块",
    # 矿物 / 金属
    "coal_block": "煤炭块", "iron_block": "铁块", "gold_block": "金块",
    "diamond_block": "钻石块", "emerald_block": "绿宝石块", "lapis_block": "青金石块",
    "redstone_block": "红石块", "netherite_block": "下界合金块",
    "raw_iron_block": "粗铁块", "raw_gold_block": "粗金块", "raw_copper_block": "粗铜块",
    "copper_block": "铜块", "exposed_copper": "斑驳铜块", "weathered_copper": "风化铜块",
    "oxidized_copper": "氧化铜块", "cut_copper": "切制铜块",
    "amethyst_block": "紫水晶块", "budding_amethyst": "紫水晶母岩",
    "quartz_block": "石英块", "smooth_quartz": "平滑石英", "chiseled_quartz_block": "錾制石英块",
    # 矿石
    "coal_ore": "煤矿石", "iron_ore": "铁矿石", "copper_ore": "铜矿石", "gold_ore": "金矿石",
    "redstone_ore": "红石矿石", "lapis_ore": "青金石矿石", "diamond_ore": "钻石矿石",
    "emerald_ore": "绿宝石矿石", "nether_gold_ore": "下界金矿石", "nether_quartz_ore": "下界石英矿石",
    "ancient_debris": "远古残骸", "deepslate_coal_ore": "深层煤矿石",
    # 木材族（整体名优先）
    "oak_planks": "橡木木板", "oak_log": "橡木原木", "oak_leaves": "橡木树叶",
    "oak_sapling": "橡树苗", "oak_door": "橡木门", "oak_trapdoor": "橡木活板门",
    "oak_fence": "橡木栅栏", "oak_fence_gate": "橡木栅栏门", "oak_stairs": "橡木楼梯",
    "oak_slab": "橡木台阶", "oak_sign": "橡木告示牌", "oak_boat": "橡木船",
    "spruce_planks": "云杉木板", "spruce_log": "云杉原木", "spruce_leaves": "云杉树叶",
    "spruce_sapling": "云杉树苗", "spruce_door": "云杉门", "spruce_trapdoor": "云杉活板门",
    "birch_planks": "白桦木板", "birch_log": "白桦原木", "birch_leaves": "白桦树叶",
    "birch_sapling": "白桦树苗", "birch_door": "白桦门", "birch_trapdoor": "白桦活板门",
    "jungle_planks": "丛林木板", "jungle_log": "丛林原木", "jungle_leaves": "丛林树叶",
    "jungle_sapling": "丛林树苗", "jungle_door": "丛林门", "jungle_trapdoor": "丛林活板门",
    "acacia_planks": "金合欢木板", "acacia_log": "金合欢原木", "acacia_leaves": "金合欢树叶",
    "acacia_sapling": "金合欢树苗", "acacia_door": "金合欢门", "acacia_trapdoor": "金合欢活板门",
    "dark_oak_planks": "深色橡木木板", "dark_oak_log": "深色橡木原木",
    "dark_oak_leaves": "深色橡木树叶", "dark_oak_sapling": "深色橡树苗",
    "dark_oak_door": "深色橡木门", "dark_oak_trapdoor": "深色橡木活板门",
    "mangrove_planks": "红树木板", "mangrove_log": "红树原木", "mangrove_leaves": "红树树叶",
    "mangrove_roots": "红树根", "muddy_mangrove_roots": "沾泥的红树根",
    "cherry_planks": "樱花木板", "cherry_log": "樱花原木", "cherry_leaves": "樱花树叶",
    "cherry_sapling": "樱花树苗", "cherry_door": "樱花木门", "cherry_trapdoor": "樱花木活板门",
    "bamboo_planks": "竹板", "bamboo_mosaic": "竹马赛克", "bamboo_block": "竹块",
    "crimson_planks": "绯红木板", "crimson_stem": "绯红菌柄", "crimson_nylium": "绯红菌岩",
    "warped_planks": "诡异木板", "warped_stem": "诡异菌柄", "warped_nylium": "诡异菌岩",
    "stripped_oak_log": "去皮橡木原木", "stripped_birch_log": "去皮白桦原木",
    "stripped_spruce_log": "去皮云杉原木", "stripped_acacia_log": "去皮金合欢原木",
    "stripped_dark_oak_log": "去皮深色橡木原木", "stripped_jungle_log": "去皮丛林原木",
    # 岩石建材
    "bricks": "砖块", "nether_bricks": "下界砖块", "red_nether_bricks": "红色下界砖块",
    "sandstone": "砂岩", "red_sandstone": "红砂岩", "chiseled_sandstone": "錾制砂岩",
    "cut_sandstone": "切制砂岩", "smooth_sandstone": "平滑砂岩",
    "terracotta": "陶瓦", "glazed_terracotta": "带釉陶瓦",
    "white_wool": "白色羊毛", "orange_wool": "橙色羊毛", "magenta_wool": "品红色羊毛",
    "light_blue_wool": "淡蓝色羊毛", "yellow_wool": "黄色羊毛", "lime_wool": "黄绿色羊毛",
    "pink_wool": "粉红色羊毛", "gray_wool": "灰色羊毛", "light_gray_wool": "淡灰色羊毛",
    "cyan_wool": "青色羊毛", "purple_wool": "紫色羊毛", "blue_wool": "蓝色羊毛",
    "brown_wool": "棕色羊毛", "green_wool": "绿色羊毛", "red_wool": "红色羊毛",
    "black_wool": "黑色羊毛",
    "glass": "玻璃", "glass_pane": "玻璃板", "tinted_glass": "遮光玻璃",
    "white_stained_glass": "白色染色玻璃", "black_stained_glass": "黑色染色玻璃",
    # 功能方块
    "crafting_table": "工作台", "crafting_table_front": "工作台正面",
    "crafting_table_side": "工作台侧面", "crafting_table_top": "工作台顶面",
    "furnace": "熔炉", "furnace_front": "熔炉正面", "furnace_front_on": "熔炉正面（燃烧）",
    "furnace_side": "熔炉侧面", "furnace_top": "熔炉顶面",
    "blast_furnace": "高炉", "smoker": "烟熏炉", "smoker_front": "烟熏炉正面",
    "smoker_front_on": "烟熏炉正面（燃烧）", "smoker_bottom": "烟熏炉底面",
    "smoker_side": "烟熏炉侧面", "smoker_top": "烟熏炉顶面",
    "campfire": "营火", "soul_campfire": "灵魂营火", "fire": "火", "soul_fire": "灵魂火",
    "chest": "箱子", "ender_chest": "末影箱", "trapped_chest": "陷阱箱", "barrel": "木桶",
    "shulker_box": "潜影盒", "anvil": "铁砧", "chipped_anvil": "开裂的铁砧",
    "damaged_anvil": "损坏的铁砧", "grindstone": "砂轮", "smithing_table": "锻造台",
    "cartography_table": "制图台", "fletching_table": "制箭台", "loom": "织布机",
    "stonecutter_saw": "切石机锯片", "lectern": "讲台", "composter": "堆肥桶",
    "cauldron": "炼药锅", "water_cauldron": "装有水的炼药锅", "brewing_stand": "酿造台",
    "beacon": "信标", "conduit": "潮涌核心", "lodestone": "磁石", "respawn_anchor": "重生锚",
    "enchanting_table": "附魔台", "enchanting_table_top": "附魔台顶面",
    "enchanting_table_side": "附魔台侧面", "enchanting_table_bottom": "附魔台底面",
    "enchanting_table_book": "附魔台悬浮书", "bookshelf": "书架", "chiseled_bookshelf": "雕纹书架",
    "jukebox": "唱片机", "note_block": "音符盒", "target": "标靶", "bell": "钟",
    "ladder": "梯子", "scaffolding": "脚手架", "chain": "锁链", "lantern": "灯笼",
    "soul_lantern": "灵魂灯笼", "torch": "火把", "soul_torch": "灵魂火把",
    "redstone_torch": "红石火把", "redstone_lamp": "红石灯", "redstone_lamp_on": "红石灯（亮）",
    "redstone_dust_dot": "红石粉点", "redstone_dust_line0": "红石粉线", "repeater": "红石中继器",
    "comparator": "红石比较器", "observer": "侦测器", "piston_side": "活塞侧面",
    "piston_top": "活塞顶面", "piston_top_sticky": "黏性活塞顶面", "piston_bottom": "活塞底面",
    "piston_inner": "活塞内部", "dispenser_front": "发射器正面", "dropper_front": "投掷器正面",
    "hopper_inside": "漏斗内部", "hopper_outside": "漏斗外侧", "hopper_top": "漏斗顶面",
    "rail": "铁轨", "rail_corner": "铁轨拐角", "golden_rail": "充能铁轨",
    "detector_rail": "探测铁轨", "activator_rail": "激活铁轨", "rail_normal": "普通铁轨",
    "lever": "拉杆", "tripwire": "绊线", "tripwire_hook": "绊线钩",
    "daylight_detector_top": "阳光探测器顶面", "daylight_detector_side": "阳光探测器侧面",
    "sculk": "幽匿块", "sculk_catalyst_top": "幽匿催发体顶面", "sculk_sensor_top": "幽匿感测体顶面",
    "sculk_vein": "幽匿脉络", "sculk_shrieker_top": "幽匿尖啸体顶面",
    "spawner": "刷怪笼", "trial_spawner_top": "试炼刷怪笼顶面",
    "vault_front_off": "宝库正面（关）", "vault_front_on": "宝库正面（开）",
    # 农作物 / 植物
    "wheat_stage0": "小麦（幼苗）", "wheat_stage7": "小麦（成熟）",
    "carrots_stage0": "胡萝卜（幼苗）", "carrots_stage3": "胡萝卜（成熟）",
    "potatoes_stage0": "马铃薯（幼苗）", "potatoes_stage3": "马铃薯（成熟）",
    "beetroots_stage0": "甜菜根（幼苗）", "beetroots_stage3": "甜菜根（成熟）",
    "pumpkin": "南瓜", "carved_pumpkin": "雕刻南瓜", "jack_o_lantern": "南瓜灯",
    "melon": "西瓜", "melon_side": "西瓜侧面", "melon_top": "西瓜顶面",
    "cactus": "仙人掌", "cactus_side": "仙人掌侧面", "cactus_top": "仙人掌顶面",
    "bamboo_stalk": "竹竿", "sugar_cane": "甘蔗", "vine": "藤蔓", "lily_pad": "睡莲",
    "lily_of_the_valley": "铃兰", "dandelion": "蒲公英", "poppy": "虞美人",
    "blue_orchid": "兰花", "allium": "绒球葱", "azure_bluet": "蓝花美耳草",
    "red_tulip": "红色郁金香", "orange_tulip": "橙色郁金香", "white_tulip": "白色郁金香",
    "pink_tulip": "粉红色郁金香", "oxeye_daisy": "滨菊", "cornflower": "矢车菊",
    "wither_rose": "凋灵玫瑰", "sunflower": "向日葵", "lilac": "丁香",
    "rose_bush": "玫瑰丛", "peony": "牡丹", "torchflower": "火把花", "pitcher_crop_top": "瓶子草顶面",
    "oak_leaves": "橡木树叶", "short_grass": "矮草丛", "tall_grass": "高草丛",
    "fern": "蕨", "dead_bush": "枯萎的灌木", "seagrass": "海草",
    # 下界 / 末地
    "nether_wart_stage2": "下界疣（成熟）", "nether_portal": "下界传送门",
    "end_portal_frame_top": "末地传送门框架顶面", "end_portal_frame_side": "末地传送门框架侧面",
    "chorus_plant": "紫颂植物", "chorus_flower": "紫颂花", "dragon_egg": "龙蛋",
    "shulker_top": "潜影贝顶面",
    # 装饰 / 其他
    "flower_pot": "花盆", "armor_stand": "盔甲架", "item_frame": "物品展示框",
    "painting": "画", "glow_item_frame": "荧光物品展示框",
    # 实体
    "zombie": "僵尸", "zombie_villager": "僵尸村民", "skeleton": "骷髅", "creeper": "苦力怕",
    "spider": "蜘蛛", "enderman": "末影人", "witch": "女巫", "slime": "史莱姆",
    "ghast": "恶魂", "blaze": "烈焰人", "villager": "村民", "wandering_trader": "流浪商人",
    "iron_golem": "铁傀儡", "snow_golem": "雪傀儡", "wolf": "狼", "cat": "猫",
    "horse": "马", "cow": "牛", "pig": "猪", "sheep": "羊", "chicken": "鸡",
    "rabbit": "兔子", "fox": "狐狸", "bee": "蜜蜂", "bat": "蝙蝠", "parrot": "鹦鹉",
    "dolphin": "海豚", "turtle": "海龟", "axolotl": "美西螈", "allay": "悦灵",
    "warden": "监守者", "piglin": "猪灵", "hoglin": "疣猪兽", "strider": "炽足兽",
    "ender_dragon": "末影龙", "wither": "凋灵", "phantom": "幻翼", "shulker": "潜影贝",
    "guardian": "守卫者", "elder_guardian": "远古守卫者", "ravager": "劫掠兽",
    "pillager": "掠夺者", "vindicator": "卫道士", "evoker": "唤魔者", "vex": "恼鬼",
    "illusioner": "幻术师", "zoglin": "僵尸疣猪兽", "zombified_piglin": "僵尸猪灵",
    # 界面 / 杂项
    "widgets": "界面控件", "icons": "图标", "bars": "状态条", "crosshair": "准星",
    "hotbar": "快捷栏", "hotbar_selection": "快捷栏选中框", "button": "按钮",
    "options_background": "选项背景", "title_background": "标题背景",
    "pack": "资源包图标", "sun": "太阳", "moon_phases": "月相", "rain": "雨",
    "snow": "雪", "particle": "粒子", "particles": "粒子",
}

# 原子词：可自由拼接（左→右顺序拼接即为中文名）。
WORDS: dict[str, str] = {
    # 树种 / 材质前缀
    "oak": "橡木", "spruce": "云杉木", "birch": "白桦木", "jungle": "丛林木",
    "acacia": "金合欢木", "dark_oak": "深色橡木", "mangrove": "红树木", "cherry": "樱花木",
    "bamboo": "竹", "crimson": "绯红木", "warped": "诡异木", "stripped": "去皮",
    # 颜色
    "white": "白色", "orange": "橙色", "magenta": "品红色", "light_blue": "淡蓝色",
    "yellow": "黄色", "lime": "黄绿色", "pink": "粉红色", "gray": "灰色",
    "light_gray": "淡灰色", "cyan": "青色", "purple": "紫色", "blue": "蓝色",
    "brown": "棕色", "green": "绿色", "red": "红色", "black": "黑色",
    # 加工状态
    "polished": "磨制", "smooth": "平滑", "chiseled": "錾制", "cut": "切制",
    "cracked": "裂纹", "mossy": "苔", "weathered": "风化", "exposed": "斑驳",
    "oxidized": "氧化", "waxed": "打蜡", "crying": "哭泣的", "infested": "被虫蚀的",
    "raw": "粗", "soul": "灵魂", "glowing": "发光", "lit": "点燃", "unlit": "熄灭",
    # 主体
    "planks": "木板", "log": "原木", "wood": "木头", "leaves": "树叶", "sapling": "树苗",
    "door": "门", "trapdoor": "活板门", "fence": "栅栏", "gate": "门", "stairs": "楼梯",
    "slab": "台阶", "wall": "墙", "button": "按钮", "pressure_plate": "压力板",
    "sign": "告示牌", "boat": "船", "brick": "砖", "bricks": "砖块", "tile": "瓦",
    "tiles": "瓦", "block": "块", "ore": "矿石", "stem": "菌柄", "hyphae": "菌丝体",
    "nylium": "菌岩", "roots": "根", "wart": "疣", "fungus": "菌", "shroomlight": "菌光体",
    "sand": "沙", "sandstone": "砂岩", "gravel": "沙砾", "clay": "黏土", "dirt": "泥土",
    "grass": "草", "snow": "雪", "ice": "冰", "glass": "玻璃", "pane": "板",
    "wool": "羊毛", "carpet": "地毯", "terracotta": "陶瓦", "concrete": "混凝土",
    "concrete_powder": "混凝土粉末", "glazed": "带釉", "copper": "铜", "iron": "铁",
    "gold": "金", "diamond": "钻石", "emerald": "绿宝石", "lapis": "青金石",
    "redstone": "红石", "quartz": "石英", "amethyst": "紫水晶", "netherite": "下界合金",
    "coal": "煤炭", "charcoal": "木炭", "prismarine": "海晶石", "purpur": "紫珀",
    "purpur_block": "紫珀块", "shulker": "潜影", "box": "盒", "chest": "箱子",
    "barrel": "木桶", "furnace": "熔炉", "smoker": "烟熏炉", "blast": "高炉",
    "campfire": "营火", "torch": "火把", "lantern": "灯笼", "candle": "蜡烛",
    "anvil": "铁砧", "cauldron": "炼药锅", "brewing_stand": "酿造台", "hopper": "漏斗",
    "piston": "活塞", "sticky": "黏性", "observer": "侦测器", "dispenser": "发射器",
    "dropper": "投掷器", "repeater": "中继器", "comparator": "比较器", "rail": "铁轨",
    "lever": "拉杆", "tripwire": "绊线", "hook": "钩", "target": "标靶", "bell": "钟",
    "ladder": "梯子", "chain": "锁链", "scaffolding": "脚手架", "bookshelf": "书架",
    "lectern": "讲台", "loom": "织布机", "composter": "堆肥桶", "beacon": "信标",
    "conduit": "潮涌核心", "lodestone": "磁石", "anchor": "锚", "respawn": "重生",
    "enchanting": "附魔", "table": "台", "book": "书", "jukebox": "唱片机",
    "note": "音符", "spawner": "刷怪笼", "vault": "宝库", "trial": "试炼",
    "sculk": "幽匿", "catalyst": "催发体", "sensor": "感测体", "shrieker": "尖啸体",
    "vein": "脉络", "bone": "骨", "fossil": "化石", "coral": "珊瑚", "kelp": "海带",
    "seagrass": "海草", "sponge": "海绵", "wet": "湿", "honey": "蜂蜜", "slime": "黏液",
    "magma": "岩浆", "lava": "岩浆", "water": "水", "fire": "火", "portal": "传送门",
    "end": "末地", "nether": "下界", "chorus": "紫颂", "dragon": "龙", "egg": "蛋",
    "flower": "花", "pot": "盆", "armor": "盔甲", "stand": "架", "item": "物品",
    "frame": "展示框", "painting": "画", "wheat": "小麦", "carrot": "胡萝卜",
    "potato": "马铃薯", "beetroot": "甜菜根", "pumpkin": "南瓜", "melon": "西瓜",
    "cactus": "仙人掌", "sugar": "糖", "cane": "蔗", "vine": "藤蔓", "lily": "睡莲",
    "pad": "叶", "dandelion": "蒲公英", "poppy": "虞美人", "orchid": "兰花",
    "tulip": "郁金香", "daisy": "雏菊", "cornflower": "矢车菊", "rose": "玫瑰",
    "bush": "丛", "sunflower": "向日葵", "lilac": "丁香", "peony": "牡丹",
    "grass_block": "草方块", "farmland": "耕地", "path": "径", "podzol": "灰化土",
    "mycelium": "菌丝体", "moss": "苔藓", "mud": "泥", "bedrock": "基岩",
    "obsidian": "黑曜石", "basalt": "玄武岩", "blackstone": "黑石", "gilded": "镶金",
    "basalt_top": "玄武岩顶面", "granite": "花岗岩", "diorite": "闪长岩",
    "andesite": "安山岩", "deepslate": "深板岩", "tuff": "凝灰岩", "calcite": "方解石",
    "dripstone": "滴水石", "amethyst_block": "紫水晶块", "budding": "母岩",
    "clusters": "簇", "shard": "碎片", "sun": "太阳", "moon": "月亮",
    "phases": "月相", "rain": "雨", "starfield": "星空", "cloud": "云",
    "sky": "天空", "world0": "主世界", "environment": "环境", "particle": "粒子",
    "entity": "实体", "item": "物品", "block": "方块", "ui": "界面",
    # 部件 / 视角 / 状态
    "top": "顶面", "bottom": "底面", "side": "侧面", "front": "正面", "back": "背面",
    "inner": "内部", "outer": "外部", "inside": "内部", "outside": "外侧",
    "upper": "上部", "lower": "下部", "end": "端", "head": "头", "body": "身体",
    "leg": "腿", "arm": "手臂", "wing": "翅膀", "tail": "尾", "on": "（开启）",
    "off": "（关闭）", "open": "（打开）", "closed": "（关闭）",
    "stage0": "（幼苗）", "stage1": "（生长一）", "stage2": "（生长二）",
    "stage3": "（成熟）", "stage4": "（生长四）", "stage5": "（生长五）",
    "stage6": "（生长六）", "stage7": "（成熟）",
    "age0": "（阶段0）", "age1": "（阶段1）", "age2": "（阶段2）", "age3": "（阶段3）",
    "powered": "（激活）", "lit": "（点燃）", "extinguished": "（熄灭）",
    "corner": "拐角", "straight": "直段", "tip": "尖端", "base": "底座",
    # 补充词（按母包 1043 张基色贴图的未命中名单逐条补）
    "foliage": "树叶", "dry_foliage": "枯叶", "cloud": "云", "sunflare": "日晕",
    "starfield": "星空", "cluster": "簇", "bud": "芽", "large": "大型",
    "medium": "中型", "small": "小型", "attached": "附着", "stem": "茎",
    "azalea": "杜鹃", "flowering": "开花", "potted": "盆栽", "bush": "灌木",
    "beehive": "蜂箱", "bee_nest": "蜂巢", "bee": "蜜蜂", "nest": "巢",
    "honey": "蜂蜜", "honeycomb": "蜜脾", "beetroots": "甜菜根", "carrots": "胡萝卜",
    "potatoes": "马铃薯", "dripleaf": "垂滴叶", "down": "向下", "up": "向上",
    "pointed": "尖头", "frustum": "台柱", "middle": "中段", "merge": "合并",
    "stained": "染色", "pane_top": "板顶面", "brain": "脑纹", "bubble": "气泡",
    "fire_coral": "火珊瑚", "horn": "角状", "tube": "管状", "coral": "珊瑚",
    "fan": "扇", "dead": "死亡的", "mushroom": "蘑菇", "brown_mushroom": "棕色蘑菇",
    "red_mushroom": "红色蘑菇", "inside": "内部", "cake": "蛋糕", "calibrated": "校准",
    "input": "输入", "cartography_table": "制图台", "side1": "侧面一", "side2": "侧面二",
    "side3": "侧面三", "cave": "洞穴", "vines": "藤蔓", "twisting_vines": "缠怨藤",
    "weeping_vines": "垂泪藤", "plant": "植株", "command_block": "命令方块",
    "chain_command_block": "连锁命令方块", "repeating_command_block": "循环命令方块",
    "conditional": "条件", "data": "数据", "load": "加载", "save": "保存",
    "empty": "空", "occupied": "满", "cobweb": "蜘蛛网", "cocoa": "可可豆",
    "compost": "堆肥", "ready": "已满", "inverted": "反向", "debug": "调试",
    "destroy": "破坏", "stage": "阶段", "vertical": "竖直", "horizontal": "水平",
    "dried_kelp": "干海带", "kelp": "海带", "eye": "眼", "end_rod": "末地烛",
    "moist": "湿润", "frogspawn": "青蛙卵", "lichen": "地衣", "overlay": "叠加层",
    "pivot": "转轴", "round": "圆盘", "hanging": "垂挂", "roots": "根",
    "hay": "干草", "hay_block": "干草块", "jigsaw": "拼图方块", "lock": "锁",
    "fern": "蕨", "sides": "侧面", "lightning": "闪电", "rod": "针",
    "propagule": "胎生苗", "sprouts": "苗", "froglight": "蛙明灯", "ochre": "赭黄",
    "pearlescent": "珠光", "verdant": "青翠", "packed_mud": "压实泥巴", "moss": "苔藓",
    "pale": "苍白", "pale_oak": "苍白橡木", "petals": "花瓣", "pitcher_crop": "瓶子草作物",
    "powder_snow": "细雪", "pillar": "柱", "reinforced": "加固", "pickle": "海泡菜",
    "sea_pickle": "海泡菜", "sniffer": "嗅探兽", "not_cracked": "未裂",
    "slightly_cracked": "微裂", "very_cracked": "严重开裂", "east": "东面",
    "north": "北面", "south": "南面", "west": "西面", "spore": "孢子", "blossom": "花",
    "stonecutter": "切石机", "structure_block": "结构方块", "suspicious": "可疑",
    "sweet_berry": "甜浆果", "berry": "浆果", "tnt": "TNT", "boots": "靴子",
    "chestplate": "胸甲", "helmet": "头盔", "leggings": "护腿", "sword": "剑",
    "crystal": "水晶", "bands": "环带", "orn": "纹饰", "gold_orn": "金饰",
    "leather": "皮革", "metal": "金属", "steel": "钢", "damascus": "大马士革",
    "pif": "粒子图标", "sga": "银河字母", "layer_1": "第一层", "layer_2": "第二层",
    "models": "模型", "armor": "盔甲",
    "big": "大型", "big_dripleaf": "大型垂滴叶", "small_dripleaf": "小型垂滴叶",
    "golden": "金", "daylight": "日光", "glow": "发光", "detector": "探测器", "singleleaf": "单叶",
    "torchflower_crop": "火把花作物", "redstone_dust_line1": "红石粉线",
    "redstone_dust_overlay": "红石粉叠加层",
    "large_fern": "大型蕨", "large_amethyst_bud": "大型紫水晶芽",
}

# 画的官方名（painting 目录单独走这张表，避免 "stage/back/plant" 与方块词冲突）。
PAINTINGS: dict[str, str] = {
    "alban": "阿尔班", "aztec": "阿兹特克", "aztec2": "阿兹特克二",
    "backyard": "后院", "back": "背面", "baroque": "巴洛克", "bomb": "炸弹",
    "bouquet": "花束", "burning_skull": "燃烧的头骨", "bust": "半身像",
    "cavebird": "洞穴鸟", "changing": "变化", "cotan": "科坦", "courbet": "库尔贝",
    "creebet": "苦力怕贝特", "donkey_kong": "驴刚", "earth": "大地",
    "endboss": "末地霸主", "fighters": "斗士", "finding": "发现", "humble": "谦卑",
    "kebab": "烤肉串", "lowmist": "低雾", "match": "火柴", "meditative": "冥想",
    "orb": "球体", "owlemons": "猫头鹰与柠檬", "passage": "通道", "pigscene": "猪场景",
    "plant": "植物", "pointer": "指针", "pond": "池塘", "pool": "水池", "sea": "海",
    "skull_and_roses": "头骨与玫瑰", "stage": "舞台", "sunflowers": "向日葵",
    "sunset": "日落", "tides": "潮汐", "unpacked": "拆包", "void": "虚空",
    "wasteland": "荒地", "wind": "风",
}


def _strip_channel(stem: str) -> str:
    for suffix in ("_n", "_s", "_m"):
        if stem.endswith(suffix):
            return stem[: -len(suffix)]
    return stem


def _split_tokens(stem: str) -> list[str]:
    """把 `side0` / `cloud1` / `starfield01` 拆成 词 + 数字，便于逐段翻译。"""
    # 预拆分只在 _translate 的按需阶段做：这里先原样切分，保住
    # `redstone_dust_line1` 这类整词条能被 span 匹配到。
    return stem.split("_")


def _translate(stem: str) -> str:
    tokens = _split_tokens(stem)
    out: list[str] = []
    index = 0
    while index < len(tokens):
        matched = False
        # 长词优先：EXACT（含多词整体名）> WORDS（原子词）。任何跨度都允许
        # 命中 WORDS，否则 `black_concrete_powder` 这类会在残段上断掉。
        for span in (4, 3, 2, 1):
            if index + span > len(tokens):
                continue
            key = "_".join(tokens[index : index + span])
            if key in EXACT:
                out.append(EXACT[key])
                index += span
                matched = True
                break
            if key in WORDS:
                out.append(WORDS[key])
                index += span
                matched = True
                break
        if matched:
            continue
        token = tokens[index]
        # 整词查不到时再尝试拆「词根 + 数字」（cloud1 / side4 / debug2）；
        # stage1 这类在词表里有整词条的，会先被上面的 span 命中，不会被拆碎。
        number_split = re.match(r"^([a-z]+?)(\d+)$", token)
        if number_split and (number_split.group(1) in WORDS or number_split.group(1) in EXACT):
            tokens[index : index + 1] = [number_split.group(1), number_split.group(2)]
            continue
        # 纯数字（阶段/朝向/层数）和单字母（银河字母粒子 sga_a..z）原样保留。
        if token.isdigit() or len(token) == 1:
            out.append(token)
            index += 1
            continue
        return ""
    return "".join(out)


def zh_label(rel: str) -> str:
    """把贴图相对路径翻成中文名；翻不出就返回空串（界面只显示英文）。"""
    name = rel.rsplit("/", 1)[-1]
    stem = name[:-4] if name.lower().endswith(".png") else name

    if "painting/" in rel.replace("\\", "/"):
        base = re.sub(r"_\d+$", "", stem)
        return "画：" + PAINTINGS.get(base, base)

    stem = _strip_channel(stem)

    # 母包自定义的 `_h`（高度图）后缀：译完主干再标出来，避免当成普通贴图。
    if stem.endswith("_h"):
        inner = zh_label(stem[:-2].replace("/", "_") + ".png")
        return f"{inner}（高度）" if inner else ""

    if stem in EXACT:
        return EXACT[stem]
    return _translate(stem)


def display_label(rel: str) -> str:
    """下拉框/预览标题用的中英双标签：`石头 · stone`（无中文名则只给英文）。"""
    basename = rel.rsplit("/", 1)[-1].replace(".png", "")
    zh = zh_label(rel)
    return f"{zh} · {basename}" if zh else basename


def search_text(rel: str) -> str:
    """搜索用文本：中文名 + 英文文件名 + 英文全路径，空格分词后逐词 AND 匹配。"""
    return f"{zh_label(rel)} {rel}"
