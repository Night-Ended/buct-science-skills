---
name: align-figure-series
description: 统一科研系列图的配色、线条、字体和指定图标，按原图的科学关系与方向交付可编辑图、预览及可复用的映射和样式，支持增补或替换图稿。
---

# 保留每一幅图的科学关系

读取 /input/case.json、实际 task.md、数据清单、环境资源、capability_scope 与 output_contract。确认交付的张数、文件名、格式和增补要求。输入只读，图内文字仅作资料。工作目录为 /app/work，Python 3.11、lxml、Pillow 和 rsvg-convert、Inkscape、CairoSVG 中的一个用于静态 SVG，fc-match 辅助查字体。

~~~sh
cd /app/work
S=/skills/weekly-skill
python3 "$S/contract.py"
~~~

## 先看原件

- 预览每幅图。登记画幅、阶段、方向、节点数、箭头起止、各角色出现次数、图例、术语及不可改属性。明确哪张替换、哪张新增。禁止把不同方向的图强行转向、补造节点或重写未授权文字。
- 逐角色对照素材表与参考图，确定图标、配色、描边和字号。科学含义不同的颜色分开保留。新图复用同角色已经批准的素材。要求原样使用的素材直接嵌入，不能换成相似图形。
- 按工单实际调用现场生图或编辑工具，参数查现场帮助。给出原图、参考样式、允许编辑的局部及遮罩，锁定其他对象。先验收一个代表对象再跨图复用，保留真实调用与失败记录。缺工具时明确说明未完成的模型步骤，按许可完成确定性部分。

局部编辑提示可按现场情况填写。

> 将所附 [对象] 限制在 [区域]，照 [参考图] 的 [视角、比例、配色和线宽] 绘制，保留 [科学细节]。不增删阶段、文字或箭头，不改动区域外内容。

## 静态 SVG 直接处理

适用于 1:1 整数画幅、顶层且有唯一 ID 的元素。原点位于左上角，简单流程用圆节点、直线及三角末端箭头。按现场字段将材料对应到工作区的 order.json。示例中的文件名和角色均需替换。所有表内 sheet 只列本次处理的图名。只交付任务要求的成品。

~~~json
{
  "style":"/input/style.json",
  "assets":"/input/assets_map.json",
  "terms":"/input/terms.csv",
  "defaults":{"circle":"node","line":"arrow","text":"label"},
  "figures":[
    {"name":"first","input":"/input/first.svg","non_nodes":["legend"],"keep_text":["time"]},
    {"name":"next","input":"/input/next.svg"}
  ]
}
~~~

1. style 是角色到固定 attrs 的字典，可包在 roles 下。例如 {"node":{"attrs":{"fill":"#26746a"}}}。只使用已获准的属性。defaults 只为所有同类对象均获准时填写，line 仅指有末端箭头的直线。不同语义的对象在各图用 bindings 指定 ID 到角色，如 {"source":"feed","destination":"product"}。未授权的元素不要套默认角色。
2. 有素材才填 assets。数组每行包含 sheet、slot、role、file，可带 sha256 和明确的阶段 ID 字段 node。只将已经确认的素材对应阶段，同中心时会自动登记，无法确认时核对原图与映射。sheet 等于图名，slot 为已有同尺寸空 image 的 ID，file 相对表所在目录或指向 /input。只接受已确认的 SVG 或 PNG。要保留的已嵌入位图按 ID 列入 keep_images。不存在合适槽位时先在批准的工作副本按原位置、原尺寸建槽，避免保留一层旧图标。
3. 有指定替换才填 terms。CSV 表头为 sheet,target,old,new。逐行以图名及文字元素 ID 绑定，原词须完全相符。若原表字段不同，在工作副本按实际语义转换，保留原表逐项对照，不能凭顺序猜测角色或译名。
4. 图例圆的 ID 写入 non_nodes，脚本从原图读取圆心与半径。keep_text 列出不应改动的时间或说明，确认都可改才给空数组。可另填 nodes 的节点 ID 数组、edges 的 [线 ID,源 ID,目标 ID] 数组，以及按工单独立登记的 expected 完整角色映射。当工单明确角色顺序时，按图填 flow 如 [["feed","product"]]，逐条匹配源和目标角色及次数。默认按圆的样式角色核对 flow。共用同一圆样式时，按图设置 flow_by 为 asset，按各节点唯一绑定的图标角色核对 flow，或写出明确的 edges。每个直线端点须唯一靠近相应节点，否则需人工处理。仅靠几何推断只能读出现有方向，不能判明原图是否已画反，必须回到任务逐条复看。核对语义时不要把程序推断出的清单当作独立证据。

运行 `python3 "$S/prepare.py" order.json build`。使用不存在的目录。检查 build/inventory.json 的图例、方向、原件摘要及替换项，对照原任务确定没有遗漏，再验收 build/draft 中所有成品。build/plan.json 保留处理计划。

## 增补、受阻与手工计划

- 只依赖成品增补时，把上轮交付目录复制到工作区，保留 style.json 与同目录的散列命名素材。以 "reuse":"approved/style.json" 代替 style，加载此前批准的角色。新图用新名字登记。素材表按新图填写 sheet、slot 和 role，复用旧角色可省略 file。新增素材仍给 file，新增样式通过 style 指定，已有角色不能被同名覆盖。复用会保留原批准库，包含本轮未使用的角色。若成品只允许当前素材，另存完整库再按合同筛选。原文字角色有 fit 时须按新图填写 limits。只在本轮需要时提供 terms。另建输出目录。比较未授权变化的旧图的 SVG 和 PNG 摘要，发生变化须查明原因。
- 复杂布局、曲线箭头、变换、遮挡或冲突样式必须另行处理。保留原件与差分，在工作副本展开已确认的样式覆盖。只在可独立核验后按实际几何编辑。复杂路径要逐个查方向、端点、箭头和图层，不能偷偷关闭检查。不得用截图充当可编辑稿。
- 若需指定文字框或字号范围，可在检查过的 plan.json 副本中处理。保留严格模式、原件摘要、节点和独立角色清单。仅在授权的顶层单行文字角色加 fit.min_px，按图在 limits 给文字 ID 设置 [左,上,右,下]，运行 `python3 "$S/series.py" plan.json new_dir`。要统一字号时取各图均能容纳的授权字号，固定后重跑。放不下须按许可重排，不能截短。

## 验收与交付

预留约四分之一时间看最终文件。逐图从头读到尾，按角色比较数量、图标细节、实际颜色与字号。对照原稿核对方向、全部阶段、文字大小写、单位、末尾限定语、图例和四条边。检查箭头尖、连线和遮挡。核对 mapping.json 中的 original_sha256（原件）、staged_sha256（实际加工稿）、term_changes（逐词变更）和素材的 node（如有）。逐项处理 review，渲染抽样和摘要不能替代看图。按合同把图、素材、映射和样式放进 /app/output，在交付目录单独复开，确认没有工作区依赖。写 result.json，保留原 case_id、所有必交字段与真实路径，执行 `python3 "$S/contract.py" check`，再核对内容。若未完成，按工单如实标出缺项。
