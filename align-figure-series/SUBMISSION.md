# 好任务

为科研系列图统一给定素材、配色与字体，在替换或增补图稿时保留科学关系和原始布局。一个对象在不同图里出现多次，临时重画容易使读者误以为是不同对象。共享素材和角色映射能保留科学语义。

# 好作品

从 SKILL.md 开始，S 指向本目录。contract.py 读取工单并检查结果根字段与路径。series.py 按 ID 修改静态 SVG，嵌入指定素材、复查图结构并导出图稿与配置。增补图只需追加对应关系。模型调用和人工式视读按现场能力进行。

示例将 <svg xmlns="http://www.w3.org/2000/svg" width="60" height="40"><circle id="a" cx="30" cy="20" r="12"/></svg> 存为 a.svg。plan.json 为
~~~json
{"roles":{"sample":{"attrs":{"fill":"#257976"}}},"figures":[{"name":"one","input":"a.svg","map":{"a":"sample"}}]}
~~~
运行 python "$S/series.py" plan.json demo。示意结果为 demo/one.svg 和 one.png，圆心与半径保持不变。

# 好效果

三幅自建 SVG 共用一份图标。渲染后两个指定位置的颜色与计划一致，原标签保留，缺失 ID 触发拒绝。本地仅验证矢量编辑和渲染。复杂 CSS、模型生成质量和语义正确性须单独核实。

上述为本地隔离容器内的功能测试。另用固定响应验证 DSH 发现和加载入口，未测得相对基础模型的得分提升。
