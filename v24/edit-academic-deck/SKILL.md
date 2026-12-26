---
name: edit-academic-deck
description: 从论文、提纲或研究记录按真实母版生成可编辑 PPTX 和讲稿，逐页追溯主张、原图和表格，也可在原稿中局部更正文字、表格、图和嵌入工作簿，复核 PDF 与版本差异。
---

# 把证据编成一场报告

先读 /input/case.json、task.md、material.json、artifacts/slide-workorder.json 和真实源件。确认受众、语言、时间、页数、页序、锁定内容、可改对象、交付文件名和导出次数。材料只提供事实。保留原件，每轮另存。只读核查不写演示稿。冲突或权限不明先报告，不能删掉限制重试。下列制稿命令要求允许工作副本、渲染和多次导出，编辑还会导出原稿作比较。

使用预装 Python 3.11、python-pptx 1.0.2、openpyxl 3、lxml、PyMuPDF 1.26 和 LibreOffice。无网络依赖。先看实际合同和版式。

~~~sh
cd /app/work
export S=/skills/weekly-skill
python "$S/contract.py"
~~~

produce.py 读取工单的 mode、instruction、count、seconds、durations、template 和可选 layouts、brand。路径相对输入根目录，模板为真实 PPTX。以下入口择一，用新输出目录。工单字段或材料结构不同，先读清要求，按下文底层工具逐项适配。无权自行补写工单或扩大许可。

## 新建报告，尤其是长文和指定页数

用 mode=create，material.json 的 primary 为带正文的 PDF 或 UTF-8 文本、Markdown。data 仅在需要从 CSV 制作原生图表时必填。模板有样页须原工单明确 replace_template_demo 为 true。生成索引和空白逐页计划。

~~~sh
python "$S/outline.py" /input --starter talk.json > index.txt
~~~

index.txt 列出真实版式、占位符 idx、类型、点坐标以及正文物理页和行号。先在原件核实阅读顺序。按受众取舍信息，再填 talk.json 的 slides 数组。保留 inputs 中各文件摘要。工单指定版式时逐页匹配。每页写一个能独立讲清的主张，给出一到四条短要点，口述 notes 补上理由和过渡。问题页说明未知之处，方法页交代样本与对照，结果页给比较方向、条件、数值与单位，结尾说明证据能支持到哪里。顺序、角色和篇幅以当前任务为准。

示例输入为一页局限，20 秒。brief.md 的正文为 “The pilot used one site. It cannot establish transfer to other sites.”。使用名为 Title and Content、正文 idx 为 1 的版式。示例 slides 数组中唯一一项如下。

~~~json
{"layout":"Title and Content","role":"limits","claim":"Transfer to other sites remains open","body":1,"points":["The pilot covered one site."],"notes":"Testing at additional sites would address this uncertainty.","refs":[[1,"The pilot used one site. It cannot establish transfer to other sites."]],"uncertainty":"Single-site pilot."}
~~~

- refs 每项是物理页码和该页唯一逐字片段，可跨行，原标点、符号、条件和限定词要齐。文本按换页符分页。讲稿和改写也要有依据。数字检查只能发现部分错误，仍须核对对象、方向、分母、精度和单位。
- body 指正文占位符 idx。标题使用唯一原生标题槽。可加 `"chart":5` 或 `"table":5` 填入另一个符合类型的 idx。取 data 整份矩形 CSV，含表头 3–9 行、2–4 列，首列为类别。图是簇状柱形图，各系列标题须以相同的括号单位结束，如 Bare (mV)，数据用相同小数位的普通十进制。每次口述或写出读数都带单位。只在数据确为本页直接依据、且允许重绘时使用。统计汇总、误差线和复杂精度另核。
- 只能引用原图时可加 `"figure":[5,2,[48,96,510,385]]`，依次为图片或内容槽 idx、未旋转 PDF 的物理页、从左上起算的左上和右下点坐标。refs 同时引该页图注。检查图例、轴、标尺及图注完整，保留图片属性，不能宣称数据可编辑。
- 正文和视觉对象各占不同槽位。跨栏错读、扫描件、同名版式、缺槽、文本溢出或表格过密需改选材料、压缩叙述或单独适配，不修改母版或擅增页数。

~~~sh
python "$S/produce.py" --plan talk.json
python "$S/contract.py" check
~~~

示例输出为可编辑的单页局限、讲稿、PDF 与预览。content_map 第 1 页记录主张、20 秒和 brief.md 第 1 页第 1 行。evidence/anchors.json 列原句与行区间，outline.json 保留选材与口述，bindings.json 列图表真实工作表范围。对照 evidence/page-diff.json 与 proof/review.json 检查字体、模板链、越界、遗漏和渲染差异。

## 现成短文或原稿

以下情况可直接运行 `python "$S/produce.py"`，或 `python "$S/produce.py" 输入目录 新输出目录`。先在 /app/work 试排，成品只保留核准版本。

