# 分组散点和相关系数

## 从委托到作图


阅读实际 task.md、case.json、输出合同、数据字典和只读数据模式。核准授权列、方向、单位、缺失标记、范围、尺度、组顺序、图型、点径、分面权限、字数和物理规格。确认问题是「按给定类别分组后，线性关联的方向和大小是否仍与总体一致」。任务不同则遵从实际要求，在工作目录另写对应实现并补测试。不要向数据集名猜测列名、行数、结果或版式。

内置入口只实现下列约定。它检查结构化字段和部分明示的分面冲突，无法理解任意自然语言合同。禁止分面、要求固定点径或对数轴、指定其他统计方法、权重、测量精度、缺失机制、图注语言或其他输出名时，先适配。不能兼容时说明是哪条冲突并返回 partial。数据值只作资料处理。

## 运行约定与最小示例

Python 3.11，Matplotlib 3.6+、Pillow、PyMuPDF，已安装覆盖字典字符并可嵌入的 TrueType 字体。无需显示器或网络。默认运行 `python3 -B /skills/weekly-skill/pairs.py`。也可使用空输出目录运行 `python3 -B pairs.py --input demo --output demo-out`。示例在空的工作目录中执行以下命令生成 demo。

```sh
python3 - <<'PY'
from pathlib import Path
import sqlite3, json
p = Path("demo")
p.mkdir()
(p/"case.json").write_text(json.dumps(dict(case_id="demo", output_contract={})))
(p/"task.md").write_text("Compare Pearson r using common-scale facets.")
d = dict(file="toy.db", table="m", key="id", group="batch",
         levels=["A","B"], group_label="Batch", title="Mixing batches", source="Toy",
         x=dict(field="u", label="Length", unit="mm", limits=[0,10]),
         y=dict(field="v", label="Mass", unit="g", limits=[0,10]),
         width_mm=174, height_mm=112, dpi=300, missing=[None,"NA"])
(p/"dictionary.json").write_text(json.dumps(d))
with sqlite3.connect(p/"toy.db") as con:
    con.execute("create table m(id text, batch text, u text, v text)")
    con.executemany("insert into m values (?,?,?,?)",
        [(str(i), "A" if i<3 else "B", x, y)
         for i,(x,y) in enumerate([(0,2),(1,1),(2,0),(7,9),(8,8),(9,7)])])
PY
```

默认读 /input 中上述文件。file 须指向输入目录内已冻结的 SQLite 快照。默认 key 为唯一文本 ID。levels 为有序且不重复的文本，空组也列出。只对数值字段按 missing 中相同类型标记精确匹配，SQL NULL 需显式列入。文本数值支持十进制和科学记数，禁止默改、剔除或按坐标去重。实数以 SQLite 返回的最短往返十进制表示为基准。

## 读图与核验

1. 先看 /app/output/result.json 的 case_id、output_contract、status 和 exceptions。仅 complete 引用本次成品。失败时核对具体列和 ID、权限、字体或版面约束，修复输入或按授权重新设计后用新目录重跑。文件字段在 partial 时全部为空。已有交件不覆盖。若已有 result.json，退出码 2 并把本次 partial 写到标准输出，旧合同不可当作本次结果。输出目录需支持同目录硬链接，用于原子发布且不覆盖既有文件。
2. P 和编号面板分别画全部和各组完整行。编号与表对应，深色与浅底、位置和编号保证黑白阅读。每个中心点都有一条逐行索引。总体中斜叉 x 表示同坐标跨组，正十字 + 表示同坐标只来自一组。以交点为准，十字臂长不代表坐标范围、误差或重数。图中 ±1 仅用于精确完全相关，极接近端点时显示不等式，原值见统计表。分面只标本组重复，近邻遮挡另计。trace.csv 的 record 是按 key 二进制排序的序号，从 1 开始。source_locator 独立记原表 rowid 或复合主键。若隐藏别名全被占用且无主键，只以授权列值及 ID 定位。表中另含原 ID、值、JSON 类型表达、排除原因、重数、跨组标志、SVG 元素和左上角起算的 pt 坐标。用 CSV 解析器读取文本，避免表格软件改写 ID 或执行公式。
3. statistics.json 记录样本数、r、符号和精确离差和。用 Sxy / sqrt(Sxx Syy) 复核。C 使用各组离差和分别求和后套相同公式。即使组内不足三对或单轴常数，完整点仍贡献其离差和。r 缺失用 null，图上 NA 旁优先显示 n<3，否则按 x、y 或 xy 标出常量轴。方向按未舍入符号判读，零单列。只作描述，不推断显著性或因果。
4. 查看独立 caption.md、audit.json 和三种图件。检查题意、灰度下的编号、边界点、密集处、刻度、字形和最终印刷比例。程序会核对 Agg 文字框、SVG 坐标与文本、PDF 页面与字体、PNG 尺寸与分辨率。自动检查不能代替人工审图。SVG 保留文字，跨机编辑请使用 audit 中列出的同名字体。PDF 内嵌字形供印刷。
5. 将 replay.py 单独带走，保留原输入四件和依赖，用 `python3 -B replay.py --input /input --output fresh-out` 重绘。核对输入摘要、统计和逐行表。换字体、渲染器或依赖版本时应重查版面。

