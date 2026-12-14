import os
import tempfile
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
    path = os.path.join(tempfile.gettempdir(), "ai_electrode_test.stl")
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



def test_api_key_saved_per_provider_env_priority():
    """设置里填的 Key 按服务商存 APPDATA；拆分/对话读得到；旧版保存方式兼容。"""
    import tempfile

    import api_keys
    from models import resolve_llm_config

    old_appdata = os.environ.get("APPDATA")
    saved_env = {k: os.environ.pop(k, None)
                 for k in ("DEEPSEEK_API_KEY", "AI_ELECTRODE_API_KEY")}
    os.environ["APPDATA"] = tempfile.mkdtemp()
    try:
        api_keys.save_keys({"deepseek": "test-key-ds", "qwen": "test-key-qw"})
        path = api_keys.keys_path()
        assert path.name == "keys.local.json" and "NXElectrodeAI" in str(path)
        assert resolve_llm_config({"provider": "deepseek"})["api_key"] == "test-key-ds"
        assert resolve_llm_config({"provider": "qwen"})["api_key"] == "test-key-qw"
        os.environ["DEEPSEEK_API_KEY"] = "test-key-env"
        assert resolve_llm_config({"provider": "deepseek"})["api_key"] == "test-key-env"
        del os.environ["DEEPSEEK_API_KEY"]
        # 旧版 config 里的 api_key 兼容；保存过的新 Key 优先于旧的
        assert resolve_llm_config(
            {"provider": "kimi", "api_key": "legacy"})["api_key"] == "legacy"
        api_keys.save_keys({"kimi": "test-key-kimi"})
        assert resolve_llm_config(
            {"provider": "kimi", "api_key": "legacy"})["api_key"] == "test-key-kimi"
    finally:
        for k, v in saved_env.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v
        if old_appdata is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = old_appdata


def test_license_survives_program_dir_replacement():
    """激活一次：覆盖更新删/换程序目录、保留 APPDATA，仍已激活不弹窗；
    只有到期/换机才失效。（签名验卡用桩，真实卡在发卡工具侧验证。）"""
    import datetime as dt
    import json
    import shutil
    import tempfile
    from pathlib import Path

    import license_core

    old_appdata = os.environ.get("APPDATA")
    appdata = tempfile.mkdtemp()
    os.environ["APPDATA"] = appdata
    orig_parse = license_core.parse_card
    orig_cloud = license_core._cloud_call
    license_core._cloud_call = lambda *a: {"ok": False, "code": "not_found"}
    license_core.parse_card = lambda card: {
        "product": "NX", "days": 365,
        "machine_hash": b"\x00" * 6, "serial": "TEST"}
    try:
        prog = Path(tempfile.mkdtemp()) / "NXElectrodeAI"
        prog.mkdir(parents=True)
        (prog / "NXElectrodeAI.exe").write_text("old version")
        today = dt.date.today()
        data = {"card": "TEST", "product": "NX",
                "machine": license_core.machine_code(),
                "activated": today.isoformat(),
                "expiry": (today + dt.timedelta(days=365)).isoformat(),
                "last_seen": today.isoformat()}
        lic = Path(appdata) / "NXElectrodeAI" / "license.json"
        lic.parent.mkdir(parents=True)
        lic.write_text(json.dumps(data), encoding="utf-8")
        ok, msg, _ = license_core.check_license("NX", "NXElectrodeAI")
        assert ok, msg
        shutil.rmtree(prog)  # 模拟覆盖更新：程序目录全换，APPDATA 不动
        prog.mkdir(parents=True)
        (prog / "NXElectrodeAI.exe").write_text("new version")
        ok, msg, _ = license_core.check_license("NX", "NXElectrodeAI")
        assert ok, msg
        assert license_core.require_license("NX", "NXElectrodeAI") is True
        data["expiry"] = (today - dt.timedelta(days=1)).isoformat()
        lic.write_text(json.dumps(data), encoding="utf-8")
        assert not license_core.check_license("NX", "NXElectrodeAI")[0]
        data["expiry"] = (today + dt.timedelta(days=365)).isoformat()
        data["machine"] = "XXXX-XXXX-XXXX-XXXX"
        lic.write_text(json.dumps(data), encoding="utf-8")
        assert not license_core.check_license("NX", "NXElectrodeAI")[0]
    finally:
        license_core.parse_card = orig_parse
        license_core._cloud_call = orig_cloud
        if old_appdata is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = old_appdata




def test_v100_classification_and_sequence():
    from electrode_ai import build_checklist, spark_reference, summarize
    def hf(fid, cx, hint, size=20, area=400):
        f = face(fid, cx, 0, size=size, area=area); f.region_hint = hint; return f
    faces = [hf("A", 0, "清角", 10, 100), hf("B", 100, "胶位外"),
             hf("C", 200, "骨位", 2, 50), hf("D", 300, "胶位")]
    es = plan_electrodes(faces, Params(merge_distance=10))
    assert [e.category for e in es] == ["胶位外", "胶位", "骨位", "清角"], es
    assert [e.name for e in es] == ["E01", "E02", "E03", "E04"]
    assert spark_reference("精雕")["fine"] == 0.03
    assert spark_reference("薄骨", "石墨")["fine"] == 0.07
    cl = "\n".join(build_checklist(es))
    assert "基准台底面绝对不能动" in cl and "漏拆检查三法" in cl
    assert "XYZ" in cl and summarize(faces, es, Params())["checklist"]


