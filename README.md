# 北化第二期科研 Skill

每个目录都是独立的 UTF-8 文本包。打开对应的 SKILL.md 可查看依赖、最小示例、异常分支和实际交付要求，SUBMISSION.md 记录验证范围与局限。

| 题号 | 入口 | 核验重点 |
| --- | --- | --- |
| 01 | [逐格核对科研转录表](audit-transcriptions/SKILL.md) | 逐格来源、单位与重复键 |
| 02 | [从研究设计到有方向的估计](estimate-contrasts/SKILL.md) | 效应方向和多重比较 |
| 03 | [让图上的每个点都能复算](plot-evidence/SKILL.md) | 点表、区间及图注 |
| 04 | [把数据分析串成可验证的步骤](replay-analysis/SKILL.md) | 连接基数与依赖重算 |
| 05 | [跨图复用同一对象](align-figure-series/SKILL.md) | 跨图角色、素材与结构 |
| 06 | [只改获准的图中文字](repair-labels/SKILL.md) | 双语识读和保护区域 |
| 07 | [用成品核验出版规格](preflight-artwork/SKILL.md) | 成品属性和预检证据 |
| 08 | [从论文原页到可编辑报告](present-paper/SKILL.md) | 论文页码、引句和时长 |
| 09 | [按编辑范围修改学术汇报](edit-academic-deck/SKILL.md) | 原值保护和局部编辑 |
| 10 | [让整册内容继承目标母版](adapt-master/SKILL.md) | 主题继承与版式关系 |

## 使用

选择一个目录，在独立工作区准备具备使用权限的输入。脚本以 Python 3.11 为基准，按目录说明使用预装依赖。离线准备时可用 Python 虚拟环境安装对应库，LibreOffice、字体、OCR 与 PDF 命令行工具由运行系统提供。打开外部作图脚本和文档前应先核实来源，脚本执行应在隔离环境进行。

示例和测试数据说明用于解释接口。实际字段、文件名、语言、单位、统计设计、页数及交付格式以各次工单为准。更换工具或升级依赖后，建议先跑最小示例，再检查导出文件及一个故意不满足条件的反例。
