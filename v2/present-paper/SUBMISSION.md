# 好任务

将真实论文和模板组织为给定时长、受众与页数的学术报告，为逐页主张保留引文定位和不确定性。同一数据在摘要和图注中可能带有不同语境。逐页保留原页和文字坐标，能查出数字或条件的误写。

# 好作品

从 SKILL.md 开始，S 指向本目录。contract.py 读取工单并检查结果根字段与路径。paper.py 提取文字块，核对主张引句和时间。用模板生成可编辑页面后，deck.py 回读源件并通过 LibreOffice 和 PyMuPDF 生成 PDF 与逐页预览。

示例给单页 paper.pdf，其中首块原文为 Sample size was 12.，运行 python "$S/paper.py" paper.pdf blocks.json。若实读块号为 1.0，可用以下 plan.json 再运行 python "$S/paper.py" paper.pdf blocks.json plan.json。
~~~json
{"count":1,"seconds":60,"slides":[{"page":1,"seconds":45,"claims":[{"claim":"样本量为 12","block":"1.0","quote":"Sample size was 12."}]}]}
~~~
示意结果为锚点检查通过。仍须制作可编辑页和导出文件。

# 好效果

在自建单页论文中定位样本量 12，拒绝被改成 21 的引句和超时安排。生成一页 PPTX，并从实际 PDF 回读到 n = 12。扫描页需要额外识读，文字命中无法证明推断成立。

第二版为单一数值效应增设 effect 字段，分别改变人群、符号、数值和单位均被发现。测试仅覆盖显式、可分段的文字，不等复杂表述仍需回查原文。

上述为本地隔离容器内的功能测试。另用固定响应验证 DSH 发现和加载入口，未测得相对基础模型的得分提升。
