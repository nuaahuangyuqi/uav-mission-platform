"""构建 UMP 评审汇报。先运行 render_figures.py 生成配图。"""
from pathlib import Path

from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Inches, Pt

ASSETS = Path(__file__).resolve().parent
ROOT = ASSETS.parents[1]
OLD_IMAGES = ROOT / "docs/images"
NEW_IMAGES = ASSETS / "images"
OUTPUT = ROOT / "UMP_微内核插件架构与多机场景汇报.pptx"

WIDTH, HEIGHT = 13.333, 7.5
LEFT, RIGHT = 0.53, 12.803
CONTENT = RIGHT - LEFT
NAVY, BLUE, TEAL, GREEN, AMBER = "0F2942", "1D63DC", "0EA5A4", "16A34A", "D97706"
BG, WHITE, EDGE, TEXT, MUTED = "F7F9FC", "FFFFFF", "DCE3EE", "1E293B", "52627A"
BLUE_WASH, TEAL_WASH, GREEN_WASH, AMBER_WASH = "EAF1FE", "E8F7F6", "EAF7EE", "FFF3DF"
GRAY_WASH = "EEF2F7"
FONT, LATIN = "PingFang SC", "Aptos"


def rgb(value: str) -> RGBColor:
    return RGBColor.from_string(value)


def box(slide, x, y, w, h, fill=WHITE, edge=None, *, radius=False):
    kind = MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE
    shape = slide.shapes.add_shape(kind, Inches(x), Inches(y), Inches(w), Inches(h))
    # 默认主题会给形状加投影，这套浅色布局只使用显式定义的填充与边框。
    style = shape._element.find("{http://schemas.openxmlformats.org/presentationml/2006/main}style")
    if style is not None:
        shape._element.remove(style)
    if radius:
        shape.adjustments[0] = 0.12
    shape.fill.solid()
    shape.fill.fore_color.rgb = rgb(fill)
    if edge:
        shape.line.color.rgb = rgb(edge)
        shape.line.width = Pt(1)
    else:
        shape.line.fill.background()
    return shape


def stroke(slide, x1, y1, x2, y2, color=EDGE, weight=1):
    line = slide.shapes.add_connector(
        MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2)
    )
    line.line.color.rgb = rgb(color)
    line.line.width = Pt(weight)


def set_font(font, size, color, bold=False):
    font.name = LATIN
    east_asian = OxmlElement("a:ea")
    east_asian.set("typeface", FONT)
    font._element.append(east_asian)
    font.size = Pt(size)
    font.bold = bold
    font.color.rgb = rgb(color)


def write(frame, value, size, color=TEXT, *, bold=False, align=PP_ALIGN.LEFT, wrap=False):
    frame.clear()
    frame.word_wrap = wrap
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    for index, line in enumerate(value.split("\n")):
        p = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        p.alignment = align
        p.space_before = p.space_after = Pt(0)
        p.line_spacing = 1.12
        run = p.add_run()
        run.text = line
        set_font(run.font, size, color, bold)


def label(slide, value, x, y, w, h, size, color=TEXT, *, bold=False,
          align=PP_ALIGN.LEFT, wrap=False):
    shape = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    write(shape.text_frame, value, size, color, bold=bold, align=align, wrap=wrap)
    return shape


def title(slide, value, x, y, w, h, size=25):
    shape = slide.shapes.title
    shape.left, shape.top, shape.width, shape.height = map(Inches, (x, y, w, h))
    write(shape.text_frame, value, size, NAVY, bold=True)


