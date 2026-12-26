# 每个指标使用自己的有效分母

适用于来源签发过的单文件 SQLite 快照，一张普通物理表或登记号是其单列主键的 WITHOUT ROWID 表，包含原始出处号和唯一记录号。各行权重相同，处理全部记录，每个指标分别按原有分组进行描述。需要原件、任务书、字典和空输出目录。使用 Python 3.11、Matplotlib 与系统中文字库。

先读 task.md、case.json 和数据字典，执行 python3 -B /skills/weekly-skill/table.py --inspect 核对真实表名、列名、行号和清单，再读原始样本。核对统计单位、分组全集和顺序、标识是否同型、是否要筛选或连接、每个指标量纲及缺测约定。只有委托同意以下处理才可直接用。没有 rowid 时按工作单指定的真实主键排序，原簿行仍为独立字段。不要用临时自编行号代替。复合主键需另外核实。数值码按十进制值，字符串按原文，数据库 NULL 仅匹配 JSON null。真零不能自动算缺失。出现单位列时务必绑定到相应指标。

~~~python
import json,subprocess,sys
from pathlib import Path
base=Path('/skills/weekly-skill')
cmd=[sys.executable,'-B']
p=json.loads(subprocess.check_output(cmd+[base/'table.py','--index']))
p.update(file='sample.sqlite',table='events',key='号',source='原行',group='类别',
         levels=['甲','乙'],metrics=[dict(column='时长',unit='ms',unit_column='单位',missing=[None,'NA']),
                                 dict(column='读数',unit='V',missing=[-999])],
         evidence={'task.md':[1,2],'说明.md':[1,3,4]})
f=Path('/app/work/columns.json')
f.write_text(json.dumps(p,ensure_ascii=False),encoding='utf-8')
subprocess.run(cmd+[base/'survey.py',f],check=True)
~~~

示例值均需按原件替换。引用行只用于定位，请自行核准全部约定。结果清单中的 trace 为每行每指标一条的 JSON Lines，保留读数类型。sql 指向查询、来源和原文。stats 列出有效 n、缺测数、均值、样本标准差、四分位数、界线和界外出处号，分位数为 (n−1)p 位置线性插值。等于界线不标记。所有有效值均计入均值。例如零、零、一、二、四十一的上界是五，四十一保留，均值 8.8。最小组仅一项时不报标准差，无有效读数的组只标数量。图中文字超界或误差线不可读则停交。不得改原件、降低精度或删组来获得完成标志。按阻断原因定位编号、字段和原行，修正授权计划，并在空目录重跑。交件随附重放脚本。从归档目录用报告命令复核成品和 qa.json 文件摘要。图表须人工检查。

多个物理表、配对、重复观测、加权、整例删除、推断、阈值调整、筛选范围或文件格式不匹配时不要直接交此入口的结果。合同为复杂对象或需要逐项加工时，先在独立工作目录按合同做适配，核对每项输出和说明。真实值比双精度细微时不要仅依赖图或十进制格式化结果，保留可核准的原始数据和转换限制。

工单要求记录号限定类型或来源号恰好连续覆盖时，在计划补 identity。例如 {"key_type":"text","source_range":[2,501]} 表示记录号按文本，来源列是包括首末的整数序号。只在原文有据时指定。单纯互不重复不代表来源完整。实际记录号和来源序号的对应需按原件核实，不从一个编号推算另一个。

## 最小有效数和随行原文

按原始字典选填，未授权不要猜测。每列独立控制，有一组一个指标不足时整单停报，结果清单只列有效数、门槛与不足项和核查办法。登记的历史结论和统计标记分别留存，不用旧标记替代重算。下面只演示字段含义，不是任务数据。

~~~python
p['identity'] = dict(key_type='text', source_min=1)
p['context'] = [dict(column='器件号'), dict(column='检查状态', allowed=['初检','复核'])]
p['metrics'][0].update(minimum=5, format='decimal_text', direction='东端读数减西端读数')
~~~

source_min 表示来源号必须为不小于该下界的整数，允许不连续，与 source_range 二选一。context 只接受不可缺的随行文本，可附 allowed 值域，内容随逐指标明细原文输出。minimum 为本指标每组未缺失数的下限。direction 是据原文摘取的简明方向或读数含义，同时进入图题和报告，勿把方向写成观测结论。format 为 decimal_text 时先匹配本列文本缺测码，再要求可选正负号、至少一位半角整数、可选小数点后带一位以上半角数字，不接受指数、空白和数据库数值类型。原库储存整数或浮点数时不要选这个文本格式。配置文件、工单和实际输入必须逐一核对。

委托要求保留有效观测的完整量程且准许呈现极值时，在对应指标中写 "show_range": true。图的轴包含零、误差端点和全部有效原值，另以橙线表示各组最小至最大值。不要用这条线解释不确定性。未指定时仅保证均值、零和样本标准差两端完整，若限定图面元素或尺度另按原文处理。
