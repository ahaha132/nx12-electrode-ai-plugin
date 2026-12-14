# -*- coding: utf-8 -*-
"""发布新版时用：给 Setup 安装包（和可选 zip）算 SHA256/大小，生成 version.json。

用法：
  python publish_update.py <setup.exe> <version> <setup_url> [notes] [zip] [zip_url]

例：
  python publish_update.py NXElectrodeAI-v0.4.5-Setup.exe 0.4.5 \
      https://github.com/ahaha132/nx12-electrode-ai-plugin/releases/download/v0.4.5/NXElectrodeAI-v0.4.5-Setup.exe \
      "v0.4.5 更新" NXElectrodeAI-v0.4.5.zip \
      https://github.com/ahaha132/nx12-electrode-ai-plugin/releases/download/v0.4.5/NXElectrodeAI-v0.4.5.zip

然后把 Setup（和 zip）、version.json 一起传到 GitHub Release，
软件里的自动更新只认安装包：download_url 指向 Setup，
setup_url/setup_sha256/setup_size 与之相同，zip 只作手动下载备用。
"""
import sys
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass
import hashlib
import json
import sys
from pathlib import Path


def _sha_size(path):
    h = hashlib.sha256()
    size = 0
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 256)
            if not chunk:
                break
            h.update(chunk)
            size += len(chunk)
    return h.hexdigest(), size


def main():
    if len(sys.argv) < 4:
        print(__doc__)
        sys.exit(1)
    setup, version, setup_url = Path(sys.argv[1]), sys.argv[2].lstrip("vV"), sys.argv[3]
    notes = sys.argv[4] if len(sys.argv) > 4 else ""
    zip_path = Path(sys.argv[5]) if len(sys.argv) > 5 else None
    zip_url = sys.argv[6] if len(sys.argv) > 6 else None
    if not setup.is_file() or setup.suffix.lower() != ".exe":
        print(f"错误：Setup 安装包不存在或不是 .exe：{setup}")
        sys.exit(1)
    if (zip_path is None) != (zip_url is None):
        print("错误：zip 和 zip_url 必须一起给，或者都不给。")
        sys.exit(1)
    if zip_path is not None and not zip_path.is_file():
        print(f"错误：zip 不存在：{zip_path}")
        sys.exit(1)

    sha, size = _sha_size(setup)
    data = {
        "version": version,
        "download_url": setup_url,
        "sha256": sha,
        "size": size,
        "setup_url": setup_url,
        "setup_sha256": sha,
        "setup_size": size,
        "notes": notes,
    }
    if zip_path is not None:
        zip_sha, zip_size = _sha_size(zip_path)
        data["zip_url"] = zip_url
        data["zip_sha256"] = zip_sha
        data["zip_size"] = zip_size
    out = Path("version.json")
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已生成 {out}：\n{json.dumps(data, ensure_ascii=False, indent=2)}")
    print("把 Setup（和 zip）和 version.json 上传到同一 Release，用户下次启动就会收到更新提示。")


if __name__ == "__main__":
    main()
