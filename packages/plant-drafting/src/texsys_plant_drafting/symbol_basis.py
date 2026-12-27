"""Limits of the visual evidence. A symbol's source never proves a project's installation."""

SCOPE = {"geometry": "符形", "function": "功能", "project": "研究约定"}


def annotate(catalog):
  def assign(scope, keys, note):
    for key in keys.split():
      symbol = catalog[key]
      if "reference_scope" in symbol or (symbol["reference"] == "project") != (scope == "project"):
        raise ValueError("Ambiguous visual source for " + key)
      symbol.update(reference_scope=scope, reference_note=note)

  assign("geometry", "pump", "轴向吸入、开口泵壳、切向排出和底座。未包含外部阀件或仪表。")
  assign("geometry", "speed-pump status-pump", "泵体参照实图。独立的调速或状态端口为研究定义。")
  assign("geometry", "inline-pump coolant-pump", "厂商图中圆内三角顺流向布置。两个接口，未内置止回阀或调速。")
  assign("geometry", "gate ball globe", "同一阀体按中心留空、空心圆和实心圆区分。外部驱动单列。")
  assign("geometry", "butterfly", "阀座端线、斜蝶板和空心转轴。图符方向不表示实际开度。")
  assign("geometry", "swing-check", "采用两端线和斜向阀瓣。只有型号有依据时才指定旋启式。")
  assign("geometry", "check", "只借用厂商的单向三角和止线。阀型待定。")
  assign("geometry", "control-valve facility-valve", "厂商示意采用空方框。只表明有控制接口，未指定执行机构或失效位。")
  assign("geometry", "diaphragm-valve", "仅明确采用膜片的对象使用半圆。弹簧复位方向与气源另定。")
  assign("geometry", "motor-valve", "圆圈内 M 表示旋转驱动。控制方式及电源参数另定。")
  assign("geometry", "solenoid-valve", "方框内 S 表示电磁执行。此型限开关命令，未指定常开或常闭。")
  assign("geometry", "strainer", "端线间斜出支管并封头。支管非第三个过流口。")
  assign("geometry", "joint", "采用柔性接头通用波纹。未规定法兰与伸缩节。")
  assign("geometry", "filter coolant-filter", "参照厂商图中的滤杯轮廓。独立排气、排污附件须另建。")
  assign("function", "meter", "厂商图支持串联流量测量。圆内 F 为本库简写，未定测量原理。")
  assign("function", "coil", "工程图可见并列换热单元。空气侧方向和盘管折线为本库画法。")
  assign("function", "evaporator condenser", "冷机冷热两侧分别接管。内部管束与端口位置为示意。")
  assign("function", "tower", "实图可见并联塔及控制点。风机和填料为简化轮廓。")
  assign(
    "function", "exchanger facility-hx coolant-hx", "厂商图仅明确换热功能。板纹与热端口为本库表达，不能认定内部构造。"
  )
  assign("function", "cdu", "厂商样本可见两侧水路及泵组。端口排布和机内简化图为本库定义。")
  assign("function", "tank", "容器轮廓与管线区分。液位线、接口方位、封头按示意。")
  assign("geometry", "breaker", "取交叉和斜触点，按馈电方向转置。未包含极数、漏电保护及整定。")
  assign("geometry", "transformer", "使用相交双圆。绕组接法、中性点及接地方式未指定。")
  assign("geometry", "transformer-dy", "按三角形与星形标注两侧绕组。未声明时钟号、中性点引出或接地。")
  assign("geometry", "earth", "接地以三道递减横线表示。具体保护方式待定。")
  assign("function", "ups", "厂商样本有电源转换、储能与旁路。本符号只表示设备边界。")
  assign("function", "vfd drive speed-drive feedback", "实图有泵组调速和运行反馈。端子和信号方向由各自模型给出。")
  assign("geometry", "PI TI", "现场圆形指示，无盘装分割线。回路位号另填。")
  assign("geometry", "PIC TIC controller", "方框内共享显示或控制功能。输入输出和控制算法须单独确认。")
  assign("function", "PT TT FT LT PS FS", "按仪表功能字母区分测量和开关。本库未指定检测原理和安装等级。")
  assign("function", "PDT differential", "样本的 PDI 支持双引压关系。变送功能、高低侧方向和信号端须由模型定义。")
  assign("function", "fire-main", "原图为消防立管与泵组。监测点及其用途由项目另行定义。")
  assign("geometry", "function", "实图按矩形功能块和有向连线表述。端口位置和依据码为本库定义。")
  assign("project", "bypass", "用连续管段表示解耦，方向随工况。未增加法兰或阀。")
  for key, item in catalog.items():
    if "reference_scope" not in item:
      assign("project", key, "按本库接口及功能独立绘制，暂无同形实图依据。")