def base(deck, section, heading, source=""):
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = rgb(BG)
    number = len(deck.slides)
    box(slide, LEFT, 0.31, 0.28, 0.047, TEAL)
    label(slide, section, LEFT + 0.39, 0.228, 9.5, 0.23, 10.5, BLUE, bold=True)
    label(slide, f"{number:02d} / 14", RIGHT - 1, 0.228, 1, 0.23, 10.5, MUTED, align=PP_ALIGN.RIGHT)
    title(slide, heading, LEFT, 0.59, CONTENT, 0.60)
    stroke(slide, LEFT, 1.29, RIGHT, 1.29)
    stroke(slide, LEFT, 7.08, RIGHT, 7.08)
    label(slide, "UMP  /  M1–M22 基线", LEFT, 7.15, 4, 0.18, 9.5, MUTED)
    if source:
        label(slide, source, 4.0, 7.15, RIGHT - 4.0, 0.18, 9.5, MUTED, align=PP_ALIGN.RIGHT)
    return slide


def picture(slide, path, x, y, w, h, *, frame=False):
    if frame:
        box(slide, x, y, w, h, WHITE, EDGE)
        x, y, w, h = x + 0.06, y + 0.06, w - 0.12, h - 0.12
    with Image.open(path) as img:
        pixels_w, pixels_h = img.size
    scale = min(w / pixels_w, h / pixels_h)
    image_w, image_h = pixels_w * scale, pixels_h * scale
    shape = slide.shapes.add_picture(
        str(path), Inches(x + (w - image_w) / 2), Inches(y + (h - image_h) / 2),
        Inches(image_w), Inches(image_h),
    )
    shape.name = path.stem


def note(slide, value):
    assert 80 <= len(value) <= 150, (len(value), value)
    slide.notes_slide.notes_text_frame.text = value


def card(slide, x, y, w, h, heading, detail, color=BLUE):
    box(slide, x, y, w, h, WHITE, EDGE)
    box(slide, x, y, 0.047, h, color)
    label(slide, heading, x + 0.16, y + 0.13, w - 0.32, 0.32, 15, NAVY, bold=True)
    label(slide, detail, x + 0.16, y + 0.51, w - 0.32, h - 0.57, 12.1, MUTED, wrap=True)


def takeaway(slide, value, y, *, fill=BLUE_WASH, color=NAVY):
    box(slide, LEFT, y, CONTENT, 0.49, fill)
    box(slide, LEFT, y, 0.047, 0.49, color)
    label(slide, value, LEFT + 0.16, y + 0.09, CONTENT - 0.32, 0.31, 13.1, color, bold=True)


def tech_map(slide):
    """封面几何装饰使用原生形状，便于更换配色和位置。"""
    x, y, w, h = 8.97, 0.83, 3.80, 4.61
    box(slide, x, y, w, h, NAVY)
    for column in range(1, 10):
        grid_x = x + column * 0.38
        stroke(slide, grid_x, y + 0.15, grid_x, y + h - 0.15, "25435F", 0.55)
    for row in range(1, 12):
        grid_y = y + row * 0.38
        stroke(slide, x + 0.15, grid_y, x + w - 0.15, grid_y, "25435F", 0.55)
    paths = [
        (BLUE, [(0.53, 3.36), (0.53, 1.49), (1.10, 1.49), (1.10, 3.06), (1.62, 3.06), (1.62, 1.18), (2.24, 1.18)]),
        (TEAL, [(0.73, 3.70), (2.20, 3.70), (2.20, 1.87), (2.74, 1.87), (2.74, 3.43), (3.27, 3.43), (3.27, 0.99)]),
    ]
    for color, points in paths:
        for (a, b), (c, d) in zip(points, points[1:]):
            stroke(slide, x + a, y + b, x + c, y + d, color, 2.3)
        for a, b in (points[0], points[-1]):
            marker = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(x + a - 0.058), Inches(y + b - 0.058),
                                            Inches(0.116), Inches(0.116))
            marker.fill.solid()
            marker.fill.fore_color.rgb = rgb(color)
            marker.line.color.rgb = rgb(WHITE)
            marker.line.width = Pt(0.75)
    box(slide, x, y + h, w, 0.08, TEAL)
    box(slide, x, y + h, 1.17, 0.08, BLUE)