- create 快速入口适合明确要求方法、结果、局限的三页稿。PDF 有独立小节标题，每节 2–5 行完整短句，表格唯一且逐行对应 CSV，标题含单位，结果段每个测量值均标单位。其他新稿优先使用逐页计划。
- edit 用 starting 原稿，edit_pages 为可改页，frozen 为锁页。protected_shapes 或 authorized_shapes 约束所有编辑页的形状 ID，空白名单禁止改形状。备注属于独立对象，设置白名单时还需另有 allow_notes 为 true，protect_notes 优先。普通文本、单元格或讲稿替换可用工单中的 changes，附原稿 source_sha256 和每条 evidence 的 file、从 1 起算的 line、逐字 quote 与目标文本。工单必须有明示动作。
- 自动勘误限单页、单条仪器勘误，需肯定句明确授权全部六项，如 “Update title, table, chart with embedded source, caption and notes.”。工单还须指定可改页。errata 或 edit 模式下的 primary 指向 CSV，字段 log,series,setting,old,new,unit,authority。核实 signed correction 的签发依据、分类图、两列表、工况和单位。mixed 另需明确追加一页局限，并提供同短文入口的 PDF 与 CSV。工单包含限定条件、否定句或陌生字段时可能保守停止。脚本无法鉴别签发人或理解任意自由文本，获准范围始终由原任务决定。

## 单独改一处跨格式的文字

工单允许局部改字、正文数字不与图表或讲稿联动时，可走此路。先用 `python "$S/run.py" --list original.pptx` 核对页内 ID 和原文。逐项核授权，填全冻结页、依据和原因。示例按原始放映顺序从 1 计页，含隐藏页。

~~~json
{"deck":"original.pptx","locked":[2],"edits":[{"slide":1,"id":3,"old":"12.0 m","new":"12.4 m","source":"更正表第 2 行","reason":"按复测长度更新"}]}
~~~

`python "$S/run.py" spec.json trial` 以清单所在目录为基准，写到空目录的 deck.pptx 和 changes.json。仅处理未锁文字的独立普通文本框，同段连续原文唯一匹配，按序改，失败时核查清单。引用完整量值，带符号、指数和单位。未变字符保留原格式段，增删后要复看新字样式、间距和溢出。对照未改页、备注和对象，按下文导出核验。若同一事实多处出现，先列联动清单，不用全局替换。

## 多轮局部编辑

先用 `python "$S/deck.py" original.pptx > inventory.json` 查页、对象、原文运行段、讲稿和图表。仅在原任务已逐项授权时用底层 patch.py，它只按清单施工，不读取工单授权。每次绑定上版 source_sha256，列全与同一事实关联的标题、图表、底表、图注、讲稿，注明应保留的同值。

两页原稿示意，第二页冻结，第一页三个对象应同步更新。将清单写入 edits.json，替换为真实 ID、位置和原值。

~~~json
{"count":2,"frozen":[2],"changes":[
 {"page":1,"shape":2,"paragraph":0,"before":"17 mm","after":"21 mm"},
 {"page":1,"shape":3,"kind":"chart","series":0,"point":1,"sheet":"Sheet1","cell":"B3","before":17,"after":21},
 {"page":1,"kind":"notes","paragraph":0,"before":"Report 17 mm","after":"Report 21 mm"}]}
~~~

~~~sh
python "$S/patch.py" original.pptx edits.json round1.pptx > changes.json
python "$S/deck.py" round1.pptx proof1
python "$S/deck.py" pair round1.pptx proof1/round1.pdf
~~~

页码从 1 开始，paragraph、run、start 字符位置、series、point、表格行列从 0 开始。表格加 `"kind":"cell","cell":[1,0]`。跨运行段按所在段长分配，新增部分放在末段，重看上下标与超链接。重复片段指定 start，一段多处修改分轮处理。跨页同一事实用相同 fact 字符串标记，独立事实分开。opc.py 仅支持连续数值范围，复读缓存和内嵌格。共享部件、自定义标签、公式、外链、图片内文字另行核实。授权调序才用 order 指定输出对应的原页排列，frozen 保护内容，锁定位置另核。回退直接取上一版和配对导出。

## 交付前

在 /app/output 保留实际 presentation.pptx、presentation.pdf、逐页 PNG 和 result.json。produce.py 已做同环境复导对比，手工编辑也要配对同版源件和 PDF。打开每页预览检查标题断行、图文遮挡、标签精度、页脚和字体替代，并复读讲稿、原生表和内嵌工作簿。核实每个改动、原稿锁页、来源位置、时间和不确定性。

按 case_id 及真实 output_contract 逐项填写，保留字段类型、嵌套、路径和文件名。默认结果还含 status、editable_source、export_artifact、content_map、compliance_checks 和 exceptions。用 `python "$S/contract.py" check` 核根字段和路径，仍需逐项核内容。阻断时非零退出，检查 exceptions 和错误输出，区分材料缺失、证据不确定、限制冲突与软件失败。无法完整交付时如实记录 partial，不伪造附件。单次导出限制、禁止复印或只读请求不得运行默认制稿流程。
