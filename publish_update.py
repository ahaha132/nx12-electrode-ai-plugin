# -*- coding: utf-8 -*-
"""发布新版时用：给更新包算 SHA256，生成 version.json。

用法：
  python publish_update.py WeChatPublisher-v0.4.0-exe.zip 0.4.0 https://你的域名/WeChatPublisher-v0.4.0-exe.zip "更新说明"

然后把更新包和 version.json 一起上传到托管处（GitHub/Gitee/腾讯云服务器），
用户软件里填的更新地址指向 version.json 即可。
"""
import hashlib
import json
import sys
from pathlib import Path


def main():
    if len(sys.argv) < 4:
        print(__doc__)
        sys.exit(1)
    pkg, version, url = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    notes = sys.argv[4] if len(sys.argv) > 4 else ""
    data = {
        "version": version,
        "download_url": url,
        "sha256": hashlib.sha256(pkg.read_bytes()).hexdigest(),
        "notes": notes,
    }
    out = Path("version.json")
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已生成 {out}：\n{json.dumps(data, ensure_ascii=False, indent=2)}")
    print("把更新包和 version.json 上传到同一托管处，用户下次启动就会收到更新提示。")


if __name__ == "__main__":
    main()
