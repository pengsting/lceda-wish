# 在已有原理图上原地改（点哪改哪）

这套能力的用途只有一句话：**用户指着图说「这里不对」，就在原图上改那一处，工程 ID、位号、其它图元全不动。**

不是"重新生成一块更好的板"，也不是"另存一版"。

---

## 一、为什么必须这样

以前每轮迭代都 `gen.py` 新建工程，结果 `preston-stm32f103rct6-minsys-auto` 跑到了 33 号，而且：

- 工程 UUID 变了，不是同一个工程，谈不上"在原图上改"
- 每次都要重新摆件、重新算坐标，改一处等于把整张图重画一遍
- 上一轮修好的地方，下一轮可能被布局算法又改回去

真实评审要的是「同一工程内修改」。所以生成器只负责**从零画第一版**，之后所有修改都走本流程。

---

## 二、三条命令

```bash
# 1. 先看清现在长什么样（只读，不写盘；会同时出整图 + 每个器件的引脚坐标）
python scripts/revise_inplace.py --name <工程名> --list \
       --render out/before.png --report out/snapshot.json

# 2. 写一张修改单，然后原地改（会先备份 .esch2 到 <工程>/.wish-backup/）
python scripts/revise_inplace.py --name <工程名> --patch fix.json \
       --render out/after.png --report out/report.json

# 3. 局部看不清楚就放大（坐标是原理图坐标，不是像素）
python scripts/revise_inplace.py --name <工程名> --list \
       --zoom 690,430,810,510 --zoom-out out/zoom.png
```

工程名就是 `Documents/LCEDA-Pro/projects/` 下的目录名；也可以用 `--project <xxx.eprj3>` 直接给路径。

---

## 三、修改单格式

```json
{
  "note": "写给人看的一句话，说明这次为什么改",
  "allowNetChange": false,
  "ops": [
    { "op": "shift",  "designator": "R1", "dx": 40 },
    { "op": "move",   "designator": "C3", "x": 335, "y": 405 },
    { "op": "rotate", "designator": "C3", "rotation": 180 },
    { "op": "remove_component", "designator": "C4" },
    { "op": "add_component", "designator": "C5", "lcsc": "C14663", "x": 400, "y": 300, "rotation": 90 },
    { "op": "remove_wire", "net": "+3V3", "line": [700, 475, 730, 475] },
    { "op": "add_wire",    "net": "+3V3", "line": [700, 475, 765, 475] },
    { "op": "move_label",  "from": [730, 475], "x": 765, "y": 475, "rotation": 90, "net": "+3V3" },
    { "op": "move_flag",   "from": [730, 465], "x": 730, "y": 465, "rotation": 90, "net": "GND" },
    { "op": "add_flag",    "type": "Ground", "net": "GND", "x": 545, "y": 240, "rotation": 270 },
    { "op": "remove_label","net": "GND", "x": 545, "y": 240 }
  ]
}
```

| op | 必填 | 说明 |
|---|---|---|
| `move` | `designator` + `x`/`y` | 绝对坐标 |
| `shift` | `designator` + `dx`/`dy` | 相对位移 |
| `rotate` | `designator` + `rotation`（或 `by`） | 角度，0/90/180/270 |
| `mirror` | `designator` + `mirror` | 镜像 |
| `remove_component` / `add_component` | `designator`（add 还要 `lcsc`、`x`、`y`） | 增删器件 |
| `add_wire` / `remove_wire` | `net` + `line`（扁平 `[x1,y1,x2,y2,…]`） | 增删导线；remove 也接受 `primitiveId` |
| `move_label` / `move_flag` | `from` 或 `primitiveId`，加新 `x`/`y` | 挪标签/符号 |
| `add_label` | `net` + `x`/`y` | 网络标签（默认竖排 `rotation=90`） |
| `add_flag` | `type`(`Ground`/`Power`) + `net` + `x`/`y` | 网络符号 |
| `remove_label` / `remove_flag` | `net` + `x`/`y`，或 `primitiveId` | 删标签/符号 |

`add_label` 的 `type` 也能换成 `Power`，但实测电源符号在渲染里图形几乎不可辨（容易和地混淆），本项目一律 **VDD 用文字标签、GND 用接地符号**。

---

