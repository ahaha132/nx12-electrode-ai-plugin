import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "engine"))
from electrode_ai import (FaceInfo, Params, chat_reply, load_stl,
                          parse_requirement, plan_electrodes, report_csv)


def face(fid, cx, cy, cz=0, normal=(0, 0, 1), size=10, area=100):
    return FaceInfo(fid, area, (cx, cy, cz), normal,
                    (cx - size / 2, cy - size / 2, cz,
                     cx + size / 2, cy + size / 2, cz + 5))


def test_near_faces_merge_far_faces_split():
    faces = [face("A", 0, 0), face("B", 12, 0), face("C", 200, 0)]
    es = plan_electrodes(faces, Params())
    assert len(es) == 2
    assert es[0].face_count == 2  # largest group first


def test_direction_groups_separate():
    faces = [face("A", 0, 0), face("B", 5, 0, normal=(1, 0, 0)),
             face("C", 8, 0, normal=(0.5, 0.5, 0.2))]
    dirs = {e.direction for e in plan_electrodes(faces, Params())}
    assert "Z+" in dirs and "X+" in dirs and "ANGLED" in dirs


def test_oversize_splits():
    faces = [face(str(i), i * 20, 0) for i in range(10)]
    es = plan_electrodes(faces, Params(max_electrode_xy=50, merge_distance=25))
    assert len(es) >= 3


def test_parse_chinese_requirement():
    p = parse_requirement("紫铜,两粗一精,精公间隙0.03,粗公间隙0.2,基准台15,避空8,最大电极60")
    assert p.material == "紫铜" and p.rough_qty == 2 and p.fine_qty == 1
    assert p.spark_gap_fine == 0.03 and p.spark_gap_rough == 0.2
    assert p.base_height == 15 and p.clearance_height == 8
    assert p.max_electrode_xy == 60


def test_blank_rounded_and_report():
    es = plan_electrodes([face("A", 0, 0, size=23)], Params())
    assert es[0].blank_size[0] % 5 == 0 and es[0].blank_size[0] >= 29
    assert "E01" in report_csv(es)


def test_chat_replan():
    faces = [face("A", 0, 0)]
    es = plan_electrodes(faces, Params())
    reply, new = chat_reply("换成紫铜,只要精公", faces, es, Params())
    assert new is not None and new.material == "紫铜" and new.rough_qty == 0


def test_stl_roundtrip(tmp_path=None):
    # one upward triangle, binary STL
    tri = struct.pack("<12fH", 0, 0, 1, 0, 0, 0, 20, 0, 0, 0, 20, 0, 0)
    path = "/tmp/ai_electrode_test.stl"
    with open(path, "wb") as f:
        f.write(b"\0" * 80 + struct.pack("<I", 1) + tri)
    faces = load_stl(path)
    assert len(faces) == 1 and faces[0].area == 200




def test_product_presets_and_standards():
    p = parse_requirement("精密外观,基准台15,校表位8,直身位4,延伸1")
    assert p.product_type == "精密外观" and p.spark_gap_fine == 0.075
    assert p.base_height == 15 and p.datum_margin == 8
    assert p.straight_wall == 4 and p.extension == 1
    p2 = parse_requirement("机壳,精公火花位0.08")
    assert p2.spark_gap_fine == 0.08  # explicit value beats preset


def test_electrode_type_and_stock():
    es = plan_electrodes([face("A", 0, 0, size=40, area=1600)], Params())
    assert es[0].electrode_type == "整体电极"
    assert es[0].stock_size[0] >= es[0].base_size[0]
    rib = plan_electrodes([face("B", 0, 0, size=2, area=50)], Params())
    assert rib[0].electrode_type == "骨位电极"


def test_model_selection():
    from models import PROVIDERS, resolve_llm_config
    ids = {p["id"] for p in PROVIDERS}
    assert {"local_rules", "deepseek", "qwen", "kimi", "glm",
            "openai", "ollama", "custom"} <= ids
    cfg = resolve_llm_config({"provider": "deepseek", "api_key": "x"})
    assert cfg["base_url"].startswith("https://api.deepseek.com")
    assert cfg["model"] == "deepseek-v4-pro"
    cfg2 = resolve_llm_config({"provider": "ollama"})
    assert cfg2["needs_key"] is False


if __name__ == "__main__":
    for name, fn in sorted(list(globals().items())):
        if name.startswith("test_"):
            fn()
            print("ok", name)
