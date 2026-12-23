# 单张原表到可重画的图

已有 task.md、case.json、一份 UTF-8 字典及一份原表，任务要求单张线性图，且可按下列规则完整履约时使用。由执行者对照原文、字段和值域，确认一行代表什么，主键和计数单位是否相同，单位出自哪项材料。SQLite 先用 source.py 查表结构，再核查具体行、字段类型、主键和单位。各参数按真实材料填写，禁止预填结果。

在 /app/work 新建 spec.json。读完整个工单，为当前任务核准图层、变量、统计口径、轴限和显示顺序后，执行 sha256sum /input/task.md。下方例子需要补入三个顶层字段。case_id 与 case.json 原值、原类型一致。task_sha256 是该命令首列 64 位摘要。dictionary_sha256 对字典原文件同样计算。换题时请重建映射。禁止仅刷新摘要继续使用旧方案。脚本核对文件身份，选图仍由执行者负责。

在现场按工单选择下方一种映射。运行 `python3 -B /skills/weekly-skill/make.py --map /app/work/spec.json`，原件只读。默认 /app/output 必须为空，也可用 --out 指定新目录。先读 result.json 中的 status、issues 和每个成品，再按图注和任务逐条复核。

- 输入支持 UTF-8 CSV、TSV、有表头的普通 XLSX 工作表（另写 sheet）、静态 SQLite 物理表（另写 table）。1–5000 行，不筛选。表头唯一，编号非空、唯一、类型一致。仅在原件明确以记录位置为标识时可为平面文件指定 id 为 @line，指含表头物理起始行或工作表行。SQLite 必须有真实编号列。公式、复杂表头、合并单元格、混合类型、连接查询、换算和多文件先另行处理。
- 必须核准 missing，空列表表示无缺失码。分类和散点遇缺值或约定缺测码会停下。组别与同类型缺测码相同也会停止，避免把缺测当正常分组。若码只对部分列适用，先按原件区分字段，另行适配。此入口日程图在转入绘图表前按原始类型和值判缺测。文本 "0"、整数 0 和实数 0.0 不同。CSV、TSV 按原文本读取，SQLite 和工作簿按读取类型判定。SQL NULL 或空单元格须明确列入 null 才能留空。原始类型与来源回查 original.json，缺测位置见 qa.json。另有单位列时分类或时间要在 columns 加入 unit 原列名。散点限两轴各有固定单位且无待核单位列。
- 输出合同限字段名列表。固定字段 case_id、status、sources、uncertainty、change_log，另有 figure、print_file、vector、trace、statistics、caption、qa、script、mapping、provenance。对照实际含义和类型。其他合同、推断、附加面板和单独要求的分析另行适配，保留原任务。

表中如有独立唯一的来源序号，顶层添加 row_ref，填原列名。不要把查询结果顺序当原始行号。普通 SQLite 表尽可能保留物理 rowid 以复查该份原件。重建数据库后不得依赖旧的物理行号。

## 按件数比较组成

一个编号只属于一类，每行独立计一件。适用全表计数，无筛选和加权，2 至 10 个非空类别，按指定顺序列出显示文本。分母是全体编号数，百分比保留一位，原始数据的测量值不参与。对照柱顶标注和 statistics.json。缺组、身份冲突或需要按人去重时先核实。
~~~json
{"kind":"composition","source":"records.db","table":"lot","dictionary":"说明.md","id":"登记号","row_ref":"原表序号","columns":{"group":"类别"},"plan":{"group_label":"类别","order":["甲","乙","丙"],"ylabel":"样品数（件）","width_mm":130,"height_mm":95,"missing":[]}}
~~~

## 保持原位的分组相关

同一样本的两项连续测量，各有固定单位且无单位列。限英文图例和描述相关表，2 至 4 组，明确两轴范围、允许重叠、线性轴、标记 3.4 pt，宽度至少 142 mm。All 留给总体。颜色和点形区分组，右侧按绘制顺序标组别与 Pearson r。组内少于三个样本或任一列为常量时列 NA 并在统计表写原因。不得改为按组平均后求相关。
~~~json
{"kind":"association","source":"specimens.csv","dictionary":"notes.md","id":"tag","columns":{"group":"region","x":"height","y":"mass"},"plan":{"group_label":"Site","order":["East","West"],"x":{"label":"Height","unit":"cm","limits":[0,180]},"y":{"label":"Mass","unit":"g","limits":[0,120]},"spacing":"report-overlap","width_mm":175,"height_mm":115,"missing":[]}}
~~~

两类均使用本页顶部的 make.py 命令。marks.csv 中 record 对应 original.json 序号，svg 标明柱或点组，index 从 1 起。坐标以页面左上角为原点，单位 pt。same 列出同位编号，overlap 列出中心距不足 3.4 pt 的其他异位编号，仅作密集预警，不代表不同形状的轮廓一定相交。检查原色和灰度图，近邻会遮挡，不可凭肉眼清点。不合规格时另行设计。

