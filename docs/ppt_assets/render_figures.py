"""用本机 Chrome 将五张 HTML/SVG 信息图导出为 2× PNG。"""
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

ASSETS = Path(__file__).resolve().parent
ROOT = ASSETS.parents[1]
CHROME = os.environ.get(
    "UMP_PPT_CHROME", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
)

CSS = """
* {box-sizing:border-box}
:root {--navy:#0F2942;--blue:#1D63DC;--teal:#0EA5A4;--green:#16A34A;
       --amber:#D97706;--bg:#F7F9FC;--edge:#DCE3EE;--body:#1E293B;--muted:#52627A}
body {margin:0;background:var(--bg);color:var(--body);font:18px/1.42
      'PingFang SC','Hiragino Sans GB','STHeiti','Microsoft YaHei',sans-serif}
main {height:100vh;display:flex;flex-direction:column;gap:14px;padding:12px}
h2,h3,p {margin:0}
h2 {font-size:26px;line-height:1.15;color:var(--navy);letter-spacing:-.45px}
h3 {font-size:21px;line-height:1.20;color:var(--navy)}
p {color:var(--muted)}
code {font-family:Menlo,Consolas,monospace;font-size:.78em;letter-spacing:-.35px}
.panel {background:#fff;border:1px solid var(--edge);border-radius:10px}
.tone {--accent:var(--blue);--wash:#EAF1FE}
.teal {--accent:var(--teal);--wash:#E8F7F6}
.green {--accent:var(--green);--wash:#EAF7EE}
.amber {--accent:var(--amber);--wash:#FFF3DF}
.gray {--accent:#68788D;--wash:#EEF2F7}
.kicker {color:var(--accent);font-size:14px;font-weight:700;letter-spacing:1.6px}
.pill {font-size:14px;font-weight:650;color:var(--navy);background:var(--wash);
       border-radius:5px;padding:5px 9px;white-space:nowrap}
.note {font-size:15px;color:var(--muted)}
.arrow {align-self:center;color:var(--blue);font-size:23px;font-weight:700;text-align:center}
"""


