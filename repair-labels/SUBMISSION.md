# 好任务

对科研图执行定点纠错或给定中英文排版，保护非目标图形并取得逐项识读证据。短标签中的一个角标或单位误读就可能改变科学含义，整图改写还容易误伤连线。

# 好作品

从 SKILL.md 开始，S 指向本目录。contract.py 读取工单并检查结果根字段与路径。labels.py 只在明示许可且核实为纯色的矩形内按字体实测排版。重开图像比较像素，分开保存期望值、OCR 和待复核状态。

示例给 200×80 的白底 RGB 图 a.png 及同目录许可字体 face.ttf，选框已确认无其他图元。edits.json 为
~~~json
{"edits":[{"id":"title","box":[10,10,170,60],"flat_checked":true,"background":"white","color":"black","font":"face.ttf","min_px":14,"max_px":22,"text":"Sample A"}]}
~~~
运行 python "$S/labels.py" a.png edits.json demo。示意产物为 figure.png、labels_check.json，OCR 不可用时读数字段为空。

# 好效果

400×150 自建图中，框外变化为 0，保护线保持一致，重叠及超长文本被拒绝。实读图像包含 25 °C，OCR 却误读度数符号，因此保留待复核。未测试生图模型。非纯色底或跨越图形时需要分层处理。

上述为本地隔离容器内的功能测试。另用固定响应验证 DSH 发现和加载入口，未测得相对基础模型的得分提升。