## 四、判定（四条，缺一即 FAIL）

| # | 判据 | 为什么 |
|---|---|---|
| 1 | 每条 op 都执行成功，且**重开会话后**图上真的是目标值 | 会话内读到的不算，只有落盘的才算 |
| 2 | 关会话后 `.esch2` 的 **md5 变了** | `save()` 会撒谎：文档自己写着"无头环境可能返回 true 而未落盘" |
| 3 | **未被点名的图元零改动**（器件坐标/旋转、导线集合、符号集合、标签集合） | 这条才是"只改我说的那一处" |
| 4 | **网表不变**（除非修改单声明 `allowNetChange: true`） | 挪标签最容易"看着只是移了一下，其实网络断了" |

另外两个行为：

- **幂等**：图上已是目标状态时，不写盘、判 PASS，并打印"已是目标状态"。所以修改单可以安全重跑。
- **就近匹配有阈值**：`move_label`/`move_flag` 只给 `net` 时，会挑离目标最近的同名元素；距离超过 80 单位直接报错并列出候选，**不猜**。曾经因为没有这道阈值，把左边一颗标签挪到了右边。

---

## 五、顺序规则（照做，否则容易白改）

1. **删线会带走挂在上面的网络标签**。标签是导线组的子图元，`remove_wire` 之后旧标签消失。
   → 要"改线长"就写：`remove_wire` → `add_wire` → `add_label`，别指望旧标签还在。
2. **符号（net flag）不挂在导线上，是独立器件**，`remove_wire` 不会带走它，挪动用 `move_flag`。
3. **同一坐标有多个同名元素时必须给 `primitiveId` 或 `from`**，否则报"有 N 个元素落在同一坐标"。
4. 坐标单位是**整数原理图坐标**，**+y 朝上**（往上加 y）。这和屏幕坐标相反，写坐标前先看 `--list` 的输出。

---

## 六、GND 符号朝向（唯一一张可信的表）

`probe_rot.py` 把 4 个角度各挂在一根向右的横线末端，逐张放大看出来的：

| rotation | 0° | 90° | 180° | 270° |
|---|---|---|---|---|
| GND 本体朝向 | **下** | **右** | **上** | **左** |

换算：`dir 下→0、右→90、上→180、左→270`。

这张表我错过三次（一次照文档、一次照猜、一次左右整张写反），所以规矩是：**改朝向之前先跑 `probe_rot.py` 看图**，不要照文档也不要凭直觉。

另外一条从实测来的排版规则：**同一侧相邻 30 单位内、网络不同的两个脚，一律不许挂符号（符号本体跨约 80），改用文字标签。** 64 脚 LQFP 脚距只有 10，47 脚的地符号必然横穿 48 脚的 +3V3 线，换任何旋转都躲不开。

---

## 七、实测证据（2026-12-06）

| 验证项 | 结果 |
|---|---|
| 改一个器件坐标 + `save()` + 重开 | 文件 md5 `21e006cd9cac → bea1ef2dc660`，重开后坐标仍是 `605,600` |
| 三 op 组合（删线/加线/挪标签） | PASS，md5 变化，网表 3 个网络不变 |
| 幂等重跑 | 第二次执行不写盘，判 PASS 并提示"已是目标状态" |
| 误选保护 | 只给 `net` 且距离 240 单位时，拒绝执行并列出候选坐标 |
| 原地改 47 脚地符号朝向 | `move_flag` 一条 op，md5 变化，放大图确认不再横穿邻线 |

工程被改坏也不怕：每次修改前自动备份到 `<工程>/.wish-backup/P1.esch2.<时间戳>.bak`，`--no-backup` 可关。

---

## 八、给别人用的时候怎么交代

给使用者（或 Agent）只需要三句话：

1. **先 `--list`**，拿到器件位号、引脚坐标、现有导线/符号/标签（不要凭记忆写坐标）。
2. **只写"要改的那一处"**，不要顺手重排；判定会拦住任何未点名的改动。
3. **改完一定看 `--render` / `--zoom` 的图**，判定只管"是否落盘、是否动了别的"，**管不了"好不好看"**。

判定 PASS 但图不好看是正常的：这两件事分开管，别把"看着不顺眼"当成"改失败了"。
