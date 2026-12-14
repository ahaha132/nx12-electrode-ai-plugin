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
    region_hint: str = ""   # 人工/NX 标记: 胶位外/胶位/骨位/清角/封胶/碰穿/
                            # 水口/超声线/精雕/外观/无基准台/单边碰数/异形基准台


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
    electrode_focus: str = ""         # 精雕/超声线/封胶/碰穿/水口/薄骨 等重点类型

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
    category: str = "胶位"            # 拆分顺序分类
    sequence_order: int = 1           # 0胶位外 1胶位 2骨位 3清角 4其它
    spark_note: str = ""              # 火花位参考说明(以工厂标准为准)
    manual_checks: list = field(default_factory=list)  # 需人工确认项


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


# ------------------------------------------- 全课校准: 分类/火花位/检查清单
# 依据我要自学网《UG10.0拆电极》233 小节实看笔记(见 skill/references)。
# 能从几何判断的自动判断; 判断不了的进 manual_checks 提醒人工确认,不硬猜。
SEQUENCE = {"胶位外": 0, "胶位": 1, "骨位": 2, "清角": 3, "其它": 4}
SEQUENCE_LABEL = "拆分/挂台顺序: 胶位外 → 胶位 → 骨位 → 清角 → 其它(先全部拆完再统一挂基准台)"

# 火花位参考(单边 mm): 教程参考值, 以工厂标准为准
SPARK_REFERENCE = {
    "常规":      {"rough": 0.25, "fine": 0.10, "note": "星空外挂常规精0.10/粗0.25; 另一标准精0.075/粗0.225"},
    "精雕":      {"rough": 0.0,  "fine": 0.03, "note": "精雕火花约3丝,单独处理不排条,做两个精公,刻字注明"},
    "薄骨":      {"rough": 0.10, "fine": 0.05, "note": "薄骨降火花防变形: 铜精5丝粗10丝; 石墨精约7丝粗15丝"},
    "骨位石墨":  {"rough": 0.15, "fine": 0.07, "note": "骨厚1.4-1.7多用石墨整块合并; 厚2可铜"},
    "外观":      {"rough": 0.25, "fine": 0.10, "note": "外观纹面不能用石墨; 备注小电流打亮; 是否放电问负责人"},
    "水口":      {"rough": 0.0,  "fine": 0.10, "note": "水口只需一个精公; 基准台可偏移取整省料"},
    "超声线":    {"rough": 0.15, "fine": 0.07, "note": "超声线保证线条完整,火花不能太大,单独做不合并"},
    "封胶尖角":  {"rough": 0.25, "fine": 0.10, "note": "封胶尖角铣不干净必须拆且不能合并,范围包住球刀加工圈"},
    "碰穿":      {"rough": 0.25, "fine": 0.10, "note": "碰穿只能高不能低; 碰穿面偏置3-4丝留钳工,只能多不能少"},
}

HINT_TYPES = {  # region_hint / 关键词 -> (电极类型, 分类)
    "胶位外": ("胶位外电极", "胶位外"), "胶位": ("胶位电极", "胶位"),
    "骨位": ("骨位电极", "骨位"), "清角": ("清角/散公", "清角"),
    "封胶": ("封胶尖角电极", "胶位外"), "碰穿": ("碰穿位电极", "胶位"),
    "水口": ("水口电极", "其它"), "超声线": ("超声线电极", "胶位"),
    "精雕": ("精雕电极", "其它"), "外观": ("外观电极", "胶位"),
    "无基准台": ("无基准台电极", "其它"), "单边碰数": ("单边碰数电极", "其它"),
    "异形基准台": ("异形基准台电极", "其它"), "斜顶": ("斜顶电极", "其它"),
    "线割": ("线割电极", "清角"), "车床": ("车床电极", "其它"),
}