def page(body: str, css: str = "") -> str:
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <style>{CSS}{css}</style><main>{body}</main></html>"""


def slot_figure() -> str:
    slots = [
        ("Task", "编译任务、评估目标", "compile_mission(config, frame, drone_ids)", "evaluate_goal(mission, kb)", "MissionIR"),
        ("Planner", "生成初始图和增量补丁", "plan(mission, kb, config)", "replan(mission, kb, event, active_graph, config)", "PlanGraph / GraphPatch"),
        ("Skill", "复合技能降级与续扫", "compile_fallback(params, drone_state, resume_from=None)", "build_progress_delta(…)", "L0 微步 / KBDelta"),
        ("Drone", "指令、遥测与坐标转换", "execute_skill(cmd_id, skill_name, params, progress_cb)", "cancel_skill(cmd_id, timeout_sec=3.0)", "DroneState / 载荷包"),
        ("Monitor", "处理周期巡检与载荷包", "on_world_tick(kb, config)", "on_payload_packet(drone_id, packet, kb, config)", "KBDelta / SystemEvent"),
    ]
    cards = []
    for role, purpose, first, second, output in slots:
        tone = "tone" if role in {"Task", "Planner"} else "teal"
        first = first.replace("(", "(<wbr>", 1)
        second = second.replace("(", "(<wbr>", 1)
        cards.append(f"""<article class="slot panel {tone}"><h2>{role}</h2><p>{purpose}</p>
        <div class="methods"><code>{first}</code><code>{second}</code></div><b class="pill">{output}</b></article>""")
    chain = '<div class="arrow">›</div>'.join(cards)
    return page(f"""
    <div class="chain">{chain}</div>
    <div class="feedback panel"><b>反馈给内核</b><span><code>KBDelta</code> 由 WorldStore 原子合并</span>
    <span><code>SystemEvent</code> 经 EventBus 触发重规划</span></div>
    <div class="schema panel"><b>配置与标绘</b><span>Pydantic v2<br>＋ plugin.yaml</span><i>›</i>
    <span>PluginRegistry<br>启动扫描</span><i>›</i><span><code>GET /api/plugins</code><br>config_json_schema</span><i>›</i>
    <span>@rjsf/core<br>中文表单与 ENU 字段标绘</span></div>
    """, """
    main {padding:13px 10px;gap:13px}
    .chain {display:grid;grid-template-columns:1fr 18px 1.06fr 18px 1fr 18px 1.12fr 18px 1fr;
            flex:1;min-height:0}
    .slot {min-width:0;border-top:4px solid var(--accent);padding:15px 12px 12px;display:flex;
           flex-direction:column;align-items:flex-start;gap:8px}
    .slot p {font-size:16px;font-weight:550}
    .methods {display:flex;flex:1;flex-direction:column;justify-content:flex-start;gap:10px;
              padding-top:5px;width:100%}
    .methods code {display:block;line-height:1.4;color:var(--navy);font-size:13px}
    .feedback,.schema {display:flex;align-items:center;padding:10px 18px;gap:18px;flex-shrink:0}
    .feedback {background:#E8F7F6;font-size:17px;justify-content:space-between}
    .feedback b,.schema b {white-space:nowrap;color:var(--navy)}
    .schema {display:grid;grid-template-columns:106px 1fr 12px 1fr 12px 1.14fr 12px 1.64fr;
             gap:10px;font-size:16px}
    .schema span {line-height:1.35}
    .schema i {color:var(--blue);font-size:22px;font-style:normal;font-weight:bold}
    """)


def envelope_figure() -> str:
    layers = [
        ("green", "01 纯插件可扩展", "新增任务、算法、复合技能与监控",
         "同一微内核与控制台", ["任务 IR", "依赖 DAG／回环", "事件与图补丁", "只读快照／增量", "L0 微步／续扫", "能力匹配／校验"]),
        ("tone", "02 执行端适配", "通过 DronePlugin 接入不同执行端",
         "上层任务逻辑与界面复用", ["通信协议", "ENU 双向对齐", "原生技能与载荷上报"]),
        ("gray", "03 机载控制边界", "飞控与机载模块承担实时控制",
         "高频控制示例 50–200 Hz", ["姿态控制", "局部避障", "毫秒级紧耦合编队"]),
    ]
    rows = []
    for tone, label, title, desc, tags in layers:
        chips = "".join(f'<b class="pill">{tag}</b>' for tag in tags)
        rows.append(f"""<section class="layer panel {tone}"><div><div class="kicker">{label}</div>
        <p>{desc}</p></div><div><h2>{title}</h2><div class="tags">{chips}</div></div></section>""")
    return page("".join(rows), """
    main {gap:10px;padding:10px}
    .layer {display:grid;grid-template-columns:245px minmax(0,1fr);gap:20px;
            flex:1;align-items:center;border-left:6px solid var(--accent);padding:10px 17px}
    .layer:first-child {flex:1.18}
    .layer .kicker {font-size:20px;letter-spacing:.15px;color:var(--navy)}
    .layer p {font-size:16px;margin-top:4px}
    .layer h2 {font-size:21px}
    .tags {display:flex;gap:8px;margin-top:8px}
    """)


def recon_map() -> str:
    scene_path = ROOT / "simulators/pybullet_multirotor_sim/scenes/recon_delivery_64x64.json"
    scene = json.loads(scene_path.read_text(encoding="utf-8"))
    obstacles = []
    for obstacle in scene["obstacles"]:
        points = " ".join(f"{x},{-y}" for x, y in obstacle["polygon"])
        obstacles.append(f'<polygon points="{points}"/>')
    return f"""<svg viewBox="-34 -34 68 68" role="img" aria-label="64×64 米搜索区内的 17 个障碍物">
    <defs><pattern id="grid" patternUnits="userSpaceOnUse" width="8" height="8">
    <path d="M8 0 H0 V8" fill="none" stroke="#8AABC5" stroke-width=".19"/></pattern></defs>
    <rect x="-32" y="-32" width="64" height="64" rx="1.5" fill="#EDF5FC" stroke="#A6BFDA" stroke-width=".45"/>
    <rect x="-32" y="-32" width="64" height="64" fill="url(#grid)"/>
    <g fill="#68829A" stroke="#45617B" stroke-width=".21">{''.join(obstacles)}</g>
    <path d="M-30 -26 V-30 L-31.1 -28.7 M-30 -30 L-28.9 -28.7" stroke="#1D63DC"
    stroke-width=".42" fill="none" stroke-linecap="round"/>
    </svg>"""


def recon_figure() -> str:
    steps = [
        ("tone", "01 分区侦察", "4 架相机机并行扫线", "净空面积加权切分，按航路代价指派。"),
        ("teal", "02 盲区补看", "3D 视线判断与 NBV", "融合多机视野，漏看的区域交给监控再次触发。"),
        ("amber", "03 目标查证", "新观测生成查证节点", "侦察机绕障抵近，完成查证后释放跨机依赖。"),
        ("green", "04 物资投送", "2 架投送机按需接单", "可提前进场，投放节点等待查证后执行。"),
    ]
    cards = "".join(f"""<article class="panel step {tone}"><span class="kicker">{label}</span>
        <h3>{title}</h3><p>{body}</p></article>""" for tone, label, title, body in steps)
    return page(f"""
    <figure class="panel map">{recon_map()}<figcaption><b>64×64 m</b> 搜索区 · 17 障碍</figcaption></figure>
    <div class="workflow"><div class="fleet panel"><b>4 架侦察机 <code>rgbd_camera</code></b>
    <b>2 架投送机 <code>cargo_dropper</code></b></div>
    <div class="steps">{cards}</div>
    <div class="gate panel"><strong>跨机 depends_on</strong><span>查证节点成功才放行 <code>DROP_PAYLOAD</code></span></div>
    <div class="metrics"><span>四机 L1 扫线航程 <b>−36.28%</b> <small>1589.90 → 1013.15 m</small></span>
    <span>初始 <code>plan()</code> <b>0.304 s</b></span></div></div>
    """, """
    main {display:grid;grid-template-columns:335px 1fr;gap:14px;padding:10px}
    .map {margin:0;display:flex;flex-direction:column;padding:8px 10px 12px;justify-content:center}
    .map svg {display:block;width:100%;height:auto}
    .map figcaption {font-size:16px;text-align:center;color:var(--muted)}
    .map figcaption b {color:var(--navy)}
    .workflow {display:flex;flex-direction:column;gap:9px}
    .fleet,.gate,.metrics {display:flex;justify-content:space-between;align-items:center;
                           gap:8px;padding:9px 13px;font-size:16px}
    .fleet code {margin-left:4px;color:#12697A}
    .steps {display:grid;grid-template-columns:1fr 1fr;grid-template-rows:1fr 1fr;flex:1;gap:8px}
    .step {padding:10px 12px;border-left:4px solid var(--accent)}
    .step h3 {margin:3px 0;font-size:20px}
    .step p {font-size:15px}
    .gate {background:#FFF3DF;justify-content:flex-start;gap:12px}
    .metrics {background:#EAF7EE;border-radius:8px;font-size:15px}
    .metrics b {color:#13803A;font-size:19px;margin-left:3px}
    .metrics small {color:var(--muted);margin-left:6px}
    """)


def scenarios_figure() -> str:
    scenarios = [
        ("tone", "能源基建巡检", "航廊任务＋巡检规划＋点位技能", "异常识别交给巡检监控", "空间项、依赖 DAG、事件重规划"),
        ("teal", "应急搜救与火情追踪", "分区搜救任务＋协同搜索规划", "热源追踪监控＋热像适配", "动态目标、任务优先级、GraphPatch"),
        ("tone", "园区安防接力与报警核查", "巡逻任务＋接力规划＋核查技能", "报警监控触发跨机核查", "回环、跨机依赖、抢占续跑"),
        ("green", "精准农业普查与变量喷洒", "田块任务＋分区规划＋病斑监控", "喷洒为执行端原生技能", "载荷匹配、面积任务、原生透传"),
        ("amber", "智能物流动态合单配送", "订单任务＋动态合单规划＋送达监控", "按需对接货箱与卸载机构", "动态插单、版本补丁、跨机依赖"),
        ("teal", "多机 3D 重建与 NBV 补拍", "测绘任务＋NBV 规划＋覆盖监控", "采集技能对接独立重建服务", "覆盖快照、事件补拍、依赖 DAG"),
    ]
    cards = "".join(f"""<article class="panel scenario {tone}"><h2>{title}</h2>
    <div><b>插件组合</b><p>{plugins}<br>{equipment}</p></div>
    <div class="reuse"><b>复用原语</b><p>{primitives}</p></div></article>"""
    for tone, title, plugins, equipment, primitives in scenarios)
    return page(cards, """
    main {display:grid;grid-template-columns:repeat(3,1fr);grid-template-rows:repeat(2,1fr);
          gap:12px;padding:10px}
    .scenario {display:flex;flex-direction:column;gap:12px;padding:15px 16px 12px;
               border-top:4px solid var(--accent)}
    .scenario h2 {font-size:23px}
    .scenario p {font-size:17px;margin-top:3px}
    .scenario b {font-size:14px;color:#25435E}
    .reuse {border-top:1px solid var(--edge);padding-top:8px;margin-top:auto}
    """)


def roadmap_figure() -> str:
    steps = [
        ("tone", "01", "链路选型与 SITL", "接入适配器，跑通 8 项准入门禁"),
        ("teal", "02", "地面无桨联调", "HIL 验证动捕／RTK 对齐和遥控接管"),
        ("amber", "03", "单机实飞标定", "在小空域标定五项 L0 基础原语"),
        ("green", "04", "多机分层协同", "复用上层插件，接入真实视觉回传"),
    ]
    cards = "".join(f"""<article class="panel stage {tone}"><b>{step}</b><div>
        <h3>{title}</h3><p>{detail}</p></div></article>""" for tone, step, title, detail in steps)
    return page(f"""
    <div class="stages">{cards}</div>
    <div class="compare panel"><div><h3>PX4</h3><p>MAVSDK ／ MAVLink<br>先做 SITL，统一 NED 与 ENU</p></div>
    <div><h3>大疆工业机</h3><p>按机型核对 PSDK ／机载桥接<br>确认控制权、定位与载荷能力</p></div></div>
    """, """
    main {gap:12px;padding:10px}
    .stages {display:grid;grid-template-columns:1fr 1fr;grid-template-rows:1fr 1fr;gap:10px;flex:1}
    .stage {padding:13px 11px;display:flex;gap:10px;align-items:flex-start;
            border-top:4px solid var(--accent)}
    .stage > b {border-radius:6px;padding:3px 6px;background:var(--wash);
                color:var(--navy);font-size:18px}
    .stage h3 {font-size:21px;padding-top:2px}
    .stage p {font-size:16px;margin-top:5px}
    .compare {display:grid;grid-template-columns:1fr 1fr;padding:11px 14px}
    .compare div+div {border-left:1px solid var(--edge);padding-left:16px}
    .compare h3 {font-size:19px}
    .compare p {font-size:15px;margin-top:5px}
    """)


FIGURES = (
    ("fig01_five_plugin_slots.png", 1200, 428, slot_figure),
    ("fig02_plugin_capability_envelope.png", 1200, 342, envelope_figure),
    ("fig03_recon_delivery_6uav_workflow.png", 1200, 398, recon_figure),
    ("fig04_multi_uav_scenario_matrix.png", 1200, 468, scenarios_figure),
    ("fig05_real_drone_roadmap.png", 700, 380, roadmap_figure),
)


def main() -> None:
    output = ASSETS / "images"
    output.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="ump-ppt-chrome-") as tmp:
        work = Path(tmp)
        for name, width, height, figure in FIGURES:
            source = work / "figure.html"
            source.write_text(figure(), encoding="utf-8")
            target = output / name
            subprocess.run(
                [
                    CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                    "--no-first-run", "--no-default-browser-check",
                    f"--user-data-dir={work / 'profile'}",
                    f"--screenshot={target}", f"--window-size={width},{height}",
                    "--force-device-scale-factor=2", source.as_uri(),
                ],
                check=True,
            )


if __name__ == "__main__":
    main()
