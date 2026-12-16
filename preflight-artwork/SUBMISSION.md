# 好任务

从给定 make_figure 函数按技术配置导出 TIFF、PDF 或 EPS，并基于真实文件编写预检报告。预览能显示，仍可能在投稿时因版心、分辨率或字体不合要求被退回。预检要对实际文件负责。

# 好作品

从 SKILL.md 开始，S 指向本目录。contract.py 读取工单并检查结果根字段与路径。export_artwork.py 调用可信作图函数，按平铺 JSON 配置渲染。Pillow 读取 TIFF 标签，PyMuPDF 读 PDF，Ghostscript 另行渲染 EPS，逐项报告要求值、实测和通过状态。

示例用 fig.py 定义 make_figure()，函数内用 matplotlib.pyplot.subplots() 建图，绘制两点折线后返回 Figure。r.json 为
~~~json
{"file_name":"a.tif","width_mm":101.6,"height_mm":76.2,"dpi":300,"color_mode":"RGB","compression":"LZW"}
~~~
调用 python "$S/export_artwork.py" r.json fig.py demo。示意目标为 1200×900 像素的 a.tif 和实测 preflight.json。

# 好效果

自建折线图导出 RGB/LZW 和 CMYK/无压缩两种 TIFF、嵌字 PDF 及 EPS，检查了实际页面或像素。另设 1 字节上限和未知要求，报告未通过。未做外部出版软件兼容测试。EPS 转换件不足以证明原始字体嵌入，专用 ICC 或未识别字段须另核验。

上述为本地隔离容器内的功能测试。另用固定响应验证 DSH 发现和加载入口，未测得相对基础模型的得分提升。