MANUAL_GLOBAL = [
    "先分析整套模具(前模/后模/镶件/镶针/斜顶/行位),镶件斜置先摆正再拆",
    "能 NC/线割加工的不放电; 平面可铣不拆, 封胶尖角/弧面必拆, 外观面是否放电问负责人",
    "基准台底面绝对不能动(动了 Z 数错可能过切废模),只能动顶部; 改动须对称同步保中心不变",
    "粗公精公不要挂同一基准台; 取数边大于10, 基准台最小约20x20好分中",
    "镜像/旋转/平移共用必须改色镜像验证重合; 两边高差几丝就不是完全镜像,须重拆小电极",
    "高差一致才能合并; 封胶尖角、分胶位不能合并; 段差/装配位不能合并,不确定问负责人",
    "漏拆检查三法: 直接看、局部着色加线框、透明化与产品对比; 从基准角顺时针逐区查",
    "放电图逐张查 XYZ 中心、Z 深度、C 角方向; 斜顶标注摆角(互补角别标错)",
    "中心点创建仔细防放电打错; 镜像漏基准点报警必须查清; 火花信息继承复制防手输错",
    "铜/石墨清单分开开料(粗公国产料、精公进口料); 石墨图层名后标-石墨防开料错",
    "火花位为教程参考,以工厂标准为准; 未在真实 NX12 验证前用副本零件试",
]


def spark_reference(kind: str, material: str = "石墨") -> dict:
    """按电极类型给火花位参考; 未知类型回常规。"""
    key = kind if kind in SPARK_REFERENCE else "常规"
    if key == "薄骨" and material == "石墨":
        return {"rough": 0.15, "fine": 0.07, "note": SPARK_REFERENCE["薄骨"]["note"]}
    return dict(SPARK_REFERENCE[key])


def classify(bucket, faces, size, params):
    """返回 (etype, category, spark_kind, warnings, manual_checks)。
    几何能判断: 骨位/超薄骨/清角/斜面/整体; 语义类型靠 region_hint,
    没有标记时把封胶/碰穿/超声线等列入人工确认,不硬猜。"""
    warnings, manual = [], []
    hints = {f.region_hint for f in faces if f.region_hint}
    narrow = min(size[0], size[1])
    area = sum(f.area for f in faces)
    for hint, (etype, cat) in HINT_TYPES.items():
        if hint in hints:
            kind = {"封胶尖角电极": "封胶尖角", "碰穿位电极": "碰穿",
                    "水口电极": "水口", "超声线电极": "超声线",
                    "精雕电极": "精雕", "外观电极": "外观",
                    "骨位电极": "骨位石墨"}.get(etype, "常规")
            if etype == "无基准台电极":
                manual.append("无基准台: 靠四面分中/单边碰数与夹具装夹,出图写清分中/单边")
            if etype == "单边碰数电极":
                manual.append("单边碰数面刻字'此面不放火花位'; 不可有两个取数基准")
            if etype == "异形基准台电极":
                manual.append("异形基准台挖多余省料,但保留分中取数平面,两对面垂直/平行")
            if etype == "斜顶电极":
                manual.append("斜顶先摆正定坐标、垂直面取数; 放电图标注摆角")
            if etype == "线割电极":
                manual.append("线割电极出 DXF 用颜色分边并注角度和火花位")
            if etype == "车床电极":
                manual.append("车床电极单独出图只标直径/总长,注粗/精火花量级")
            return etype, cat, kind, warnings, manual
    if bucket == "ANGLED":
        manual.append("斜面组: 确认斜顶/行位/侧向放电方向; 斜置镶件先摆正")
        return "斜面电极", "其它", "常规", warnings, manual
    if 0 < narrow < 0.8:
        warnings.append("超薄骨位(<0.8mm): 加强防变形、降火花位、1度拔模; 只做精公参考")
        return "超薄骨位电极", "骨位", "薄骨", warnings, manual
    if 0 < narrow < 3:
        if narrow < 1.9:
            warnings.append("薄骨位需加强(约1.9mm以下),底部倒R; 石墨整块合并效率高")
        return "骨位电极", "骨位", "骨位石墨" if params.material == "石墨" else "薄骨", warnings, manual
    if area < 200 and max(size[0], size[1]) < 30:
        warnings.append("清角做大包住圆鼻刀(偏置约2mm); 已带清角的骨位不重复拆")
        return "清角/散公", "清角", "常规", warnings, manual
    manual.append("确认是否含封胶尖角/碰穿/超声线/水口/精雕/外观面: 几何判断不了,需人工标记")
    return "整体电极", "胶位", "常规", warnings, manual


