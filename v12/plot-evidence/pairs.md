此页的点同色同形。若要求图上直接读出每个点的组别，按[原表入口](originals.md)选择 association。

先读任务、字典、实际字段和输出要求。仅限明确授权的线性坐标、英文标签、同样大小的点和同页的描述相关表。不能将推断、组间因果比较、分类柱图或时序趋势改成散点。未给映射时先按字典核定映射，不能凭命名猜测。
由使用者核准映射后，运行 python -B /skills/weekly-skill/relations.py。运行环境提供只读 /input、空 /app/output 和 Python 3.11、Matplotlib、NumPy。完整重放需携带 relations.py、contract.py 和 source.py，保持同一工作区布局，先复核 qa.json 的输入散列。

## 双栏图与分组读数

仅接收按字典核准、同一行一对测量、无权重的 SQLite 普通表。任务需明确两轴范围、变量和单位、分类和组序、缺失码。只做线性轴、宽 170 至 190 mm、高 115 至 130 mm、直径 3 至 4 pt、300 至 600 整数 dpi，1 至 14 组，至多 5000 行。Pearson 系数仅作描述。不能证明总体趋势在每组内成立。字段合同支持完整清单及带类型的对应字典，细节见末节。不要将本入口用于其他规格、变换、加权、因果或显著性推断。

已有 mapping.json 时，先逐项核实，再直接运行。原件没有此文件时，将手工核准的映射单独写入工作区，例如 /app/work/fields.json，执行下列命令。

~~~sh
python3 -B /skills/weekly-skill/relations.py --mapping /app/work/fields.json
~~~

此时交付的 approved.json 记录映射、任务和字典摘要、输出字段约定。保留交付目录的所有 Python 文件及配置。将原始输入挂载到 /input，另选空的 /app/output。确认脚本可信后用 python3 -B 交付目录/relations.py 重画。若工单、字典或合同变更须回到原包重新核定。即使摘要相同也要检查数据库版本、数值单位、键和语义，不能只因字段同名就复用。approved.json 仅为本地复核记录，不能证明数据真实性。任务另带 mapping.json 时不混用交付映射或命令行映射。

原始输入保持只读。列名必须存在。字典由使用者和工单逐一核准，程序不会自动理解自然语言。对照工单列出的单位和缺失码，空值、数值、文本分开匹配。可用 python source.py 文件名 先查看表。如字典要求文本编号，请在映射里填写 key_storage 为 text，要求整数则填 integer。禁止靠转成文本补救已经丢失的前导零。若未声明键类型，历史映射兼容文本或整数，请先确认这符合真实工单。映射举例

~~~json
{"file":"values.sqlite","table":"trials","source":"Lab record","title":"Time and response","key":"id","key_storage":"text","group":"cohort","group_label":"Group","levels":["A","B"],"missing":[null,"ND"],"x":{"field":"t","label":"Time","unit":"s","limits":[0,60]},"y":{"field":"mass","label":"Mass","unit":"g","limits":[0,24]},"width_mm":180,"height_mm":120,"point_pt":3.2,"dpi":300}
~~~

python -B relations.py --input 核对目录 --output 空白目标目录。依赖 Python 3.11、Matplotlib、PyMuPDF、Pillow、DejaVu Sans，qa.json 留版本和原件散列。在同样环境另用空目录和 --against 首次目录/qa.json 比对，--check 则核查已有成品。已识别的生成错误会停图并返回 2，缺件的路径字段填 null。--check 模式下发现错误返回 1，保留原件。交付目录保留三个脚本。没有原始 mapping.json 时还应保留 approved.json。用原安装包核对时，若首次用 --mapping 传入核准映射，复核时也提供同一份映射。表格中的原键和数据按文本处理。

输出重叠对超过 100000 或两个不同真实位置的点心相距不超过 0.001 pt 会停图。精度限制取决于绘图与读取工具，不能以肉眼辨认作为点数证据。工具用同一版本读回 PDF 与 SVG，每点容差分别为 0.0004 与 0.000002 pt。

用原安装包里的 relations.py --check 与原输入重新制图并逐文件复查。不要用来源不明的附件脚本代替原安装包。原环境更新后如二进制内容不同，检查字体、版本与序列化差异并重新确认，不能略过。--against 读取先前 qa.json 中的 input 和 sha256 两项，空清单无效。--check 在同一环境下对交付附件逐字节比对，元数据 qa.json 和 result.json 按解析后的对象比对。

PDF 输出按原有绘制顺序分小批写入，减少某些读图器串联相对位置时累积的舍入偏差。批次不代表数据组，不合并、不移动观测。逐点误差阈值不随行数放宽。

当合并与可估计的各组方向相反时，图注结合组内与组间贡献说明方向。qa.json 的 cross_products 使用同一批完整配对。within 为各组内去均值后的交叉乘积之和，between 将每组均值相对整体均值的两项偏差相乘，再乘该组有效 n 后求和。两者相加得到 total，即合并 Pearson 系数的分子。单位是两轴单位之积，存为精确分数。不要直接平均各组相关系数，也不得推断因果。


### 交稿前复读

先确认题型与映射，不按文件名推断列。手动核实字典中唯一 DOI 归属，标题、短来源、组名与单位必须与工单一致。标签限可印刷英文和少数常用单位符号。保留名为 Pooled 和 All rows。常见的合同字段为 case_id、status、sources、change_log、uncertainty、figure、vector、print_file、trace、caption、script、qa、statistics。命名或结构不符时，先逐条核对原合同，需要时另作适配，不能更改输入。

位置编码两项连续读数。全部点用同色实心圆，避免遮挡顺序伪装成组间差异。要区分每个点的组别时，先重新核实图型。查图注内各组方向，尤其关注舍入到 0.000 的样本。图面空间不足时仅保留整张系数表，组名和方向仍在独立英文图注中。检查横纵轴的两端数值、字体嵌入、各项点数和颜色，并把图、系数表、图注和逐行 CSV 一并交付。

标签禁止连续空格。须自行确认数据字典中唯一 DOI 与数据集的关系，工具仅转录明确标记的编号，无法审核来源真实性。检查目录只放工具交付物。PNG 仅证明预期位置有墨，遇到重叠，逐点计数以矢量文件和逐行表为准。标签宽度、刻度长度、页面高度可能阻止排版。SQL 浮点读数按读出值处理。映射中的数字若无法无损往返十进制文本会停止。

输入为单层静态文件夹，须逐项核实，不能遗漏其他说明或附表。前十二项交付字段必需，statistics 可选，未要求时保留同目录统计底稿且不向 result.json 增列。清单可用名称数组，或逐字段声明 type 的对象。附件类型为 path，元数据依次为 string 或 integer、string、object、array、array。支持布尔 required 和简单值的 enum、value 约束，文件名须与工具输出一致。见 contract.py 检查工具。文件名、数量或任务口径不同要先逐项适配。确认数据来源后再计算，运行器无法判断人工映射是否表达了完整原文。