def cover(deck):
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = rgb(BG)
    box(slide, 0, 0, WIDTH, 0.095, NAVY)
    box(slide, 0.67, 1.18, 0.52, 0.06, TEAL)
    label(slide, "技术评审  /  M1–M22", 0.67, 1.42, 6.7, 0.30, 13, BLUE, bold=True)
    title(slide, "实验室无人机\n任务规划平台（UMP）", 0.67, 1.99, 8.1, 1.77, 40)
    label(slide, "微内核插件化架构、多机场景扩展边界\n与真机演进路径", 0.69, 4.06, 8.08, 0.80, 20, MUTED)
    tech_map(slide)
    stroke(slide, 0.67, 5.87, 12.77, 5.87)
    label(slide, "UAV MISSION PLATFORM", 0.69, 6.17, 6.2, 0.30, 11, NAVY, bold=True)
    label(slide, "汇报人  __________    实验室  __________", 7.25, 6.12, 5.52, 0.34, 12, MUTED,
          align=PP_ALIGN.RIGHT)
    label(slide, "日期  __________________", 7.25, 6.58, 5.52, 0.30, 12, MUTED, align=PP_ALIGN.RIGHT)
    note(slide, "今天汇报实验室的无人机任务规划平台。我们先看微内核和五类插件各自负责什么，再用双机搜投和六机异构协同说明怎样换场景、怎样读实验数据。最后讨论接入真实飞控时要验证哪些接口，以及实验室可以怎样分阶段推进。")


def design_philosophy(deck):
    slide = base(deck, "设计出发点", "把场景变化收进插件", "依据  docs/ARCHITECTURE.md §1、§4、§6")
    panels = [
        (LEFT, "传统科研平台", "改一项任务会牵动多层", ["算法、飞控、仿真和前端相互依赖", "换场景要重接数据、调度和界面", "安全检查随项目反复编写"], "64748B", GRAY_WASH),
        (6.79, "UMP 微内核", "共用调度、安全校验与接口", ["五类插件按 ABC 接入，启动时扫描", "算法和执行端独立迭代", "JSON Schema 驱动前端配置"], BLUE, BLUE_WASH),
    ]
    for x, caption, heading, items, accent, wash in panels:
        box(slide, x, 1.62, 6.01, 3.69, WHITE, EDGE)
        box(slide, x, 1.62, 6.01, 0.52, wash)
        label(slide, caption, x + 0.20, 1.73, 5.61, 0.26, 13, accent, bold=True)
        label(slide, heading, x + 0.20, 2.40, 5.61, 0.42, 21, NAVY, bold=True)
        for i, item in enumerate(items):
            y = 3.10 + 0.55 * i
            box(slide, x + 0.22, y + 0.09, 0.09, 0.09, accent)
            label(slide, item, x + 0.43, y, 5.24, 0.28, 13, TEXT)
    for i, (heading, detail, color) in enumerate([
        ("任务决策", "编译任务、全局规划", BLUE),
        ("安全调度", "预检、依赖、事件重规划", TEAL),
        ("执行解耦", "仿真和飞控由适配器接入", GREEN),
    ]):
        card(slide, LEFT + i * 4.153, 5.55, 3.967, 1.08, heading, detail, color)
    note(slide, "研究里经常遇到的情况是，换一种任务或规划算法，就要连带改仿真接口、飞控代码和前端。UMP 把任务决策、调度安全和执行接入拆开。插件由后端在启动时发现，表单跟随配置模型生成，所以研究者通常只改与自己场景有关的那一层。")


