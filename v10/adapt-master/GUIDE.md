# 操作和复核

## 准备输入

保持 case.json 中的 case_id 和 output_contract。material.json 的 primary 为主要文档，data 为 CSV。实际文件填输入根目录内的相对路径。先核原文、说明与清单中的散列，再看模板。使用 python3 -B "$S/deck.py" 模板路径 显示母版与占位符，带第二个新目录参数可导出有样页的模板。零页模板查看库存。需兼容的 PPTX 和合法字号由用户提供。

### 已有演示稿

~~~json
{"mode":"adapt","starting":"source.pptx","template":"theme.pptx","master":0,"layouts":["Cover","Finding","Limit"],"count":3,"seconds":90,"durations":[15,50,25],"replace_samples":false,"page_numbers":true,"footer":"Seminar","title_steps":[32,28,24],"body_steps":[22,20,18],"table_steps":[18,16]}
~~~

默认 starting、template 分别为 artifacts/starting-deck.pptx 和 artifacts/target-template.pptx。master 从 0 计，layouts 按页给精确名称，也可用 allowed_layouts 限定候选。品牌可见文本用 brand。title_ids 是无唯一标题时按页确认的原对象 ID。若工单有 replace_samples 或 replace_template_demo，须为布尔 true 且任务许可才可替换样页。两键都缺时的有限支持见下文。若文本另有冻结要求，先停在副本核清。缺时长保留未知，仅总时长存在时均分并标为待核。字号以磅为单位，只允许给定的降序阶梯，标题、正文和表格的阶梯下限为 22、18、14，未指定时沿用模板或原表并复核。

### 论文组稿

先运行 python3 -B "$S/article.py" 论文路径，逐页对读原件与输出。PDF 以物理页和文本块编号，UTF-8 的 txt、md 以换页符分隔页、非空行分块。页号与块号从 1 计。检查双栏顺序、页边注、连字符、下标和上下文。每页只选一个来源页，title 为单块，body 和 notes 分别用连续块数组。角色 role 仅为计划标记。以下为字段示意，实际编号、单位和时长须查工单。

~~~json
{"mode":"article","paper":"study.pdf","template":"theme.pptx","durations":[20,40],"sections":[{"role":"question","page":1,"title":1,"body":[2,3],"notes":[4]},{"role":"results","page":3,"title":2,"body":[3],"notes":[4],"data":{"csv":"study.csv","series":"Change","unit":"mm","decimals":2}}]}
~~~

结果页可从与 material.data 一致的两列 CSV 同建可编辑簇状柱图与表。首列类别唯一，第二列名为系列名、下划线和单位，例如 Change_mm。明确展示小数位，不允许隐式舍入。核实列定义与图注、备注范围。需三个正文槽容纳图、表、说明。查看 evidence/article.json 与 selected.pptx，核对来源摘录和初稿，后者只用于试排。需要跨页综合、原图、改写或更多系列时，另做经授权的可编辑内容稿并保留逐项来源，再走换版。无法可靠选择、扫描或复杂公式不可读时停止并报告缺口。

### 非标准工单

按 task.md 的明确要求逐字段转录到工作区 JSON，另加 _basis 保存各字段对应的原文片段。例如任务有“Use draft.pptx with theme.pptx.”且仅缺两个路径时可使用下列补充。

~~~json
{"starting":"draft.pptx","template":"theme.pptx","_basis":{"starting":"Use draft.pptx","template":"with theme.pptx."}}
~~~

~~~sh
python3 -B "$S/migrate.py" --order /app/work/extra.json --output /app/work/trial
~~~

转录可补 mode、paper、sections、普通路径、版式、字号、品牌、页脚、时长和计数等已核字段。不能覆盖同名值、删样页或补授改图权限。程序只核原句存在，需人工对照 effective-order.json、transcription.json、原任务和异名限制，此路径保留 partial。没有明确依据就不要填写。

## 数据和引文

