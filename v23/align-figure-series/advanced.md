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

## 同一角色的字号与素材比例

只在任务要求统一字号并允许相应排版时使用。将以下可选字段放进 order.json，按真实角色名替换。用 prepare.py 正常出稿。

~~~json
{
  "uniform":{"caption":{"lines":2,"keep":["5 mg L⁻¹"]}},
  "contain":{"specimen":3}
}
~~~

- uniform 按角色覆盖本次全部图。每张图的 limits 必须逐标题给出核准的 [左,上,右,下] 像素框。样式角色的 attrs 只含 font-family、font-size、fill，选精确可用的常规字体和六位色值。font-size 为核准上限。仅获准调整时在这个角色的 attrs 外同级添加 "fit":{"min_px":16}，下限按实际授权修改。无 fit 则固定。复用只接受已定字号，不能因增补偷偷缩小。
- lines 为 1 或 2。只有允许段内换行时才选 2。keep 列出本角色中需保持整组的限定语、公式及数值连同单位。只处理纯色不透明底、整数坐标、顶层居中的简单标题。先选统一字号，再优先单行，需换行时保持第一行基线与横向锚点。查看 mapping.json 的 uniform、逐行墨迹、实际字号和最终图。brief.json 也可用 uniform，逐页提供 limits。无解时保留原稿，核对许可框和词组。
- contain 用于 order.json 中指定的 SVG 角色，值为获准的最小内边距像素。需有与目标圆同心的空 image，获准在其内部做等比居中。保留原矢量与原槽记录。提交给 prepare.py 的 order.json 中按角色给定的 contain 会随 style.json 导出。经确认要沿用时，用 reuse 自动读取，冲突值会停止。旧库没有此记录时按原要求显式补全。禁止用此项替代人工判断映射或改变尺寸限制。原视口比例冲突、受遮挡或非平底等情况须另行处理。

## 增补、受阻与手工计划

- 只依赖成品增补时，把上轮交付目录复制到工作区，保留 style.json 与同目录的散列命名素材。以 "reuse":"approved/style.json" 代替 style，加载此前批准的角色。新图用新名字登记。素材表按新图填写 sheet、slot 和 role，复用旧角色可省略 file。新增素材仍给 file，新增样式通过 style 指定，已有角色不能被同名覆盖。复用会保留原批准库，包含本轮未使用的角色。若成品只允许当前素材，另存完整库再按合同筛选。已统一的标题角色导出固定字号。每次增补都按本次授权重新填 uniform、limits 和不可拆的词组，确保新图不缩字或超出许可范围。若旧样式仍有 fit，先从交付图确认定稿字号，将核实的样式单独保存后再复用。只在本轮需要时提供 terms。另建输出目录。比较未授权变化的旧图的 SVG 和 PNG 摘要，发生变化须查明原因。
- 复杂布局、曲线箭头、变换、遮挡或冲突样式必须另行处理。保留原件与差分，在工作副本展开已确认的样式覆盖。只在可独立核验后按实际几何编辑。复杂路径要逐个查方向、端点、箭头和图层，不能偷偷关闭检查。不得用截图充当可编辑稿。
- 若需指定文字框或字号范围，可在检查过的 plan.json 副本中处理。保留严格模式、原件摘要、节点和独立角色清单。仅在授权的顶层单行文字角色加 fit.min_px，按图在 limits 给文字 ID 设置 [左,上,右,下]，运行 `python3 "$S/series.py" plan.json new_dir`。同一角色需统一时优先使用上面的 uniform。放不下须按许可重排，不能截短。
