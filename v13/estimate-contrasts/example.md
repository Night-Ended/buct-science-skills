# 从空目录复现两列均差

只用于本地学习。下方输入、组别、处理和输出为自造的示例，不用于委托数据。请在已装 Python 3.11 和 SciPy 的环境，从这个目录执行。标准库创建独立临时文件夹，所有临时输入和结果均留在该文件夹。脚本不访问网络。一个样品贡献一行，按表中顺序比较两个处理组相对对照的差，每个指标各两项，共四项。

~~~python
from pathlib import Path
from tempfile import mkdtemp
import hashlib, json, subprocess, sys
work = Path(mkdtemp(prefix="contrast-demo-"))
src = work / "input"
src.mkdir()
def write(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
(src / "task.md").write_text(
    "每行一个独立试样。比较 B 减 A 和 C 减 A。厚度和长度共四项，双侧 Welch，"
    "Holm 和 Bonferroni 同时区间，显著性水平 0.05。不检验总体。",
    encoding="utf-8")
(src / "dict.md").write_text(
    "第 2 至 13 行，line 是原始行号，sample 为唯一文本编号，arm 为组别。"
    "thickness 和 length 单位 mm。无缺测。", encoding="utf-8")
rows = ["line,sample,arm,thickness,length"]
for i in range(12):
    g, j = divmod(i, 4)
    rows.append(f"{i+2},s{i:02},{'ABC'[g]},{10+g+j},{50+2*g+(j*j)%7}")
(src / "sample.csv").write_text("\n".join(rows)+"\n", encoding="utf-8")
files = []
for p in sorted(src.iterdir()):
    data = p.read_bytes()
    files.append(dict(path=p.name, bytes=len(data), sha256=hashlib.sha256(data).hexdigest()))
write(src / "case.json", dict(case_id="example", input_files=files, output_contract=["case_id","status"]))
cfg = dict(file="sample.csv", dictionary="dict.md", id=["sample"], locator="line",
           rows=[2,13], group="arm", groups=list("ABC"), design="independent",
           family="joint-holm-bonferroni", alpha=0.05, pairs=[["B","A"],["C","A"]],
           outcomes=[dict(value=x, unit="mm", missing=[]) for x in ("thickness","length")])
write(work / "plan.json", cfg)
def call(program, plan, out, *extra):
    subprocess.run([sys.executable,"-B",program,"--input",src,"--plan",plan,
                    "--output",out,*extra],check=True)
    reply = json.loads((out / "result.json").read_text(encoding="utf-8"))
    assert reply["status"] == "complete", reply.get("uncertainties")
out = work / "first"
call(Path("family.py"),work / "plan.json",out)
kit = out / "replay"
call(kit / "family.py",kit / "plan.json",work / "second","--match",kit / "inputs.json")
for p in out.rglob("*"):
    if p.is_file():
        assert p.read_bytes() == (work / "second" / p.relative_to(out)).read_bytes()
print(work)
~~~

**示意输出**　终端先后显示两次 complete，再显示本次工作目录。打开 first/report.md 阅读说明。first/statistics.json 中 family_size 为 4，厚度的两项均差依次为 +1、+2 mm，长度为 +2、+4 mm。先根据原件核实列、方向与单位，再比对区间和调整后概率。两幅区间图见 first/figures。

把第二次执行改为使用含不同组对的计划，保留原清单和原件，在新的输出位置重放。应见 partial 和计划变更提示，此时检查状态的断言会提醒你停止。更换案例时须从实际委托重新认定统计设计和清单，不使用这里的组别或读数。