- 先按原图渲染。默认保持轴限、标签位置和所有数据。移动类别刻度要求 allow_label_reflow 为布尔 true，向外扩固定数值轴另需 allow_axis_expansion 为布尔 true。task.md 和原工单 instruction 都要明确同意对应事项且无相反条款。支持独立短句如“允许移动类别标签。”“允许向外扩展数值轴范围。”或 “You may move category tick labels.” 与 “You may expand the value axis.”。识别句式有限，复杂限定须先人工对照，不能重写任务换取许可。冲突、未知锁、非布尔值和不明确的请求保留原图待核。未越界且有余量时不主动改轴。
- 可分析单一簇状纵柱图、明确类别与数值标签。边界不足轴跨度 7% 标为风险。试排只能向外扩或移类别刻度，以新导出和原图逐项比对。新增冲突、无改善或试排异常时撤回。查 chart-decision.json、baseline-visual.json、chart-trial 和 visual.json。标签遮挡、负值、反向轴与题注要实看。其他图型、零值、复杂格式和渐变背景需人工复核。
- 迁移按宽表首列类别及后续系列顺序核 CSV，系列名后可带下划线和单位。保留整本嵌入 XLSX。图表读数支持常量和同一工作簿中一个数字单元格乘除正数的简单公式。检查依赖、缓存、表格、图表序列及隐藏表。复杂公式、外链或缓存冲突不得改写值来通过检查。
- 讲稿末尾标注 [paper.pdf p. 2]，引用精确文件名和物理页。标题、正文和讲稿各自按整块匹配，保留符号、分母、大小写、否定和引文后文字。空白归一和两种负号等价。text_evidence 的 literal 只代表该对象的原文位置，all_text_located 汇总全页文字，均不证明科学解释成立。图号、对象、方向、量纲、因果与人群另核。转述、漏项、多重引文会保守报疑。将 citation-review.json 复制到工作区，按序填入完整原块 quote 和说明判断及局限的 assessment，重跑加 --citations /app/work/checked.json。人工记录只追加，不能洗掉未核状态。

## 渲染、失败与恢复

每页最多十个内容对象。采用真实模板版式和槽位，保留常规文本、显式上下标、矩形图片、原生矩形表、分类图和备注。普通直设字体改继承主题。复杂强调、合并表格、分组、特殊裁剪、公式对象、动画、原母版独有说明或自定义放映应先检查。没有可无损迁移的路径时保留源件和定位。

- 看 evidence/options.json、round-*/plan.json 及 issues.json。容量不足最多试五轮。不得擅自缩字、删内容或重叠。手动排查可从副本修改真实 master、layout、layout_name 和 slots，槽号为占位符 idx，from 为原形状 ID。运行 python3 -B "$S/slots.py" theme.pptx plan.json revised.pptx，再运行 python3 -B "$S/deck.py" revised.pptx review。手调稿需另核合同、逐页映射、工作簿和导出配对。
- 在 evidence/legibility.json 查每页主题拉丁字体、实际 PDF 字体、缺席字体和颜色。缺席可能源于回退或未使用，CJK 需实看字形。未获授权不改字体和主题。按字框内众数背景和实际字色估算对比度。正文目标 4.5，大字 18 磅起或粗体 14 磅起目标 3。继承的动态页码在 3 到 4.5 之间单列建议，原工单 strict_contrast 为 true 则也标 partial。混合背景与不可辨识内容须复看。
- 查 proof/review.json、render-comparison.json、migration.json 和 pair.json。LibreOffice 独立配置导出 PDF，PyMuPDF 按 1.3 倍栅格化，重导逐页对文本及像素。检查脚注、主题、品牌、字号、页码、堆叠和负号。复开副本试改文字、表格与图表再保存。无 Office 或字体时保存失败证据，换到已具备条件的环境后从原件重跑，不能把旧预览冒充本次导出。
- 严重失败保留非零退出、evidence/failure.json、可得的来源清单与未核准草稿。确认缺失材料、修正有据的转录或取得允许的版式后在空目录重跑。根字段默认 case_id、status、editable_source、export_artifact、content_map、compliance_checks、exceptions。contract.py check 核顶层字段与实际路径，嵌套约束、文件名和摘要仍需按本次合同逐一查验。版本变化后先重跑 selfcheck 与最小示例。

## 核对数值轴