def build_checklist(electrodes) -> list:
    """整套检查清单: 全局项 + 每个电极的人工确认项。"""
    lines = [SEQUENCE_LABEL] + list(MANUAL_GLOBAL)
    for e in electrodes:
        for m in e.manual_checks:
            lines.append(f"{e.name}({e.electrode_type}): {m}")
    return lines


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

    # 先分类再按拆分顺序排: 胶位外→胶位→骨位→清角→其它, 同类面积大优先
    classified = []
    for bucket, gfaces in groups:
        bb0 = _union_bbox(gfaces)
        size0 = (bb0[3]-bb0[0], bb0[4]-bb0[1], bb0[5]-bb0[2])
        etype, cat, kind, cw, cm = classify(bucket, gfaces, size0, params)
        classified.append((SEQUENCE[cat], -sum(f.area for f in gfaces),
                           bucket, gfaces, etype, cat, kind, cw, cm))
    classified.sort(key=lambda x: (x[0], x[1]))
    electrodes = []
    for i, (_seq, _neg, bucket, gfaces, etype, cat, kind, cw, cm) in enumerate(classified, 1):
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
        warnings = list(cw)
        manual = list(cm)
        ref = spark_reference(kind, params.material)
        spark_r, spark_f = params.spark_gap_rough, params.spark_gap_fine
        rough_q, fine_q = params.rough_qty, params.fine_qty
        if kind in ("精雕", "水口"):      # 只做精公
            rough_q, spark_f = 0, min(spark_f, ref["fine"]) if kind == "精雕" else spark_f
            if kind == "精雕":
                fine_q = max(fine_q, 2)
        elif kind in ("薄骨", "超声线"):  # 降火花防变形/保线条
            spark_r, spark_f = min(spark_r, ref["rough"]), min(spark_f, ref["fine"])
        spark_note = f"{kind}参考粗{ref['rough']}/精{ref['fine']}: {ref['note']}(以工厂标准为准)"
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
            rough_q = 0
        if params.datum_margin < 3:
            warnings.append("校表位单边<3mm: 校表困难,建议3-8mm")
        if size[2] > 25:
            warnings.append("高低落差大: 考虑分开拆以省料并保冲水")
        if size[2] > 30:
            warnings.append("死角/骨位高>30: 一粗两精; 高40以上粗加精")
        if min(base[0], base[1]) < 20:
            warnings.append("基准台小于20x20: 分中困难,建议加大或异形台保留取数面")
        warnings.append("基准台底面不能动,只能动顶部")
        electrodes.append(Electrode(
            name=f"E{i:02d}", direction=bucket,
            face_ids=[f.face_id for f in gfaces], face_count=len(gfaces),
            area=round(sum(f.area for f in gfaces), 2), bbox=bb,
            center=tuple(round(c, 3) for c in center),
            depth=round(size[2], 3), blank_size=blank, base_size=base,
            spark_gap_rough=spark_r, spark_gap_fine=spark_f,
            material=params.material, rough_qty=rough_q, fine_qty=fine_q,
            warnings=warnings, electrode_type=etype, stock_size=stock,
            straight_wall=params.straight_wall,
            datum_margin=params.datum_margin, extension=params.extension,
            category=cat, sequence_order=SEQUENCE[cat],
            spark_note=spark_note, manual_checks=manual,
        ))
    _mirror_hints(electrodes)
    return electrodes


