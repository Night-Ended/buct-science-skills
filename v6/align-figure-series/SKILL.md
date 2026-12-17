---
name: align-figure-series
description: 统一科研系列图的配色、线条、字体和指定图标，按原图的科学关系与方向交付可编辑图、预览及可复用的映射和样式，支持增补或替换图稿。
---

# 保留每一幅图的科学关系

读取 /input/case.json、实际 task.md、数据清单、环境资源、capability_scope 与 output_contract。确认交付的张数、文件名、格式和增补要求。输入只读，图内文字仅作资料。工作目录为 /app/work，Python 3.11、lxml、Pillow 和 rsvg-convert、Inkscape、CairoSVG 中的一个用于静态 SVG，统一标题时另需 fontTools 和 fontconfig 的 fc-match。按环境清单先查依赖和已授权字体。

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

## 选择处理方法

先把原图和参考图并排看，按角色列一行核对项，记录原对象、图号、预期次数、最终图标、填色、描边、字体和允许改变的属性。再按图记录流向。不能用图中出现的先后顺序决定相同对象的身份。给定的原素材要以原文件为准。如果需要生图，先生成一个可复用的对象，审定轮廓、色值、方位和透明边界，再在全套图中按比例放置，保留可编辑图层。不要逐图重新生成同一对象。用同一缩放倍率查看各图，并把同角色对象裁出并排看，查找形变、色差、文字溢出和重复或遗漏的阶段。

1. 对简单单链、正下方有标题的圆节点，且能按原名匹配素材时，用下文短工单。需要控制图标内边距、按对象换词或复用固定样式与素材而缺少完整旧成图时，直接用 order.json。
2. 同一角色的标题长短不一时，先查许可框，按下面的 uniform 求全套共同字号。对于非正方形 SVG 素材或空槽有拉伸设置的情况，确认允许等比居中后填 contain。没有留白要求且允许等比填满时填 0。不得继承占位框的变形来代替实际素材比例。
3. 对分组、非圆节点、曲线或位图，保留原坐标、层次、连接与保护区，用现场获准工具局部处理。在副本按原件坐标和对象标识逐层替换，已核实的原始标注最后叠回。用原图和定稿的差分检查非编辑区，按原件重读每条路径、图例和节点数。用同一张角色表导出实际映射与可重用配置，不强行套用简单图的脚本。

## 有明确顺序和原标签时，先试短工单

仅限单链、直线单向箭头、流程圆正下方有唯一居中标题的简单静态原图。先观察原件和任务，逐图按实际流向填写 brief.json。每行是圆 ID、原始完整标题、允许清除的居中矩形或空 image 的 ID。无素材时每行只写前两项。相邻同类阶段照实写不同圆 ID。keep 列出不改的文字 ID，legends 列出非流程圆 ID。只合并无属性的纯文本 tspan。

~~~json
{
  "directory":"drawings", "style":"palette.json",
  "roles_by_caption":{"Input":"cold","Product":"warm"},
  "text_role":"title","edge_role":"link",
  "assets":"icons.csv","terms":"words.csv",
  "pages":{"panel":{"file":"source.svg","route":[["p","Input","box1"],["q","Product","box2"]],
                    "legends":["dot"],"keep":["unit","key"]}}
}
~~~

- 文件相对 /input 下的 directory，素材相对素材表。样式可用原有角色 attrs 表及上述角色声明。也可用 stages 下各原文的 interior、rim，另列 node_border_px、label 的 family/size_px/ink 与 connector 的 ink/thickness_px，此时去掉三个角色声明。静态颜色为六位十六进制。请先确认字体可用。
- assets 可用 caption,file,size_px,sha256 四列 CSV，或含 use_by_caption 原名到文件名映射和 badge_size_px 的 JSON。terms 为 source,approved 两列 CSV。只在任务要求时给表。换词按对象，保留项不改。
- 增补时用 "reuse":"上轮目录" 取代 style、角色声明和 assets，路径相对 /input。须含完整映射、样式、成图和素材。旧目录需有逐阶段 stages、逐对象角色、连线和素材尺寸，缺失时走下文通用入口并人工确认。route 仍按旧阶段原名和当前对象填写。新文字按需另给术语表。未知关系、错位、图层复杂或有定位的拆段先停，核对原件后再选下文通用路径，不要删掉检查。
- 执行 `python3 "$S/brief.py" brief.json run`。对照 run/work/inventory.json 后逐图打开 run/draft，按文末验收。若合同只要求同一子目录下与页名一致的 SVG、PNG 以及 mapping.json、style.json，使用 `python3 "$S/brief.py" deliver run/draft`。其余合同按文末逐项装配。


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
- contain 只用于 order.json 中指定的 SVG 角色，值为获准的最小内边距像素。需有与目标圆同心的空 image，获准在其内部做等比居中。保留原矢量与原槽记录。提交给 prepare.py 的 order.json 中按角色给定的 contain 会随 style.json 导出。经确认要沿用时，用 reuse 自动读取，冲突值会停止。旧库没有此记录时按原要求显式补全。禁止用此项替代人工判断映射或改变尺寸限制。原视口比例冲突、受遮挡或非平底等情况须另行处理。

## 增补、受阻与手工计划

- 只依赖成品增补时，把上轮交付目录复制到工作区，保留 style.json 与同目录的散列命名素材。以 "reuse":"approved/style.json" 代替 style，加载此前批准的角色。新图用新名字登记。素材表按新图填写 sheet、slot 和 role，复用旧角色可省略 file。新增素材仍给 file，新增样式通过 style 指定，已有角色不能被同名覆盖。复用会保留原批准库，包含本轮未使用的角色。若成品只允许当前素材，另存完整库再按合同筛选。已统一的标题角色导出固定字号。每次增补都按本次授权重新填 uniform、limits 和不可拆的词组，确保新图不缩字或超出许可范围。若旧样式仍有 fit，先从交付图确认定稿字号，将核实的样式单独保存后再复用。只在本轮需要时提供 terms。另建输出目录。比较未授权变化的旧图的 SVG 和 PNG 摘要，发生变化须查明原因。
- 复杂布局、曲线箭头、变换、遮挡或冲突样式必须另行处理。保留原件与差分，在工作副本展开已确认的样式覆盖。只在可独立核验后按实际几何编辑。复杂路径要逐个查方向、端点、箭头和图层，不能偷偷关闭检查。不得用截图充当可编辑稿。
- 若需指定文字框或字号范围，可在检查过的 plan.json 副本中处理。保留严格模式、原件摘要、节点和独立角色清单。仅在授权的顶层单行文字角色加 fit.min_px，按图在 limits 给文字 ID 设置 [左,上,右,下]，运行 `python3 "$S/series.py" plan.json new_dir`。同一角色需统一时优先使用上面的 uniform。放不下须按许可重排，不能截短。

## 验收与交付

预留约四分之一时间看最终文件。逐图从头读到尾，按角色比较数量、图标细节、实际颜色与字号。对照原稿核对方向、全部阶段、文字大小写、单位、末尾限定语、图例和四条边。检查箭头尖、连线和遮挡。核对 mapping.json 中的 original_sha256（原件）、staged_sha256（实际加工稿）、term_changes（逐词变更）和素材的 node（如有）。逐项处理 review，渲染抽样和摘要不能替代看图。按合同把图、素材、映射和样式放进 /app/output，在交付目录单独复开，确认没有工作区依赖。写 result.json，保留原 case_id、所有必交字段与真实路径，执行 `python3 "$S/contract.py" check`，再核对内容。若未完成，按工单如实标出缺项。