阅读 evidence/original-visual.json、baseline-visual.json 和 visual.json 的 charts[].value_axis。ticks.py 记录真实数值轴格式、轴标题、方向、步长、PDF 中独立刻度的文字和包围框。按原轴方向排列，再比对固定刻度和未截断的柱长比例。自动轴另查等距、零点和柱高。标题明确为百分比时，实际带 % 的刻度和点标签按显示数除以 100 与底表小数比；保留物理单位图的百分号冲突。会计括号按负号读。发现漏号、单位不符、数量级变化、隐藏、复杂显示单位、多轴、数学对数轴或可靠几何不足时保留原图待核，不用改数、改格式或调轴来掩盖问题。只支持能分离刻度列的常规柱图。无百分比单位说明、复杂本地化数字、全同高度、极小值和非零基线需要人工确认。

## 授权的页码与例外

试排是整册操作。任务或原工单说明出现页码、特定图、局部范围、另句条件或排除项时，不把全局开关当作逐图许可。程序在拆句前检查两段原文和结构化范围字段。遇无法绑定的范围时停用本册扩轴与类别标签移动，保留原始图表和 partial，在 evidence/chart-decision.json 的 permissions.unresolved_scope 查看来源。先按页号、版式、图名和原生对象 ID 核实授权；不能借转录删除限定。此策略可能使无关页码也触发人工复核，不能替代完整工单阅读。

## 嵌套限制和内容保护

只有工单顶层的两个布尔许可与两段明确授权同时满足，才能分别试排相应动作。约束记录还会递归查看字典和列表。例如 constraints.permitted_slides、allowed_figures、列表内的锁定或未知规则都会停试排，原因可在 chart-decision.json 的 permissions.unresolved_scope 或 texts 查到。不能把嵌套许可当作额外授权。明确表示保留纯文字、工作簿、公式或数值的要求不等于锁定布局；若保护清单还含布局、轴、位置或未识别的限制，应保留原图待核。仅支持已知的中英文句式和字段，未识别的组合仍须人工核实。

## 页码与不拆分的量值

工单的 page_numbers 须设为布尔真。程序从每页实际版式取原生 slidenum。模板明确禁用、含混合文字或错误字段时，按错误所指的页面和版式核对原件。仅当版式页码槽完全空白、位置有效，且用户明确授权时，才可沿该版式所属母版取唯一动态字段。支持限定句式，例如“当版式的页码占位符为空时，允许继承所属母版的唯一动态页码字段。”或“When the layout has an empty number slot, use the only number field from the master.”。若工单另有 instruction，须在其中核到相同原句。先人工核实全篇，脚本无法识别任意指代、附加条件或语义冲突。不得代用户添加上述句子。若仅特定页获准，支持带实际页号和精确版式名的限定句式，例如“第 2 页的“数据”版式若页码槽完全为空，允许从所属母版继承唯一动态页码字段。”。同名版式的其他页不会得到许可。其他局部约束请暂停，核实范围。检查 evidence/page-fields.json 及 content_map 中的 page_number，对照字段来源、原句、槽位和导出结果。可在副本插入一页再用演示软件复导，检查后续页码是否随页序变化。

原文量值跨行时优先保留字号及数据。可选 body_inset_limit_pt 为 1 到 96 之间的整数。仅当原始英文任务与 instruction 全文相同、没有其他版面限制，且最后单独一行明确写有对应数值的许可，才启用有限右内边距试排。例如用户原句为“For split measurements only, allow up to 12 pt extra right inset in body placeholders.”时上限取 12。没有许可就省略此键。实际改动还受槽宽限制，复导后检查文字、换行和溢出。脚本不保证所有量纲或复杂排版均可识别。

内边距仅接受整册许可。页码按页传递授权。请先核对是否有限页、否决、嵌套规则及额外工单字段。脚本对不在支持清单内的字段保守停用，复杂许可须人工核实。原稿文字框中已有活动字段（含页码）、计算公式、链接、动画、带内容的插图备注等不能无损转写时，保留原件并报告。上述页码继承针对目标模板。低值标签经复导确认净距充足时保留轴界，可在 resolved_clearance 复核。