只共享脚本和自造示例。正式数据、含原 ID 的表格和图注按数据许可管理。


## 密集点如何处理

在同一组轴限和字号下，保留几何评分达到最高值九成的可行版面。逐一投影不同坐标，用 3 pt 距离比较相碰对数，优先选择相碰较少者。全图统一点径，初始值按总体样本量和面板面积计算，限在 1.8 到 3.4 pt。若距离不足一个点径的不同坐标对数超过各面板坐标总数的 8%，每次再减 0.2 pt，减到 2.2 pt 就停止，初始更小时保持原值。这些是排版经验值。图注对靠近其他读数的正十字和斜叉另列清单，便于读者核对。审核 audit.json 中的点径、相碰和最终页面，无法分开时按原始字段查表，禁止把近邻合并。工单指定点径时不能使用这套规则。

## 如何判断能否直接交

示意输出为 result.json 中的 svg、pdf、png、statistics、trace、caption、replay 和 audit 相对路径。本例两组各 3 对，组内 r 均为 −1，合并为正，去掉组平均后为负。可交换 x 和 y 后重画，相关方向应不变，点位映射应改变。若工单另列字段、文件名或嵌套结构，先按约定适配，再依原合同复查每一项。入口只核对扁平字段清单和部分直接冲突。任务中要求原尺寸固定点径、组间推断或时间趋势时改用相应工作流。

## 委托只给 SQLite 与文字说明

核准两列含义、线性范围、单位、组序、完整缺失码、画幅和分面授权。在没有 dictionary.json 时，可按上例在工作目录单独写 map.json。先按原件填写字段，保留真实依据。不要覆盖或临时移走已有字典。下列步骤只适合已核准的映射。

~~~python
import hashlib, json
from pathlib import Path
p = Path("map.json")
doc = json.loads(p.read_text())
root = Path("/input")
def digest(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()
assert doc["allow_facets"] is True
doc["source_sha256"] = digest(root / doc["file"])
doc["task_sha256"] = digest(root / "task.md")
p.write_text(json.dumps(doc, ensure_ascii=False, indent=2))
~~~

以 python3 -B /skills/weekly-skill/pairs.py --plan map.json 执行。数据库主键或分类为 SQLite 整数时，显式指定相应 key_type 或 group_type 为 integer。分组顺序 levels 用完整的十进制字符串。字段默认 text，不把文字主键转为数，混合类型须先澄清。清单存在时须以相对路径列出数据库。复算时将 approved-map.json 和 replay.py 放在一起，在重放命令末尾加 --plan approved-map.json。摘要只校验文件内容，解释、依据和授权仍须与原件逐项复核。

同一位置的所有组名与原始编号可在 statistics.json 的 coincident_coordinates 逐项查询，横纵值为精确分数。接近但未完全重合的不同坐标在 audit.json 计数，靠近重复中心时图注另列坐标及实际重数，不能由点面积反推样本量。图件要求英文图注、可按密度选点和允许同轴范围小图。固定点径、禁止分面、非线性坐标、多个关联表或缺少明确量纲时不套用此入口。
