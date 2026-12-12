"""NX12 AI electrode-splitting core.

Pure-Python core (no NXOpen import) so it can be tested outside NX and reused
by both the external panel and the in-NX journal.

What v0.1 actually does:
  * analyses faces (from NX) or triangles (from an STL preview file)
  * groups faces that can plausibly be burned by one electrode
    (same discharge direction, close together, within a max size)
  * sizes a standard blank + base for each group, with spark-gap,
    clearance and rough/finish quantities
  * parses Chinese requirements and answers simple chat questions
  * optionally asks an OpenAI-compatible LLM for *parameters only*;
    the reply is validated/clamped locally and never executed as code

It does NOT claim to produce a finished, spark-offset electrode solid.
That step (extract face -> extend -> solidify -> offset) runs inside NX
and must be verified on the user's NX12 install with a real part.
"""
from __future__ import annotations

import json
import math
import re
import struct
import urllib.request
from dataclasses import dataclass, field, asdict
from pathlib import Path


# ---------------------------------------------------------------- data model
@dataclass
class FaceInfo:
    face_id: str
    area: float
    centroid: tuple          # (x, y, z) mm
    normal: tuple            # unit-ish (x, y, z)
    bbox: tuple              # (xmin, ymin, zmin, xmax, ymax, zmax)
    face_type: str = "planar"


@dataclass
class Params:
    material: str = "石墨"            # 石墨 / 紫铜
    spark_gap_rough: float = 0.225    # 单边火花位: 标准精公0.075+0.15
    spark_gap_fine: float = 0.075
    rough_qty: int = 1
    fine_qty: int = 1
    base_height: float = 10.0         # 基准台高度
    clearance_height: float = 5.0     # 避空高度
    blank_margin: float = 3.0         # 毛坯单边余量
    max_electrode_xy: float = 80.0    # 单个电极最大 XY 尺寸, 超过自动拆分
    merge_distance: float = 35.0      # 面质心距离小于此值才合并
    min_face_area: float = 0.5        # 小于此面积的面忽略(碎面)
    direction: str = "Z+"             # 主放电方向
    angled_threshold: float = 0.35    # |normal.z| 小于此值视为陡峭/侧面
    stock_step: float = 5.0           # 毛坯尺寸向上取整步距
    straight_wall: float = 3.0        # 直身位 mm (教程常用 2-5)
    datum_margin: float = 5.0         # 校表位单边 mm (教程常用 3-8)
    extension: float = 0.8            # 模口延伸 mm (教程常用 0.5-1)
    product_type: str = "标准"        # 标准/精密外观/机壳玩具/小件镜面/大模深腔

    def clamped(self) -> "Params":
        p = Params(**asdict(self))
        p.spark_gap_rough = min(max(p.spark_gap_rough, 0.0), 0.6)
        p.spark_gap_fine = min(max(p.spark_gap_fine, 0.0), 0.3)
        p.rough_qty = int(min(max(p.rough_qty, 0), 5))
        p.fine_qty = int(min(max(p.fine_qty, 0), 5))
        p.base_height = min(max(p.base_height, 3.0), 50.0)
        p.clearance_height = min(max(p.clearance_height, 0.0), 50.0)
        p.blank_margin = min(max(p.blank_margin, 0.5), 20.0)
        p.max_electrode_xy = min(max(p.max_electrode_xy, 10.0), 300.0)
        p.merge_distance = min(max(p.merge_distance, 1.0), 200.0)
        if p.material not in ("石墨", "紫铜"):
            p.material = "石墨"
        if p.direction not in ("Z+", "Z-", "X+", "X-", "Y+", "Y-"):
            p.direction = "Z+"
        p.straight_wall = min(max(p.straight_wall, 0.0), 20.0)
        p.datum_margin = min(max(p.datum_margin, 0.0), 20.0)
        p.extension = min(max(p.extension, 0.0), 5.0)
        return p


@dataclass
class Electrode:
    name: str
    direction: str
    face_ids: list
    face_count: int
    area: float
    bbox: tuple
    center: tuple
    depth: float
    blank_size: tuple        # (x, y, z) 毛坯
    base_size: tuple         # (x, y, z) 基准台
    spark_gap_rough: float
    spark_gap_fine: float
    material: str
    rough_qty: int
    fine_qty: int
    warnings: list = field(default_factory=list)
    electrode_type: str = "整体电极"
    stock_size: tuple = (0, 0, 0)     # 备料尺寸
    straight_wall: float = 3.0
    datum_margin: float = 5.0
    extension: float = 0.8


# ------------------------------------------------------------------- helpers
def _round_up(v: float, step: float) -> float:
    return math.ceil(max(v, step) / step) * step


