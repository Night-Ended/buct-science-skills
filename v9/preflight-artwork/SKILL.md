---
name: preflight-artwork
description: 从已有 Matplotlib 作图脚本和期刊 JSON 直接导出单页 TIFF、PDF 或 EPS，读取成品并报告尺寸、字体、线宽、透明度、压缩及嵌图密度。
---

# 投稿图导出与成品预检

收到作图脚本和要求后，优先保留原图数据、单位、坐标、文字、图例、线型和图层次序。不要重画数据或手填合格报告。只运行可信脚本，并在隔离、无网环境中处理。目录内的 export_artwork.py 是唯一执行入口，运行时无需生成代码。

## 执行

在包根目录，用原始文件路径和一个独立空输出目录执行一次。含空格的路径加引号。需要 Python、Matplotlib、NumPy、Pillow 和 PyMuPDF（fitz）。

```sh
python -X utf8 export_artwork.py "requirements.json" "plot.py" "output"
```

作图脚本须提供无参数 make_figure() 并返回一张 Figure。JSON 的 journal 用于标识期刊。file_name 仅填文件名。format 取 TIFF、PDF 或 EPS。width_mm 为目标宽，max_height_mm 为限高。dpi 取 300 至 1200 的整数。max_file_size_mb 按 1048576 字节计。transparency_allowed 为布尔值。

- TIFF 的 color_mode 取 RGB、CMYK 或 Grayscale，compression 取 LZW 或 null，fonts 与 min_line_width_pt 填 null。
- PDF 和 EPS 的 fonts 取 embed 或 outline，min_line_width_pt 给出最终印刷点数。保留 color_mode 与 compression 两个字段，矢量稿不以它们改变原图颜色。

## 从成品作判断

1. 页外注记和图例先计入边界。等比缩放遇到限高时左右补白。TIFF 按目标密度一次绘制，宽度向上取整到像素。矢量稿在最终放置尺度下约束细线，保留图元。禁透明时每个可见半透明色都按白底逐色拼合，原本无边线的对象不补边。
2. 只在输出目录交付 file_name 指定的图和 preflight.json。检查返回码并打开两者。报告的 file 应等于目标文件名。逐项比较 checks 内 required、measured 和 pass，确认 all_pass 是各项的逻辑与。命令运行成功仍可能有不合格项。
3. 宽度误差最多 0.5 mm。TIFF 读取像素和实际标签。PDF 回读页面、字体流、矢量路径、蒙版与图像变换并解码。EPS 解析本后端生成的边界框、嵌字资源、绘制命令及图像尺寸。EPS 嵌字要求原生 Type 42 支持。运行脚本不依赖外部解释器。
4. 对照原图查看四边、图例、上下标、量纲、标记与置信带。标量热图用原数据和色标绘制，采用近邻单元取样，保留足够密度的原始网格。输出采样密度不增加测量点或原始细节。灰度和 RGB(A) 图像保守按已有像素核查。源像素不足时保留失败项，必要时请求原始高分辨率输入。禁止只改标签、改要求或删掉失败项。
5. 若要求文件旁有 case.json，明确要求 export_artifact 或 preflight 路径，脚本会按匹配的 output_contract 另写 result.json。遇到不认识的外层字段，按实际合同补全清单，不猜测字段或通过状态。三参数入口不依赖额外工单。

## 适用边界

交付前复查特殊字体、复杂特效、非标准绘制对象、预先裁掉的内容和超大图稿。输入脚本已丢失的数据、缺失的字形和预先插值的图像无法从导出文件恢复。CMYK 是设备色转换，未使用印刷厂专用 ICC。没有验证特定出版软件的兼容性。遇到未通过项，指出文件、实测值和限制，不宣称符合全部投稿条件。