def architecture(deck):
    slide = base(deck, "总体架构", "微内核、五类插件与独立执行端", "依据  docs/ARCHITECTURE.md §1–2、docs/HANDOFF.md §2")
    picture(slide, OLD_IMAGES / "01_plugin_kernel_architecture.png", LEFT, 1.55, 8.26, 5.23, frame=True)
    items = [
        (1.35, "6 个通用模块", "注册、校验、调度、世界状态、\n事件总线、统一时钟", BLUE),
        (1.19, "5 类 ABC 插件", "Task、Planner、Skill、\nMonitor、Drone", TEAL),
        (2.19, "6 条解耦红线", "仿真物理隔离／内核仅依赖 ABC\n任务统一 ENU／统一抽象时钟\n快照与原子增量／前端 Schema 驱动", GREEN),
    ]
    y = 1.55
    for height, heading, detail, color in items:
        card(slide, 9.02, y, 3.78, height, heading, detail, color)
        y += height + 0.25
    label(slide, "M22 默认预算  初始规划 15 s／在线重规划 5 s", LEFT + 0.04, 6.84, 8.20, 0.18, 10, MUTED)
    note(slide, "平台运行时分为控制台、FastAPI 后端和独立执行端。图里圈出的六个核心模块负责通用工作，五类插件通过抽象接口参与。两端通信走协议。任务内部统一用 ENU 和逻辑时钟，世界状态以只读快照提供给插件，所有写入经过原子增量。")


def plugin_contracts(deck):
    slide = base(deck, "插件契约", "五类插件接口与表单生成", "依据  docs/PLUGINS.md §1、docs/ARCHITECTURE.md §6")
    picture(slide, NEW_IMAGES / "fig01_five_plugin_slots.png", LEFT, 1.55, CONTENT, 4.38)
    takeaway(slide, "提供插件清单与 Pydantic v2 模型，重启后端即可装载并生成配置表单。", 6.10)
    label(slide, "地图从 Schema 识别可绘制的 ENU 字段，点选结果回填到同一份配置。", LEFT + 0.15,
          6.68, CONTENT - 0.3, 0.25, 11, MUTED)
    note(slide, "这一页把五种接口放在一条链上。任务插件给出任务定义，规划器生成图，技能插件负责复合动作展开，适配器执行并回报，监控器把观测转成增量和事件。配置这边只要在清单和模型里写好参数与中文说明，重启后端后，控制台就会按 Schema 出表单。")


def lifecycle(deck):
    slide = base(deck, "核心机制  /  1", "任务生命周期与事件闭环", "依据  docs/ARCHITECTURE.md §3.4–3.6、docs/HANDOFF.md §3")
    picture(slide, OLD_IMAGES / "02_mission_lifecycle_sequence.png", LEFT, 1.49, 7.64, 5.42, frame=True)
    steps = [
        ("01", "发射前静态三检", "空间几何、技能与载荷、机群就绪", BLUE),
        ("02", "并发推进 DAG", "初始图校验通过后按依赖下发", BLUE),
        ("03", "双通道感知", "周期 tick 巡检与载荷包回调", TEAL),
        ("04", "原子回写与安全处置", "WorldStore 合并 KBDelta\n异常按策略中止或拒绝补丁", AMBER),
    ]
    stroke(slide, 8.61, 1.84, 8.61, 5.98, EDGE, 2)
    for index, (number, heading, detail, color) in enumerate(steps):
        y = 1.68 + index * 1.31
        box(slide, 8.36, y + 0.15, 0.50, 0.40, color)
        label(slide, number, 8.36, y + 0.18, 0.50, 0.32, 12, WHITE, bold=True, align=PP_ALIGN.CENTER)
        label(slide, heading, 9.01, y + 0.04, 3.79, 0.36, 15.5, NAVY, bold=True)
        label(slide, detail, 9.01, y + 0.48, 3.79, 0.40, 12.3, MUTED, wrap=True)
    label(slide, "M22 默认预算  初始规划 15 s／在线重规划 5 s", 8.36, 6.68, 4.44, 0.24, 10.4, MUTED)
    note(slide, "执行前先检查几何、同机技能与载荷匹配和机群就绪，初始图也要校验。执行中既按周期巡检，又接收载荷包。状态写入经过 KBDelta，事件可以触发重规划。规划超时和异常交给隔离策略处理，平台可安全中止，在线补丁也可按策略拒绝。")