def direction_bucket(normal, params: Params) -> str:
    x, y, z = normal
    ax, ay, az = abs(x), abs(y), abs(z)
    if az >= max(ax, ay) and az >= params.angled_threshold:
        return "Z+" if z >= 0 else "Z-"
    if ax >= ay and ax >= 0.7:
        return "X+" if x >= 0 else "X-"
    if ay >= 0.7:
        return "Y+" if y >= 0 else "Y-"
    return "ANGLED"


def _dist(a, b) -> float:
    return math.sqrt(sum((a[i] - b[i]) ** 2 for i in range(3)))


def _union_bbox(faces):
    return (
        min(f.bbox[0] for f in faces), min(f.bbox[1] for f in faces),
        min(f.bbox[2] for f in faces), max(f.bbox[3] for f in faces),
        max(f.bbox[4] for f in faces), max(f.bbox[5] for f in faces),
    )


# ------------------------------------------------------------- core grouping
def plan_electrodes(faces, params: Params) -> list:
    """Group faces into electrode candidates. Returns list[Electrode]."""
    params = params.clamped()
    usable = [f for f in faces if f.area >= params.min_face_area]
    if not usable:
        return []

    # 1) bucket by discharge direction; angled faces join the main direction
    #    only if they lean toward it, otherwise they get their own group so
    #    the user sees them instead of them being silently dropped.
    buckets = {}
    for f in usable:
        b = direction_bucket(f.normal, params)
        buckets.setdefault(b, []).append(f)

    groups = []
    for bucket, bfaces in sorted(buckets.items()):
        # 2) greedy proximity clustering inside the bucket
        remaining = list(bfaces)
        while remaining:
            seed = remaining.pop(0)
            cluster = [seed]
            changed = True
            while changed:
                changed = False
                for f in list(remaining):
                    if any(_dist(f.centroid, c.centroid) <= params.merge_distance
                           for c in cluster):
                        cluster.append(f)
                        remaining.remove(f)
                        changed = True
            groups.extend(_split_oversize(cluster, params))

    electrodes = []
    # largest first -> E01 is the main electrode
    groups.sort(key=lambda g: -sum(f.area for f in g[1]))
    for i, (bucket, gfaces) in enumerate(groups, 1):
        bb = _union_bbox(gfaces)
        size = (bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2])
        center = ((bb[0] + bb[3]) / 2, (bb[1] + bb[4]) / 2, (bb[2] + bb[5]) / 2)
        blank = (
            _round_up(size[0] + 2 * params.blank_margin, params.stock_step),
            _round_up(size[1] + 2 * params.blank_margin, params.stock_step),
            _round_up(size[2] + params.clearance_height + 5.0, params.stock_step),
        )
        base = (_round_up(size[0] + 2 * params.datum_margin, params.stock_step),
                _round_up(size[1] + 2 * params.datum_margin, params.stock_step),
                params.base_height)
        stock = (max(blank[0], base[0]), max(blank[1], base[1]),
                 _round_up(blank[2] + params.base_height, params.stock_step))
        narrow = min(size[0], size[1])
        if bucket == "ANGLED":
            etype = "斜面电极"
        elif 0 < narrow < 3:
            etype = "骨位电极"
        elif sum(f.area for f in gfaces) < 200:
            etype = "清角/散公"
        else:
            etype = "整体电极"
        warnings = []
        if bucket == "ANGLED":
            warnings.append("斜面组: 建议斜顶/侧向放电, 需人工确认方向")
        if size[2] > 0 and min(size[0], size[1]) > 0 and \
                size[2] / max(min(size[0], size[1]), 0.1) > 3:
            warnings.append("深窄型腔: 注意排渣与电极损耗, 建议增加粗公")
        if max(size[0], size[1]) > params.max_electrode_xy:
            warnings.append("尺寸仍偏大: 检查是否需要再拆分")
        if any(f.face_type not in ("planar", "triangle") for f in gfaces):
            warnings.append("含曲面: 精公间隙需按曲面复核")
        if 0 < narrow < 0.8:
            warnings.append("筋条小端<0.8mm: 教程建议只做精公,单边约0.07")
        if params.datum_margin < 3:
            warnings.append("校表位单边<3mm: 校表困难,建议3-8mm")
        if size[2] > 25:
            warnings.append("高低落差大: 考虑分开拆以省料并保冲水")
        electrodes.append(Electrode(
            name=f"E{i:02d}", direction=bucket,
            face_ids=[f.face_id for f in gfaces], face_count=len(gfaces),
            area=round(sum(f.area for f in gfaces), 2), bbox=bb,
            center=tuple(round(c, 3) for c in center),
            depth=round(size[2], 3), blank_size=blank, base_size=base,
            spark_gap_rough=params.spark_gap_rough,
            spark_gap_fine=params.spark_gap_fine, material=params.material,
            rough_qty=params.rough_qty, fine_qty=params.fine_qty,
            warnings=warnings, electrode_type=etype, stock_size=stock,
            straight_wall=params.straight_wall,
            datum_margin=params.datum_margin, extension=params.extension,
        ))
    return electrodes