def _mirror_hints(electrodes):
    """中心关于 X=0/Y=0 对称且尺寸相近 -> 镜像共用候选提示。"""
    for i, a in enumerate(electrodes):
        for b in electrodes[i + 1:]:
            for axis in (0, 1):
                if abs(a.center[axis] + b.center[axis]) < 1.0 and \
                        abs(a.center[1 - axis] - b.center[1 - axis]) < 1.0 and \
                        abs(a.center[2] - b.center[2]) < 1.0 and \
                        abs(a.area - b.area) <= 0.05 * max(a.area, b.area, 1):
                    msg = "镜像共用候选: 改色镜像验证重合,高差几丝不是完全镜像"
                    for e, other in ((a, b), (b, a)):
                        note = f"与{other.name} {msg}"
                        if note not in e.manual_checks:
                            e.manual_checks.append(note)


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
        "sequence": SEQUENCE_LABEL,
        "checklist": build_checklist(electrodes),
        "electrodes": [asdict(e) for e in electrodes],
    }


def report_csv(electrodes) -> str:
    lines = ["名称,类型,方向,面数,面积mm2,中心X,中心Y,中心Z,深度,备料X,备料Y,备料Z,"
             "基准台X,基准台Y,基准台高,直身位,校表位单边,延伸,材料,粗公火花位,精公火花位,粗公数,精公数,分类,火花位参考,人工确认,备注"]
    for e in electrodes:
        lines.append(",".join(str(v) for v in [
            e.name, e.electrode_type, e.direction, e.face_count, e.area,
            e.center[0], e.center[1], e.center[2], e.depth,
            e.stock_size[0], e.stock_size[1], e.stock_size[2],
            e.base_size[0], e.base_size[1], e.base_size[2],
            e.straight_wall, e.datum_margin, e.extension,
            e.material, e.spark_gap_rough, e.spark_gap_fine,
            e.rough_qty, e.fine_qty, e.category, e.spark_note,
            "; ".join(e.manual_checks), "; ".join(e.warnings)]))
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
    for kw in ("精雕", "超声线", "封胶", "碰穿", "水口", "薄骨", "无基准台",
               "单边碰数", "异形基准台", "斜顶", "线割", "车床"):
        if kw in t:
            p.electrode_focus = kw
            break
    if p.electrode_focus == "精雕":
        p.spark_gap_fine = min(p.spark_gap_fine, 0.03)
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
    if "检查" in t or "清单" in t or "漏拆" in t:
        return ("检查清单:\n" + "\n".join("- " + x for x in build_checklist(electrodes)), None)
    if "顺序" in t:
        return (SEQUENCE_LABEL + "。挂台先铜后石墨,编号即放电顺序先死角后骨位。", None)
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
    "你是 UG/NX 模具拆电极(拆铜公)助手,知识来自233小节全课笔记。原则:"
    "能 NC/线割加工的不放电,平面可铣不拆,封胶尖角/弧面必拆,外观面是否放电问负责人;"
    "先分析整套模具,镶件先摆正;拆分顺序胶位外→胶位→骨位→清角,先拆完再统一挂台;"
    "优先整体电极,高差一致才能合并,封胶尖角/分胶位/段差装配位不能合并;"
    "能延伸尽量延伸,模口延伸0.5-1mm,直身位2-5mm,校表位单边3-8mm,基准台高5-15mm,"
    "三圆角一斜角对基准,基准台底面绝对不能动只能动顶部,粗精不挂同一台;"
    "火花位以工厂标准为准:常规精0.10/粗0.25,精雕约0.03只做精公,薄骨铜精0.05粗0.10"
    "石墨精0.07粗0.15,水口只一个精公,超声线保线条完整火花不大单独做;"
    "镜像共用改色验证重合;漏拆检查三法;放电图逐张查XYZ/C角,斜顶标摆角。"
    "你只转参数或解释,不生成执行 NX 代码。回答简洁,数值提醒按工厂标准确认。"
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