def replanning(deck):
    slide = base(deck, "核心机制  /  2", "并发 DAG、任务回环与在线重规划", "依据  docs/ARCHITECTURE.md §3.6、docs/HANDOFF.md §3")
    picture(slide, OLD_IMAGES / "03_plan_graph_and_replan_patch.png", LEFT, 1.56, 8.33, 4.99, frame=True)
    for index, (heading, detail, color) in enumerate([
        ("跨机依赖屏障", "depends_on 同步不同无人机。\n同一架机的动作严格排序。", BLUE),
        ("持续任务回环", "loop_target_node_id 指向循环起点，支持持续巡逻。", TEAL),
        ("乐观锁在线改图", "GraphPatch 过期就重算。\n确认刹停后接管，按断点续扫。", AMBER),
    ]):
        card(slide, 9.08, 1.56 + index * 1.45, 3.72, 1.30, heading, detail, color)
    label(slide, "GraphPatch 携带 base_version，调度器校验候选图后再提交。", LEFT + 0.06,
          6.63, CONTENT - 0.12, 0.25, 10, MUTED)
    note(slide, "多机可以并行推进，同一架机只能按顺序拿到动作。跨机依赖可以让投送机等侦察机查证，回环边则让巡逻重复执行。事件到来时，规划器提交带图版本的补丁。版本已变化就重算，有动作需要抢占时先等刹停确认，再从已有断点续扫。")


def skill_and_remote(deck):
    slide = base(deck, "核心机制  /  3", "原生动作、L0 微步与独立规划器", "依据  docs/PLUGINS.md §1.3、docs/开发示例_物资投送.md §4、§6")
    picture(slide, OLD_IMAGES / "04_skill_native_vs_fallback_resume.png", LEFT, 1.56, 8.26, 4.34, frame=True)
    for index, (heading, detail, color) in enumerate([
        ("复合技能降级", "展开 L0 微步，保留 resume_from 续跑", BLUE),
        ("原生动作直通", "已有投放可直通。喷洒由执行端实现并上报后接入，坐标递归转换。", TEAL),
        ("独立 HTTP 规划器", "C++／ROS 2、Gurobi／OR-Tools、LLM 可按契约包装接入。", AMBER),
    ]):
        card(slide, 9.02, 1.56 + index * 1.48, 3.78, 1.34, heading, detail, color)
    takeaway(slide, "runtime: http 仅面向规划器，服务提供 /schema、/plan、/replan。", 6.22)
    note(slide, "执行端支持的动作直接下发，例如已经验证过的切绳投放。像视觉扫描这样的复合动作，可以展开成基础微步并记录断点。喷洒属于可扩展的执行端动作。规划算法也可以放在独立进程，按三个 HTTP 接口接入，由平台继续校验输出图。")


def capability(deck):
    slide = base(deck, "扩展边界", "只靠插件能扩展到哪里？", "依据  docs/ARCHITECTURE.md §1–4、docs/PLUGINS.md §3")
    picture(slide, NEW_IMAGES / "fig02_plugin_capability_envelope.png", LEFT, 1.58, CONTENT, 3.56)
    for index, (heading, detail, accent) in enumerate([
        ("课题逻辑换插件", "六类通用原语支撑任务级组合", GREEN),
        ("换执行端时接适配器", "沿用任务侧契约和界面", BLUE),
        ("实时控制留在机载端", "姿态、局部避障和紧耦合编队", "68788D"),
    ]):
        card(slide, LEFT + index * 4.153, 5.42, 3.967, 1.17, heading, detail, accent)
    note(slide, "判断一个想法能不能只写插件，先看能否用任务项、依赖图、事件补丁、状态增量、微步和校验来表达。再看无人机有没有所需的原生动作与载荷。高频姿态控制、局部避障和毫秒级紧耦合编队由机载侧承担，平台负责全局任务决策。")