def _split_oversize(cluster, params: Params):
    """Split a cluster on an XY grid if it exceeds the max electrode size."""
    bucket = direction_bucket(cluster[0].normal, params)
    bb = _union_bbox(cluster)
    if (bb[3] - bb[0] <= params.max_electrode_xy and
            bb[4] - bb[1] <= params.max_electrode_xy):
        return [(bucket, cluster)]
    cell = params.max_electrode_xy
    cells = {}
    for f in cluster:
        key = (int((f.centroid[0] - bb[0]) // cell),
               int((f.centroid[1] - bb[1]) // cell))
        cells.setdefault(key, []).append(f)
    return [(bucket, v) for v in cells.values()]


def summarize(faces, electrodes, params: Params) -> dict:
    return {
        "face_count": len(faces),
        "electrode_count": len(electrodes),
        "total_rough": sum(e.rough_qty for e in electrodes),
        "total_fine": sum(e.fine_qty for e in electrodes),
        "params": asdict(params.clamped()),
        "electrodes": [asdict(e) for e in electrodes],
    }


def report_csv(electrodes) -> str:
    lines = ["名称,类型,方向,面数,面积mm2,中心X,中心Y,中心Z,深度,备料X,备料Y,备料Z,"
             "基准台X,基准台Y,基准台高,直身位,校表位单边,延伸,材料,粗公火花位,精公火花位,粗公数,精公数,备注"]
    for e in electrodes:
        lines.append(",".join(str(v) for v in [
            e.name, e.electrode_type, e.direction, e.face_count, e.area,
            e.center[0], e.center[1], e.center[2], e.depth,
            e.stock_size[0], e.stock_size[1], e.stock_size[2],
            e.base_size[0], e.base_size[1], e.base_size[2],
            e.straight_wall, e.datum_margin, e.extension,
            e.material, e.spark_gap_rough, e.spark_gap_fine,
            e.rough_qty, e.fine_qty, "; ".join(e.warnings)]))
    return "\n".join(lines) + "\n"


# --------------------------------------------------------- requirement parse
def parse_requirement(text: str, base: Params | None = None) -> Params:
    p = Params(**asdict(base)) if base else Params()
    t = text or ""
    m = re.search(r"(?:粗公)?(?:放电)?间隙\s*[:：]?\s*(0?\.\d+)", t)
    if m:
        p.spark_gap_fine = float(m.group(1))
        p.spark_gap_rough = round(float(m.group(1)) * 3, 3)
    m = re.search(r"粗公间隙\s*[:：]?\s*(0?\.\d+)", t)
    if m:
        p.spark_gap_rough = float(m.group(1))
    m = re.search(r"精公间隙\s*[:：]?\s*(0?\.\d+)", t)
    if m:
        p.spark_gap_fine = float(m.group(1))
    if "石墨" in t:
        p.material = "石墨"
    if "紫铜" in t or "铜公" in t:
        p.material = "紫铜"
    if "只要粗公" in t or "只做粗公" in t:
        p.fine_qty = 0
    if "只要精公" in t or "只做精公" in t:
        p.rough_qty = 0
    m = re.search(r"(\d+)\s*粗\s*(\d+)\s*精", t)
    if m:
        p.rough_qty, p.fine_qty = int(m.group(1)), int(m.group(2))
    elif "一粗一精" in t:
        p.rough_qty, p.fine_qty = 1, 1
    elif "两粗一精" in t or "二粗一精" in t:
        p.rough_qty, p.fine_qty = 2, 1
    for pat, attr in [
        (r"基准台(?:高度)?\s*[:：]?\s*(\d+(?:\.\d+)?)", "base_height"),
        (r"避空(?:高度)?\s*[:：]?\s*(\d+(?:\.\d+)?)", "clearance_height"),
        (r"(?:最大电极|电极最大|最大尺寸)\s*[:：]?\s*(\d+(?:\.\d+)?)", "max_electrode_xy"),
        (r"合并距离\s*[:：]?\s*(\d+(?:\.\d+)?)", "merge_distance"),
        (r"毛坯余量\s*[:：]?\s*(\d+(?:\.\d+)?)", "blank_margin"),
    ]:
        m = re.search(pat, t)
        if m:
            setattr(p, attr, float(m.group(1)))
    # 产品类型预设(来自拆铜公教程的火花位参考,工厂标准优先)
    presets = [
        (("精密", "手机", "相机", "外观要求高"), "精密外观", 0.175, 0.075),
        (("机壳", "玩具", "省模", "抛光"), "机壳玩具", 0.25, 0.10),
        (("镜面", "小件", "小产品"), "小件镜面", 0.15, 0.05),
        (("大模", "深腔", "大电流"), "大模深腔", 0.35, 0.125),
        (("标准",), "标准", 0.225, 0.075),
    ]
    for keys, name, rough, fine in presets:
        if any(k in t for k in keys):
            p.product_type, p.spark_gap_rough, p.spark_gap_fine = name, rough, fine
            break
    for pat, attr in [
        (r"直身位\s*[:：]?\s*(\d+(?:\.\d+)?)", "straight_wall"),
        (r"校表位(?:单边)?\s*[:：]?\s*(\d+(?:\.\d+)?)", "datum_margin"),
        (r"延伸\s*[:：]?\s*(\d+(?:\.\d+)?)", "extension"),
    ]:
        m = re.search(pat, t)
        if m:
            setattr(p, attr, float(m.group(1)))
    for d in ("Z+", "Z-", "X+", "X-", "Y+", "Y-"):
        if d in t.upper().replace(" ", ""):
            p.direction = d
    m = re.search(r"粗公(?:间隙|火花位)\s*[:：]?\s*(0?\.\d+)", t)
    if m:
        p.spark_gap_rough = float(m.group(1))
    m = re.search(r"精公(?:间隙|火花位)\s*[:：]?\s*(0?\.\d+)", t)
    if m:
        p.spark_gap_fine = float(m.group(1))
    if "高精度" in t:
        p.spark_gap_fine = min(p.spark_gap_fine, 0.05)
    return p.clamped()


# ------------------------------------------------------------------ STL input
def load_stl(path) -> list:
    """Parse binary/ascii STL into FaceInfo triangles (preview analysis)."""
    data = Path(path).read_bytes()
    tris = []
    if len(data) >= 84:
        count = struct.unpack_from("<I", data, 80)[0]
        if 84 + count * 50 == len(data):
            off = 84
            for i in range(count):
                vals = struct.unpack_from("<12fH", data, off)
                off += 50
                tris.append((vals[0:3], vals[3:6], vals[6:9], vals[9:12]))
    if not tris:  # ascii
        verts, normal = [], (0, 0, 1)
        for line in data.decode("utf-8", "ignore").splitlines():
            s = line.strip().split()
            if len(s) == 5 and s[0] == "facet":
                normal = tuple(float(v) for v in s[2:5])
            elif len(s) == 4 and s[0] == "vertex":
                verts.append(tuple(float(v) for v in s[1:4]))
                if len(verts) == 3:
                    tris.append((normal, *verts))
                    verts = []
    faces = []
    for i, (n, a, b, c) in enumerate(tris):
        ux, uy, uz = (b[0]-a[0], b[1]-a[1], b[2]-a[2])
        vx, vy, vz = (c[0]-a[0], c[1]-a[1], c[2]-a[2])
        cx, cy, cz = (uy*vz-uz*vy, uz*vx-ux*vz, ux*vy-uy*vx)
        area = 0.5 * math.sqrt(cx*cx + cy*cy + cz*cz)
        if area <= 0:
            continue
        ln = math.sqrt(sum(v*v for v in n)) or 1.0
        faces.append(FaceInfo(
            face_id=f"T{i}", area=area,
            centroid=tuple((a[k]+b[k]+c[k])/3 for k in range(3)),
            normal=tuple(v/ln for v in n),
            bbox=(min(a[0], b[0], c[0]), min(a[1], b[1], c[1]),
                  min(a[2], b[2], c[2]), max(a[0], b[0], c[0]),
                  max(a[1], b[1], c[1]), max(a[2], b[2], c[2])),
            face_type="triangle"))
    return faces


# ------------------------------------------------------------------ LLM (opt)
def llm_params(text: str, config: dict, base: Params) -> Params | None:
    """Ask an OpenAI-compatible model for parameters only. Validated locally."""
    if not (config or {}).get("base_url"):
        return None
    key = config.get("api_key", "")
    url = config.get("base_url", "https://api.openai.com/v1").rstrip("/") \
        + "/chat/completions"
    prompt = ("你是模具电极工艺助手。只输出JSON,字段可含 material(石墨/紫铜),"
              "spark_gap_rough,spark_gap_fine,rough_qty,fine_qty,base_height,"
              "clearance_height,max_electrode_xy,merge_distance,direction。"
              f"用户要求:{text}")
    body = json.dumps({"model": config.get("model", "gpt-4o-mini"),
                       "messages": [{"role": "user", "content": prompt}],
                       "temperature": 0}).encode()
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        content = json.loads(r.read())["choices"][0]["message"]["content"]
    m = re.search(r"\{.*\}", content, re.S)
    if not m:
        return None
    data = json.loads(m.group(0))
    p = Params(**asdict(base))
    for k, v in data.items():
        if hasattr(p, k) and isinstance(v, (int, float, str)):
            setattr(p, k, v)
    return p.clamped()


# ---------------------------------------------------------------------- chat
def chat_reply(text: str, faces, electrodes, params: Params):
    """Return (reply, new_params_or_None). Changing params triggers replan."""
    t = text or ""
    if any(k in t for k in ("改", "换成", "只要", "间隙", "石墨", "紫铜",
                            "铜公", "基准台", "避空", "最大")) and \
            not any(k in t for k in ("为什么", "多少", "几个")):
        new = parse_requirement(t, params)
        if asdict(new) != asdict(params.clamped()):
            return (f"好,已按「{t}」重新规划:材料 {new.material},"
                    f"粗公间隙 {new.spark_gap_rough},精公间隙 {new.spark_gap_fine},"
                    f"{new.rough_qty}粗{new.fine_qty}精。", new)
    if "几个" in t or "多少个" in t or "拆成" in t:
        return (f"当前拆成 {len(electrodes)} 个电极,"
                f"共 {sum(e.rough_qty for e in electrodes)} 个粗公、"
                f"{sum(e.fine_qty for e in electrodes)} 个精公。", None)
    if "为什么" in t:
        return ("拆分规则:先按放电方向分开,再把质心距离 "
                f"{params.merge_distance}mm 内的面合并,单个电极 XY 超过 "
                f"{params.max_electrode_xy}mm 自动再拆。斜面单独成组提醒你确认。", None)
    if "间隙" in t:
        return (f"当前粗公单边间隙 {params.spark_gap_rough}mm,"
                f"精公 {params.spark_gap_fine}mm。说「精公间隙0.03」就能改。", None)
    if electrodes:
        e = electrodes[0]
        return (f"最大的是 {e.name}:方向 {e.direction},毛坯 "
                f"{e.blank_size[0]:.0f}×{e.blank_size[1]:.0f}×{e.blank_size[2]:.0f}mm,"
                f"中心 ({e.center[0]}, {e.center[1]}, {e.center[2]})。"
                "你可以问我为什么这样拆,或直接说要改的参数。", None)
    return "先载入 STL 预览,或在 NX 里运行插件分析当前零件,再跟我聊拆分。", None


# ------------------------------------------------------------- LLM chat
SKILL_PROMPT = (
    "你是 UG/NX 模具拆电极(拆铜公)助手。原则:能 NC/线割加工的不放电;"
    "优先整体电极,加工困难才拆散公/清角公;能延伸尽量延伸,模口延伸0.5-1mm;"
    "直身位2-5mm,校表位单边3-8mm,基准台高5-15mm,三圆角一斜角对基准;"
    "火花位按产品类型和工厂标准,没有唯一标准,标准参考精公0.075/粗公0.225;"
    "深骨位注意冲水排渣。回答简洁,涉及具体数值时提醒按工厂标准确认。"
)


def _llm_request(config, messages):
    base = (config or {}).get("base_url", "").rstrip("/")
    if not base:
        raise ValueError("未选择大模型或未填接口地址")
    body = json.dumps({"model": config.get("model", ""),
                       "messages": messages, "temperature": 0.2}).encode()
    headers = {"Content-Type": "application/json"}
    if config.get("api_key"):
        headers["Authorization"] = "Bearer " + config["api_key"]
    req = urllib.request.Request(base + "/chat/completions",
                                 data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.loads(r.read())["choices"][0]["message"]["content"]


def llm_chat(text, config, plan_summary=""):
    """Free chat with the selected model, grounded in the electrode skill."""
    messages = [{"role": "system", "content": SKILL_PROMPT}]
    if plan_summary:
        messages.append({"role": "system",
                         "content": "当前拆分结果:\n" + plan_summary})
    messages.append({"role": "user", "content": text})
    return _llm_request(config, messages)


def llm_test(config):
    return _llm_request(config, [{"role": "user", "content": "只回复:OK"}])