自动继承空槽与调整内边距限于精简的 adapt 工单。支持路径、模式、页数、时长、母版编号、版式列表、标题 ID、字号阶梯、品牌页脚、页码开关、样页替换、严格对比、任务全文及内边距上限。含额外规则、文章选段或自定义审批的工单请人工复核。背景抽样不足时再检查 PDF 绘制顺序和三倍分辨率的白色占比。颜色、透明度、遮挡或净距不确定时保留疑问。

## 版式和证据核验

- 原模板始终只读。替换样页的权限、证据和使用方式见后文。程序不会单凭截取的任务原句替换样页。
- 模板已有普通母版文本框显示指定页脚和独立动态页码时，沿用既有对象，页码来源标记为 visible-master。对照每页原位置的实印值。遇重复域、关闭显示、失效域或普通固定数字不能判为合格。原稿行内不透明 sRGB 字色随文字保留，主题仍控制继承的字体和主题色。需强制改色或低对比时人工审批。透明、渐变、符号字体或行内链接应先处理。
- 对带单一 PDF 引文的迁版页，按系列与类别名称查同一物理页上的数值矩阵。每行须包含一个唯一标签及完整的标量序列，表头和行名允许重排。标题或讲稿用 [文件名.pdf p. 2]，同名文献须先排除歧义。矩阵正确不代表讲稿、单位或结论正确。字面一致的含单位图题可作轴题缺失时的辅助证据，复查坐标含义。重复表、图像、嵌套表头、脚注混排、数值文本缺失或多重引文需人工处理。坐标按 PyMuPDF 未旋转页面、左上原点、单位磅，pdf_cell 从表头及首列按 1 起计，图表 address 指工作簿，表格地址按 R 行 C 列标注。
- 交付文件按 output_contract 中 editable_source、export_artifact 两项的 value 定位，可含子目录。保留 result.json、proof 和 evidence。缺稿时检查 evidence/failure.json，换未用目录修正工单或选用已授权版式，重做全册。运行 selfcheck.py 同时执行 verify_examples.py 的自造小例。

## 样页复核

仅限整册迁版。若任务含实页、保留条款、授权冲突或无法确定样页范围，停止操作并说明。原始工单的开关是 false 时不得覆盖。任务和工单明确允许且开关为 true 时直接按标准方式执行。

模板有样页且两项开关均缺失时，先用 python3 -B "$S/migrate.py" --output /app/work/inspection 试排。打开该目录 evidence/template/ 下的预览，逐页对照原始模板、工单全文、原任务授权和 evidence/template-pages.json。只有当全部页面确认是允许替换的示意页，且授权适用于全册时，才能把该清单复制至 /app/work/review.json。保留原来的 pages、task_sha256、template_sha256，再写入以下两项。

- quote 为任务原文中明确肯定的替换命令，不含结尾标点。例如“替换模板示意页”或“Replace all sample slides”。不得改写、代拟或摘取否定句的一部分。
- reviewed_all_as_samples 仅在逐页和全文核实后写为布尔 true。不得预填、批量代签或把“模板有页”当成许可。

原文与工单 instruction 须一致。仅支持 samples.py 中的正面指令句式及精简工单。授权范围由执行者核准，程序只复核结构、来源、样页清单、两份摘要和部分冲突词。没有明确许可、无法审阅或不支持时保留原件，说明受阻页。通过时在空目录使用 python3 -B "$S/migrate.py" --samples /app/work/review.json，再核合同和成品，状态仍为 partial。保留 evidence/template-permission.json 供复查。不要把原始诊断文件夹当作终稿。

## 读数、图号和量纲

同一图内的各系列必须共用相同顺序的类别。引用页的行列允许调序。以工作簿、图表缓存、纸本读数和原生地址逐格复查，data_match 不覆盖图题、单位和讲稿判断。另查 Figure、Fig. 或图号与本页备注、来源页唯一图题。多子图、多个图号和复杂量纲不能由此推断。无轴题时即使读数相合也提示人工复核，特别检查图题和表头中的单位。普通非簇状柱形图保留原图及工作簿，另看折线、图例、数据点和刻度的实际渲染。