def cargo_case(deck):
    slide = base(deck, "仿真实证  /  1", "40×40 米复杂障碍区自动搜投", "依据  docs/HANDOFF.md §5–6、docs/开发示例_物资投送.md §1、§4")
    picture(slide, OLD_IMAGES / "06_cargo_delivery_case_overview.png", LEFT, 1.58, 7.73, 4.76, frame=True)
    x, w = 8.49, 4.31
    box(slide, x, 1.58, w, 1.23, GREEN_WASH)
    label(slide, "−45.8%", x + 0.16, 1.72, 1.92, 0.48, 28, GREEN, bold=True)
    label(slide, "97.47%", x + 2.18, 1.72, 1.94, 0.48, 28, GREEN, bold=True)
    label(slide, "双机搜索回放完成时间", x + 0.16, 2.29, 1.92, 0.28, 10.5, NAVY)
    label(slide, "双机地面净空覆盖率", x + 2.18, 2.29, 1.94, 0.28, 10.5, NAVY)
    table = slide.shapes.add_table(3, 3, Inches(x), Inches(2.96), Inches(w), Inches(1.28)).table
    for column, width in zip(table.columns, (0.91, 1.52, 1.88)):
        column.width = Inches(width)
    data = [
        ("编组", "起飞至着陆", "地面净空覆盖"),
        ("单机", "538.1 s", "97.00%"),
        ("双机", "291.9 s", "97.47%"),
    ]
    for row_index, values in enumerate(data):
        for col_index, value in enumerate(values):
            cell = table.cell(row_index, col_index)
            cell.fill.solid()
            cell.fill.fore_color.rgb = rgb(TEAL_WASH if row_index == 0 else WHITE)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.margin_top = cell.margin_bottom = 0
            borders = cell._tc.get_or_add_tcPr()
            for index, side in enumerate(("lnL", "lnR", "lnT", "lnB")):
                border = OxmlElement(f"a:{side}")
                border.set("w", "12700")
                fill = OxmlElement("a:solidFill")
                color = OxmlElement("a:srgbClr")
                color.set("val", EDGE)
                fill.append(color)
                border.append(fill)
                borders.insert(index, border)
            write(cell.text_frame, value, 11.2, NAVY, bold=row_index != 1, align=PP_ALIGN.CENTER)
    card(slide, x, 4.48, w, 1.86, "独立 PyBullet 自动闭环",
         "RGB-D 发现、绕障抵近、切绳落体命中\n确认落箱后返航", TEAL)
    takeaway(slide, "以自包含业务插件接入自动搜投，内核与前端零改动。", 6.50, fill=TEAL_WASH)
    note(slide, "这个例子里，RGB-D 先发现投放区，规划器再绕障抵近，执行端悬停切绳，箱体落地确认后返航。右侧数字来自同场地、同相机参数和同扫描高度的单机与双机搜索回放，计时到最后一架着陆。自动投送闭环由另一项无头联调验证。")


def recon_case(deck):
    slide = base(deck, "仿真实证  /  2", "六机异构协同：侦察、补看、查证、投送", "依据  docs/HANDOFF.md §3、§5–6（M17、M21、M21_FIX1）")
    picture(slide, NEW_IMAGES / "fig03_recon_delivery_6uav_workflow.png", LEFT, 1.53, CONTENT, 4.12)
    badges = [
        ("64×64 m", "搜索区", BLUE_WASH),
        ("17 障碍", "场地布置", BLUE_WASH),
        ("4 侦察 ＋ 2 投送", "异构编组", TEAL_WASH),
        ("−36.28%", "四机 L1 扫描航程", GREEN_WASH),
        ("0.304 s", "初始规划用时", GREEN_WASH),
    ]
    for index, (value, unit, fill) in enumerate(badges):
        x = LEFT + index * 2.47
        box(slide, x, 5.77, 2.39, 0.64, fill)
        label(slide, value, x, 5.82, 2.39, 0.30, 15.4, NAVY, bold=True, align=PP_ALIGN.CENTER)
        label(slide, unit, x, 6.15, 2.39, 0.17, 9.5, MUTED, align=PP_ALIGN.CENTER)
    takeaway(slide, "▶︎  现场演示可切换到控制台，点击「加载回放」打开离线 JSON，逐步查看。", 6.52,
             fill=AMBER_WASH)
    note(slide, "四架相机机分区扫线，系统根据三维遮挡和联合视野安排补看。侦察机生成并完成查证节点后，投送机才能执行投放，等待关系直接写在依赖图里。航程缩短是四架侦察机的扫描对照，零点三零四秒是初始求解实测。现场可用控制台加载回放演示。")


