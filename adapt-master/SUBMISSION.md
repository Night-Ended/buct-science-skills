# 好任务

把已有学术演示的内容和来源适配到指定模板，保留可编辑对象，验证主题、版式关系和实际渲染。只把背景换成模板图会失去后续统一改版的能力。真实版式绑定和编辑复核能减少整册返工。

# 好作品

从 SKILL.md 开始，S 指向本目录。contract.py 读取工单并检查结果根字段与路径。deck.py 解析版式和占位符，渲染后检查边界。slots.py 以目标文件为基础按名称与索引填文字，复查主题、页尺寸和版式引用。

示例使用无样例页的模板，先从 inventory 读到首版式名为 Title Slide、标题槽为 0。plan.json 为
~~~json
{"pages":[{"master":0,"layout":0,"layout_name":"Title Slide","slots":{"0":"Field observations"},"notes":"Introduce the scope."}]}
~~~
运行 python "$S/slots.py" template.pptx plan.json presentation.pptx。示意结果为沿用该版式的可编辑标题页。

# 好效果

在含样例页的自建模板中，未许可替换时停止。明确许可后生成两种版式的两页可编辑稿，复读并另存改字副本，导出两页 PDF。普通文字槽以外的表格、图表、分节与跳转需逐项迁移复查。

上述为本地隔离容器内的功能测试。另用固定响应验证 DSH 发现和加载入口，未测得相对基础模型的得分提升。
