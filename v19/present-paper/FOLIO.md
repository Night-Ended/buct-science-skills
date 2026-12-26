# 填写整篇简报

inspect 自动填原件摘要，保留三串摘要，按工单填 credit、可选 layout 真实版式名及各页。每页可覆盖 layout。默认使用第一个单标题、单正文或内容槽的版式。正文和标题仍是占位符，正文在页面内自适应改位置来分配图文区。只在允许重排的新建稿使用。深色母版、固定正文几何、要求另外的排版策略请手工处理。accent 为可选的六位十六进制深色。模板主体与页脚不能遮挡标题、正文或底部引文，必须看预览。

## 最小示意

以下演示如何填写，所有措辞、块号和矩形仅示意。须换成当前 PDF 证据、实际时间和所给版式。若一份简短工单只要求一页，填入 credit 和下面的一项 slides。完整工单须按页数补全主线。

~~~json
{"title":"Which configuration should we retest?","sec":35,
 "claims":[["3.2","The comparison keeps the input constant."]],
 "refs":["3.1","3.3"],"scope":"Applies only to the repeated measurements reported here.",
 "notes":"The investigators changed the configuration while holding the input fixed. That lets us compare these runs. A separate field test would be needed to make a wider recommendation."}
~~~

按 SKILL.md 两条构建和检查命令操作。示意输出为 result.json 中 status、content_map 数组、compliance_checks 与 exceptions。每页保留 claim、statements、anchors、sources、notes、seconds、uncertainty、changes、layout、slots 和 credit。anchors 含原句、物理页和矩形，正文通过 block 指定原句，讲稿按整页复核。图表按需有 figure 或 table。文件槽 editable_source 和 export_artifact 指向实际双件。若根合同有别的必需项目，请按真实合同单独补齐并重验，不能仅改状态。

## 每页最多一种图文证据

**原图**　把下例作为页内 picture。clip 是左、上、右、下，单位为 PDF 点，坐标原点在左上角。若依据 inspect 导出的整页图取点，像素坐标除以 1.3。refs 必须含邻近图注的块号。程序核图号、页码、相邻图注、保持比例并复读嵌入图摘要。图注相邻不能证明选对分图，必须核实面板、方向、坐标和图例。

~~~json
{"page":3,"label":"Figure 2, left","clip":[80,90,280,265]}
~~~

**数字**　页内 matrix 使用印刷表数据区的 area，不含标题、表头、底注。cuts 列出竖向列界 x，最左侧为条件列，其余为十进制测量值。header 按顺序写原表头中能区分列的原词。程序按列检查上方字词，行名与原始拼写取自物理页。refs 要有完整表头、数字、表注和方法说明。只选择精度一致、可比较且无合并的行。单位和范围由制作者核实。以下为示意，不是待填答案。

~~~json
{"label":"Table 2","page":3,"area":[52,190,485,260],"cuts":[215,350],
 "header":["Before","After"],"series":["Before (s)","After (s)"],
 "measure":"Time in seconds","key":"Setting","check":"down"}
~~~

同一行从第一数值列到第二列比，check 必须声明 down、up、equal 或 mixed，按实际算术方向核查。若原表另印减少量，给第三列加 validate_drop 布尔真，可逐行核实第一列减第二列。若行按未标记、带标记交替，额外填 mark 为实际标记字符。相邻两行标记外的键须完全一致，series 写两种状态，输出按原行对再按列展开。单一数值列时仅取两行，从上向下比较，可用 chart 布尔真同时生成可编辑条形图和工作簿。条形图仅支持等精度正数，纵深有限，标签须复看。行数或布局不足时应经核准缩小证据范围或拆页。

使用 {a1}、{b1} 原样保留第一对小数，依此类推。{up}、{down}、{equal}、{count} 来自展示子集。例如用 “The reading falls from {a1} to {b1} seconds.”。每组的纵横坐标、原始数字和变化量保存在 table。口述数值命中原文、标题方向和部分成对措辞只是局部检查，无法验证任意翻译、调换组名、统计推断或所有否定句。请独立核对。保留可追踪的局限，不把印刷读数说成重新分析过的原始记录。

### 大表只选局部

若选取末行子集，表题可能离 area 太远，或多级表头出现同名列。不要扩大数据区把无关行算进去。复看原页，可在 matrix 同时给 extent 和 header_area 两个坐标框，分别覆盖同一张完整表（不含题注和讨论）与印刷表头。两框同页，表头在数据区上方。保留同一列界和全部行列的 refs，人工确认跨列表头对应的指标、单位和范围。程序核验近邻表题、区间包含、文字间隙与指定列中的表头词。无法排除错组、跨栏或多表混入时停下核对。

报告数量时，{up}、{down} 和 {equal} 应与同一分句中的明确上升、下降或相等方向配对，含混时改用简单的陈述并重核原文，不沿用过时的数字槽。面积框请保留完整数据边界，即使两个选框只相差一点也可能因不包含而中止。