若同一坐标对应不同组，原位旁会并列组名，括号内为该组在此位置的重复数。无法为每处安排明确标注时停止。仅限允许直接标注的工单，成图仍需检查点与组别关系。

## 分类内读数比较

如同一对象有多期读数，先核实工单允许逐期描述。将 columns.period 设为原表中的期次列，组内每期唯一，期次必须有效，缺测码同时核对期次。须在 plan.period_rule 明示核准条件。字典规定公历年范围时填两个整数，如 [2003,2019]，原值须为四位年份，允许断年。仅当工单无范围约束且按原标识计数时填写 "label"。其他日程限制在工作区另作逐条核查，未核准不可套用。统计限 sd，保留逐期对应关系。无加权，不能把同一对象的多次观察当独立个体。

类别内水平避让，保留同值点。组序用显示文本。dispersion 选 sd 表示均值上下各一倍样本标准差，选 se 表示均值上下各一倍标准误。单例没有区间。se 先核对独立性。spacing 选 separated 要求直径 3.4 pt、净距至少 2 pt，仅支持 sd。明确允许遮叠且需报告时才选 report-overlap。不可用区间重叠代替组间检验。
~~~json
{"kind":"category","source":"observations.tsv","dictionary":"字段.md","id":"样本号","columns":{"group":"条件","value":"读数","unit":"单位"},"plan":{"order":["对照","处理"],"xlabel":"条件","label":"响应","unit":"mV","width_mm":150,"max_height_mm":170,"dispersion":"se","spacing":"report-overlap","missing":[]}}
~~~

## 两项连续测量的共同分布

同一观测的两项读数，用两轴位置保留数值间距。原位画同色散点，不拟合、不分层、不避让。仅用于允许重叠和描述相关的任务。x、y 各可指定 limits 为两端值，否则按范围自动留白。少于三个样本或常量列不给相关系数。
~~~json
{"kind":"scatter","source":"readings.db","table":"标本","dictionary":"字段.md","id":"编号","columns":{"x":"长度","y":"质量"},"plan":{"x":{"label":"长度","unit":"mm"},"y":{"label":"质量","unit":"g"},"width_mm":135,"height_mm":100,"spacing":"report-overlap","missing":[]}}
~~~

## 预定日程的宽表

对有明确连续性和计划区间的 1–3 个系列按原列名填写 series。grain 为 year、day 或固定七日 week。首尾计入，写 YYYY 或 YYYY-MM-DD。原日期为 YYYYMMDD 时另在 plan 设置 date_format 为 YYYYMMDD。重复时间、错位周次及超出计划须查原件。周轴以起始日为基准。日程图的 height_mm 填版心高度上限。此入口按整像素向下取高，输出后核对 PNG、PDF 和 SVG 实际高度，见 qa.json 中的 height_mm。工单若要求精确固定高度，须先确认允许的取整误差。仅连接同系列相邻两期实测。首末读数不代表全段趋势。
~~~json
{"kind":"calendar","source":"台站.xlsx","sheet":"样本","dictionary":"数据说明.md","id":"记录","columns":{},"plan":{"time":"日期","grain":"week","start":"2023-01-02","end":"2023-01-30","series":["甲","乙"],"unit":"mm","ylabel":"降水量","missing":["ND"],"width_mm":160,"height_mm":100}}
~~~

## 验收与重画

1. 以 original.json 的 roles 和 rows 核实原始列、值、编号与原行或表键。再用 trace 定位图元。按原 JSON 类型核验编号。用文本方式查看 CSV，避免表格软件改写数字。分类统计另核样本数、区间、重叠对数和版心。散点表坐标从左上起，单位 pt。时间表中 source_line 减一对应 original.json 的 record，缺行没有源编号。
2. 读 caption 和 qa，实际打开 PNG、PDF、SVG。核对印刷尺寸、字形、灰度区分、坐标、近邻点、组序、断线和图注。核准正文中另需回复的观察、例外与限制，错误时保留诊断，不覆盖成品。
3. 在另一工作目录保留整个 redraw 文件夹，用原始附件和空目标目录执行 `python3 -B redraw/make.py --input /input --out /app/output`。不需要原 Skill 或额外转换表。输入或映射摘要变化时先停止并重新核准。摘要只能识别意外变化，不能证明签发身份。采用固定输出日期以便重放。
4. 依赖 Python 3.11、NumPy、SciPy、Matplotlib、PyMuPDF、Pillow、fontTools 和本地字体，XLSX 另需 openpyxl。用 qa.json 的 packages 核对版本。跨环境字体和输出字节可能不同。