def test_v100_special_types_spark_and_manual():
    def hf(fid, cx, hint):
        f = face(fid, cx, 0, size=20, area=400); f.region_hint = hint; return f
    es = plan_electrodes([hf("A", 0, "精雕"), hf("B", 100, "水口"),
                          hf("C", 200, "单边碰数"), hf("D", 300, "超声线")],
                         Params(merge_distance=10))
    by = {e.electrode_type: e for e in es}
    assert by["精雕电极"].rough_qty == 0 and by["精雕电极"].fine_qty >= 2
    assert by["精雕电极"].spark_gap_fine <= 0.03
    assert by["水口电极"].rough_qty == 0
    assert any("此面不放火花位" in m for m in by["单边碰数电极"].manual_checks)
    assert by["超声线电极"].spark_gap_fine <= 0.07
    assert all("以工厂标准为准" in e.spark_note for e in es)
    assert "人工确认" in report_csv(es)


def test_v100_mirror_hint_and_thin_rib():
    es = plan_electrodes([face("A", -50, 0, size=20, area=400),
                          face("B", 50, 0, size=20, area=400)],
                         Params(merge_distance=10))
    assert any("镜像共用候选" in m for e in es for m in e.manual_checks)
    rib = plan_electrodes([face("R", 0, 0, size=0.6, area=20)], Params())
    assert rib[0].electrode_type == "超薄骨位电极" and rib[0].rough_qty == 0
    p = parse_requirement("精雕,超声线")
    assert p.electrode_focus == "精雕" and p.spark_gap_fine <= 0.03
    reply, _ = chat_reply("检查清单", [], es, Params())
    assert "漏拆检查三法" in reply



def test_v101_cloud_license_mock():
    """云端卡密 mock:激活存凭证/复查禁用拦截/断网宽限/旧卡兼容。"""
    import datetime as dt
    import json
    import tempfile
    from pathlib import Path
    import license_core
    old_appdata = os.environ.get("APPDATA")
    os.environ["APPDATA"] = tempfile.mkdtemp()
    orig_cloud, orig_parse = license_core._cloud_call, license_core.parse_card
    calls = []
    try:
        # 云端激活成功
        license_core._cloud_call = lambda path, card, prod, mc: (
            calls.append((path, prod)) or
            {"ok": True, "expiry": "2027-12-31", "msg": "ok"})
        ok, msg = license_core.activate("NX-AAAA-BBBB-CCCC-DDDD", "NX", "NXElectrodeAI")
        assert ok, msg
        assert calls[0] == ("/license/activate", "NX")
        data = json.loads((Path(os.environ["APPDATA"]) / "NXElectrodeAI"
                           / "license.json").read_text(encoding="utf-8"))
        assert data["mode"] == "cloud" and data["expiry"] == "2027-12-31"
        # 24h 缓存:本地+联网检查都不再调云端
        calls.clear()
        assert license_core.check_license("NX", "NXElectrodeAI")[0]
        assert not calls
        # 过缓存后云端禁用 -> 拦截
        data["last_cloud_ok"] = (dt.date.today() - dt.timedelta(days=2)).isoformat()
        lic = Path(os.environ["APPDATA"]) / "NXElectrodeAI" / "license.json"
        lic.write_text(json.dumps(data), encoding="utf-8")
        license_core._cloud_call = lambda *a: {"ok": False, "code": "disabled",
                                               "msg": "卡密已被禁用"}
        ok, msg, _ = license_core.check_license("NX", "NXElectrodeAI")
        assert not ok and "禁用" in msg
        # 断网宽限:2 天前成功 -> 放行;10 天前 -> 拦截提示联网
        def down(*a):
            raise license_core._CloudDown("down")
        license_core._cloud_call = down
        ok, msg, _ = license_core.check_license("NX", "NXElectrodeAI")
        assert ok and "宽限" in msg
        data["last_cloud_ok"] = (dt.date.today() - dt.timedelta(days=10)).isoformat()
        lic.write_text(json.dumps(data), encoding="utf-8")
        ok, msg, _ = license_core.check_license("NX", "NXElectrodeAI")
        assert not ok and "联网" in msg
        # 启动本地校验不联网(allow_cloud=False)仍放行
        assert license_core.check_license("NX", "NXElectrodeAI",
                                          allow_cloud=False)[0]
        # 旧离线长卡:云端查不到(not_found)继续离线激活兼容
        license_core.parse_card = lambda card: {
            "product": "NX", "days": 0, "machine_hash": b"\x00" * 6,
            "serial": "OLD1"}
        license_core._cloud_call = lambda *a: {"ok": False, "code": "not_found"}
        ok, msg = license_core.activate("X" * 130, "NX", "NXElectrodeAI")
        assert ok, msg
        data = json.loads(lic.read_text(encoding="utf-8"))
        assert data["mode"] == "offline"
        assert license_core.check_license("NX", "NXElectrodeAI")[0]
    finally:
        license_core._cloud_call, license_core.parse_card = orig_cloud, orig_parse
        if old_appdata is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = old_appdata


if __name__ == "__main__":
    for name, fn in sorted(list(globals().items())):
        if name.startswith("test_"):
            fn()
            print("ok", name)