def scenarios(deck):
    slide = base(deck, "场景拓展方案", "六类典型多机场景的插件组合", "方案示例  复用 docs/ARCHITECTURE.md §3、docs/PLUGINS.md §1–3 所列契约")
    picture(slide, NEW_IMAGES / "fig04_multi_uav_scenario_matrix.png", LEFT, 1.47, CONTENT, 4.92)
    takeaway(slide, "沿用同一微内核与控制台，按场景组装任务、规划、技能、监控和适配器。", 6.52)
    note(slide, "这六格是场景扩展示例。能源巡检用航廊和点位，园区安防可用循环巡逻加报警插入，物流用动态合单和跨机依赖，测绘用覆盖反馈补拍。热像、喷洒和重建等能力要由相应传感器、执行端或独立服务提供，平台沿用现有接口编排任务。")


def engineering(deck):
    slide = base(deck, "插件开发", "从插件清单到独立仿真验收", "依据  docs/PLUGINS.md §3、docs/HANDOFF.md §2–3、docs/SYSTEM_CONFIG.md")
    steps = [
        ("01", "写清单", "plugin.yaml", BLUE, BLUE_WASH),
        ("02", "实现契约", "Pydantic v2 与 ABC", BLUE, BLUE_WASH),
        ("03", "重启并注册", "前端自动生成表单", TEAL, TEAL_WASH),
        ("04", "跑独立仿真", "闭环与诊断验收", GREEN, GREEN_WASH),
    ]
    for index, (number, heading, detail, accent, wash) in enumerate(steps):
        x = LEFT + index * 3.13
        box(slide, x, 1.66, 2.88, 1.70, WHITE, EDGE)
        box(slide, x + 0.17, 1.83, 0.45, 0.34, wash)
        label(slide, number, x + 0.17, 1.86, 0.45, 0.26, 11, accent, bold=True, align=PP_ALIGN.CENTER)
        label(slide, heading, x + 0.17, 2.29, 2.53, 0.29, 16, NAVY, bold=True)
        label(slide, detail, x + 0.17, 2.76, 2.53, 0.29, 12.5, MUTED)
        if index < 3:
            label(slide, "›", x + 2.90, 2.30, 0.20, 0.27, 19, BLUE, bold=True, align=PP_ALIGN.CENTER)
    label(slide, "工程底座", LEFT, 3.67, 5, 0.37, 16, NAVY, bold=True)
    supports = [
        ("四层日志与一键诊断", "diagnose_run.py 按 cmd_id 关联任务与执行端日志", BLUE),
        ("时间轴与离线档案", "在线回看、步进，保存单文件 JSON 供离线回放", TEAL),
        ("分阶段超时配置", "ump.yaml 单独配置初始规划、重规划与刹停预算", AMBER),
        ("SQLite 与坏插件隔离", "恢复地图、机群档案与历史摘要，健康探针报告加载失败", GREEN),
    ]
    for index, (heading, detail, color) in enumerate(supports):
        x = LEFT + (index % 2) * 6.25
        y = 4.17 + (index // 2) * 1.28
        card(slide, x, y, 6.02, 1.13, heading, detail, color)
    note(slide, "开发分四步，写清单、实现接口和配置模型、重启注册、到独立仿真里跑通。出问题时可以用时间轴回看，或拿指令编号串起不同层的日志。初始规划和在线重规划可分别设预算。SQLite 保存地图、机群档案和历史摘要，方便下次启动恢复。")


def real_drone(deck):
    slide = base(deck, "下一步计划", "PX4 与大疆工业机的真机接入路线", "依据  plugins/drones/README.md、docs/HANDOFF.md §3（M4 准入）")
    label(slide, "适配器与坐标边界", LEFT + 0.11, 1.55, 5.46, 0.32, 15, NAVY, bold=True)
    label(slide, "四阶段台架与飞行验证", 6.25, 1.55, 6.55, 0.32, 15, NAVY, bold=True)
    picture(slide, OLD_IMAGES / "05_drone_adapter_coordinate_boundary.png", LEFT, 1.99, 5.46, 3.41, frame=True)
    picture(slide, NEW_IMAGES / "fig05_real_drone_roadmap.png", 6.20, 1.91, 6.60, 3.59)
    takeaway(slide, "以独立 DronePlugin 接入并通过 8 项准入，上层任务、规划、监控和控制台沿用现有契约。",
             5.73, fill=BLUE_WASH)
    box(slide, LEFT, 6.33, CONTENT, 0.52, WHITE, EDGE)
    label(slide, "对接确认项", LEFT + 0.15, 6.44, 1.55, 0.27, 12.3, BLUE, bold=True)
    label(slide, "控制链路　／　定位基准　／　中断刹停　／　遥控接管优先级",
          LEFT + 1.73, 6.43, CONTENT - 1.88, 0.30, 12.8, NAVY, bold=True)
    note(slide, "真机路线先做适配器和仿真准入，再做地面无桨的硬件联调，之后才做单机和多机实飞。跟硬件团队先约定控制权、定位基准、停止回执和遥控接管顺序。只要飞控和载荷能交付同样的能力与数据契约，上层任务、规划、监控和控制台就能复用。")


def closing(deck):
    slide = base(deck, "总结与交流", "架构结论与下一步", "实验室无人机任务规划平台")
    for index, (count, heading, detail, accent, wash) in enumerate([
        ("01", "微内核强解耦", "统一安全校验、调度和事件流", BLUE, BLUE_WASH),
        ("02", "业务插件可组合", "双机搜投和六机协同复用同一底座", TEAL, TEAL_WASH),
        ("03", "真机沿适配器迁移", "从仿真准入逐步推进至多机实飞", GREEN, GREEN_WASH),
    ]):
        y = 1.64 + index * 1.10
        box(slide, 2.14, y, 9.05, 0.92, WHITE, EDGE)
        box(slide, 2.34, y + 0.19, 0.56, 0.55, wash)
        label(slide, count, 2.34, y + 0.26, 0.56, 0.38, 14, accent, bold=True, align=PP_ALIGN.CENTER)
        label(slide, heading, 3.12, y + 0.28, 2.72, 0.39, 16.5, NAVY, bold=True)
        label(slide, detail, 5.99, y + 0.28, 4.98, 0.39, 13.1, MUTED)
    box(slide, 2.14, 5.31, 9.05, 1.39, NAVY)
    box(slide, 2.14, 5.31, 0.065, 1.39, TEAL)
    label(slide, "演示与交流（Q&A）", 2.14, 5.56, 9.05, 0.50, 24, WHITE, bold=True, align=PP_ALIGN.CENTER)
    label(slide, "谢谢", 2.14, 6.15, 9.05, 0.27, 12, "C3D6EB", align=PP_ALIGN.CENTER)
    note(slide, "最后用三句话收束。第一，调度和安全检查集中在微内核。第二，双机自动搜投和六机异构协同表明业务流程可以用插件组合。第三，真机接入沿用适配器边界，按台架和实飞阶段验证。接下来可以用回放展示任务，也可以讨论实验室的硬件接入条件。")


def main() -> None:
    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(WIDTH), Inches(HEIGHT)
    deck.core_properties.title = "实验室无人机任务规划平台（UMP）"
    deck.core_properties.subject = "微内核插件化架构、多机场景扩展边界与真机演进路径"
    deck.core_properties.author = "UMP 实验室"
    slides = (
        cover, design_philosophy, architecture, plugin_contracts, lifecycle, replanning,
        skill_and_remote, capability, cargo_case, recon_case, scenarios, engineering,
        real_drone, closing,
    )
    for build in slides:
        build(deck)
    deck.save(OUTPUT)
    print(OUTPUT)


if __name__ == "__main__":
    main()
