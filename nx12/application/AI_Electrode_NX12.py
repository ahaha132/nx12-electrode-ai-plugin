"""NX 12.0 journal: AI 自动拆电极 (v1.0.0)

Run inside NX12:  File > Execute > NX Open...  (or Ctrl+U) and pick this file,
or use the AI拆电极 menu installed by install_to_nx12.bat.

Safety contract:
  * Never modifies or deletes the original bodies.
  * Default mode creates *preview* solids only: one named blank block +
    base block per electrode group, coloured, with attributes recording
    material / spark gap / rough-finish quantities, plus a CSV report.
  * Extract-face solidification is experimental and OFF by default
    (config: "experimental_extract_face": true). NXOpen builder APIs
    differ between releases, so every NX call is wrapped: a failure is
    logged and the preview/report still completes.
  * Spark-gap offset is recorded, not silently applied to a shape it
    cannot verify. Check the preview, then finish the electrode shape
    with your normal NX workflow until this is validated on your install.
"""
import csv
import json
import os
import sys
import traceback

# --- locate the plugin home (engine/ + config.json live one level up) -------
_HERE = os.path.dirname(os.path.abspath(__file__))
for _cand in (os.environ.get("AI_ELECTRODE_HOME", ""),
              os.path.dirname(_HERE), _HERE):
    if _cand and os.path.isdir(os.path.join(_cand, "engine")):
        sys.path.insert(0, os.path.join(_cand, "engine"))
        PLUGIN_HOME = _cand
        break
else:
    PLUGIN_HOME = _HERE

import NXOpen
import NXOpen.UF
from electrode_ai import FaceInfo, Params, parse_requirement, plan_electrodes, report_csv
from license_core import check_license


def load_config():
    for name in ("config.json", "config.example.json"):
        p = os.path.join(PLUGIN_HOME, name)
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f)
    return {}


def face_info(uf, face, idx):
    """Best-effort face data via UF; returns FaceInfo or None."""
    tag = face.Tag
    try:
        bb = uf.Modl.AskBoundingBox(tag)  # (xmin,ymin,zmin,xmax,ymax,zmax)
        bbox = tuple(float(v) for v in bb)
    except Exception:
        return None
    center = tuple((bbox[i] + bbox[i + 3]) / 2.0 for i in range(3))
    normal = (0.0, 0.0, 1.0)
    try:
        # UF_MODL_ask_face_props(face, uv) -> point, normal, ...
        props = uf.Modl.AskFaceProps(tag, [0.5, 0.5])
        # wrappers return nested tuples; find the first 3-vector after point
        flat = []

        def walk(x):
            if isinstance(x, (list, tuple)):
                if len(x) == 3 and all(isinstance(v, (int, float)) for v in x):
                    flat.append(tuple(float(v) for v in x))
                else:
                    for v in x:
                        walk(v)
        walk(props)
        if len(flat) >= 2:
            center, normal = flat[0], flat[1]
    except Exception:
        pass
    area = 0.0
    for getter in ("GetArea", "AskArea"):
        try:
            area = float(getattr(face, getter)())
            break
        except Exception:
            continue
    if area <= 0:  # fall back to bbox footprint so grouping still works
        area = max((bbox[3] - bbox[0]) * (bbox[4] - bbox[1]), 0.1)
    ftype = "planar"
    try:
        ftype = str(face.SolidFaceType).lower()
    except Exception:
        pass
    return FaceInfo(face_id="F%d" % tag, area=area, centroid=center,
                    normal=normal, bbox=bbox, face_type=ftype)


def create_block(uf, corner, lengths, name, color):
    """Create a block body via UF; returns tag or None. Never raises."""
    try:
        tag = uf.Modl.CreateBlock(
            [float(c) for c in corner],
            ["%.3f" % float(v) for v in lengths])
        if isinstance(tag, (list, tuple)):
            tag = tag[0]
        try:
            uf.Obj.SetName(tag, name)
        except Exception:
            pass
        try:
            uf.Disp.SetColor(tag, color)
        except Exception:
            pass
        return tag
    except Exception:
        return None


def set_attr(uf, tag, title, value):
    try:
        uf.Attr.SetStringAttribute(tag, title, str(value))
    except Exception:
        pass


def try_extract_faces(work, faces, name):
    """Experimental: extract the group's faces as a sheet body.

    Uses NXOpen.Features.ExtractFaceBuilder (FacesToExtract / FaceOption
    per Siemens NXOpen reference). Off by default; any API mismatch is
    caught and reported, never fatal. The sheet still needs extension,
    sewing/thickening and spark-gap offset by the user in v0.2.
    """
    if not faces:
        return False
    try:
        builder = work.Features.CreateExtractFaceBuilder(
            NXOpen.Features.ExtractFace.Null)
        try:
            builder.FaceOption = \
                NXOpen.Features.ExtractFaceBuilder.FaceOptionType.SingleFace
        except Exception:
            pass
        try:
            builder.Associative = False
            builder.HideOriginal = False
        except Exception:
            pass
        for face in faces:
            builder.FacesToExtract.Add(face)
        feature = builder.CommitFeature()
        builder.Destroy()
        return feature is not None
    except Exception:
        return False


def main():
    session = NXOpen.Session.GetSession()
    ui = NXOpen.UI.GetUI()
    # 卡密拦截：NX 内嵌入口也不能绕过授权直接用核心功能。
    # 未激活/过期时报错退出；请先打开独立面板 NXElectrodeAI.exe 输入卡密激活，
    # 授权存 %APPDATA%\NXElectrodeAI\license.json，激活后 NX 内即可运行。
    _ok, _msg, _exp = check_license("NX", "NXElectrodeAI")
    if not _ok:
        ui.NXMessageBox.Show(
            "AI拆电极", NXOpen.NXMessageBox.DialogType.Error,
            "未授权，无法运行：%s\n请先打开 NX 拆电极 AI 插件面板"
            "（NXElectrodeAI.exe）输入卡密激活，再回 NX 运行。" % _msg)
        return
    uf = NXOpen.UF.UFSession.GetUFSession()
    work = session.Parts.Work
    if work is None:
        ui.NXMessageBox.Show("AI拆电极", NXOpen.NXMessageBox.DialogType.Error,
                             "请先打开一个零件再运行。")
        return

    cfg = load_config()
    params = parse_requirement(cfg.get("requirement", ""),
                               Params(**{k: v for k, v in
                                         cfg.get("params", {}).items()
                                         if k in Params.__dataclass_fields__}))

    faces, face_by_id = [], {}
    for body in work.Bodies:
        try:
            body_faces = body.GetFaces()
        except Exception:
            continue
        for i, face in enumerate(body_faces):
            info = face_info(uf, face, i)
            if info:
                faces.append(info)
                face_by_id[info.face_id] = face

    electrodes = plan_electrodes(faces, params)
    if not electrodes:
        ui.NXMessageBox.Show("AI拆电极", NXOpen.NXMessageBox.DialogType.Warning,
                             "没有分析到可用面。请确认零件里有实体。")
        return

    created, failed = 0, 0
    for e in electrodes:
        # blank sits over the group bbox; base sits on top of the blank
        corner = (e.center[0] - e.blank_size[0] / 2.0,
                  e.center[1] - e.blank_size[1] / 2.0,
                  e.bbox[2])
        tag = create_block(uf, corner, e.blank_size, e.name + "_BLANK", 36)
        if tag:
            created += 1
            set_attr(uf, tag, "AI_ELECTRODE", e.name)
            set_attr(uf, tag, "MATERIAL", e.material)
            set_attr(uf, tag, "SPARK_GAP_ROUGH", e.spark_gap_rough)
            set_attr(uf, tag, "SPARK_GAP_FINE", e.spark_gap_fine)
            set_attr(uf, tag, "ROUGH_QTY", e.rough_qty)
            set_attr(uf, tag, "FINE_QTY", e.fine_qty)
            set_attr(uf, tag, "DIRECTION", e.direction)
            set_attr(uf, tag, "ELECTRODE_TYPE", e.electrode_type)
            set_attr(uf, tag, "STRAIGHT_WALL", e.straight_wall)
            set_attr(uf, tag, "DATUM_MARGIN", e.datum_margin)
            set_attr(uf, tag, "EXTENSION", e.extension)
            set_attr(uf, tag, "STOCK", "x".join(str(v) for v in e.stock_size))
        else:
            failed += 1
        base_corner = (e.center[0] - e.base_size[0] / 2.0,
                       e.center[1] - e.base_size[1] / 2.0,
                       corner[2] + e.blank_size[2])
        create_block(uf, base_corner, e.base_size, e.name + "_BASE", 186)
        if cfg.get("experimental_extract_face"):
            ok = try_extract_faces(work, [face_by_id[i] for i in e.face_ids
                                          if i in face_by_id],
                                   e.name + "_FACE")
            set_attr(uf, tag, "EXTRACT_FACE", "ok" if ok else "failed")

    # report next to the part if possible, else plugin home
    out_dir = PLUGIN_HOME
    try:
        part_path = work.FullPath
        if part_path:
            out_dir = os.path.dirname(part_path)
    except Exception:
        pass
    report_path = os.path.join(out_dir, "AI_Electrode_Report.csv")
    try:
        with open(report_path, "w", encoding="utf-8-sig", newline="") as f:
            f.write(report_csv(electrodes))
    except Exception:
        report_path = "(报告写入失败)"

    try:
        session.UpdateManager.DoUpdate(None)
    except Exception:
        pass

    msg = ("分析面数 %d,拆成 %d 个电极(%d 粗 / %d 精)。\n"
           "已创建预览毛坯 %d 个,失败 %d 个。原零件未修改。\n"
           "报告: %s\n"
           "注意: v0.1 是预览毛坯+基准台,放电间隙已记在属性里,"
           "电极成形面请检查后再做。" % (
               len(faces), len(electrodes),
               sum(e.rough_qty for e in electrodes),
               sum(e.fine_qty for e in electrodes),
               created, failed, report_path))
    ui.NXMessageBox.Show("AI拆电极", NXOpen.NXMessageBox.DialogType.Information, msg)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # Surface the real error in NX instead of failing silently.
        try:
            NXOpen.UI.GetUI().NXMessageBox.Show(
                "AI拆电极", NXOpen.NXMessageBox.DialogType.Error,
                traceback.format_exc()[-1500:])
        except Exception:
            traceback.print_exc()
