# NX12.0 AI 自动拆电极插件 v1.0.1

先按网上 UG 拆电极/拆铜公教程整理成配套 skill(`skill/SKILL.md`),
再把 skill 的规则做进插件。插件可选择大模型,也可以完全离线用本地规则。

## v1.0.1

- 卡密接云端:新卡为云端卡(NX-XXXX…),激活联网验证一次、绑机,
  可远程禁用/解绑;启动本地放行、后台复查不卡界面,24 小时缓存,
  断网宽限 7 天。旧离线签名卡继续兼容,已导入云端的以云端状态为准。
  激活凭证存 `%APPDATA%\NXElectrodeAI\license.json`,更新不重复输卡。

## v1.0.0(正式版)

UG 拆电极课 233 小节全看完后校准:
- 完整 skill 同步进插件 `skill/`(含全课实看笔记)。
- 电极分类补全:胶位外/胶位/骨位/超薄骨位/清角/封胶尖角/碰穿/水口/
  超声线/精雕/外观/无基准台/单边碰数/异形基准台/斜顶/线割/车床;
  几何能判断的自动判断,判断不了的进「人工确认」清单不硬猜。
- 编号按拆分顺序:胶位外→胶位→骨位→清角→其它。
- 火花位按类型给参考(精雕约0.03只做精公、水口只一个精公、
  薄骨/超声线降火花),标注以工厂标准为准。
- 基准台底面不能动警告、镜像共用候选提示、检查清单
  (漏拆三法、放电图逐张查 XYZ/C 角),导出附 检查清单.txt。
- UI:主按钮固定底部操作栏,左侧参数可滚动,长任务后台线程+进度+取消,
  大模型失败回退本地规则;窗口恢复位置钳制在屏幕内。
- 卡密激活一次,更新不重复验证;Key 在设置里填,存本机数据目录。

## v0.4.5

- 新增卡密激活：首次打开面板会弹激活窗口，输入卡密激活后才能使用；
  授权存 `%APPDATA%\NXElectrodeAI\license.json` 并绑定本机，过期需续费重新激活。
  NX 内嵌运行（Ctrl+U / 菜单）同样校验授权，未激活会报错退出，
  请先打开面板激活一次。后台查更新（`--check-update-bg`）不受卡密影响。

## v0.4.4

- 修复自动更新报错「Failed to load Python DLL _MEI...python312.dll」：
  根源是旧版 PyInstaller onefile + bat copy 覆盖运行中的 exe。
  改为 onedir + NSIS Setup 安装包：更新时下载 Setup 到临时目录，
  校验大小和 SHA256 后等软件退出再静默安装到
  `%LOCALAPPDATA%\Programs\NXElectrodeAI` 并自动重启，
  已有 config.json（含 API Key）不会被覆盖。
- 注意：v0.4.2 及更早的旧版没法靠自动更新升上来，
  需要手动下载一次 `NXElectrodeAI-v1.0.1-Setup.exe` 安装，
  之后就能正常自动更新。

## v0.2.2

- 大模型名单更新到最新款:DeepSeek 默认 `deepseek-v4-pro`(V4 Pro),可选 `deepseek-flash`;通义千问 Qwen3、Kimi K2.6/K3、智谱 GLM-5 系列、OpenAI GPT-5.6 系列。模型名改成下拉可选,也可手填。

## 新增
- 配套 skill:拆分原则、成形方法、基准台/校表位、火花位、粗精公、检查交付。
- 产品类型预设:标准(精公0.075/粗公0.225)、精密外观、机壳玩具、
  小件镜面、大模深腔。说「精密外观,两粗一精」即可,明确写的火花位优先。
- 电极自动分类:整体电极 / 骨位电极 / 清角散公 / 斜面电极。
- 直身位、校表位单边、模口延伸进入参数和报告;报告增加类型、备料尺寸、
  基准台尺寸。筋条小端、校表位太小、落差过大等会给出警告。
- 大模型选择页:本地规则、DeepSeek、通义千问、Kimi、智谱 GLM、OpenAI、
  Ollama 本地模型、自定义 OpenAI 兼容接口。可改模型名和接口地址,
  可测试连接。Key 只存本机 config.json,不要把填了 Key 的包发给别人。
- NX 内实验性抽面开关(`experimental_extract_face`,默认关):
  打开后尝试用 NXOpen ExtractFaceBuilder 把每组面抽成片体。

## 快速开始
1. NX12 里打开零件,按 `Ctrl+U`,选择 `nx12/application/AI_Electrode_NX12.py`。
   生成预览毛坯+基准台和 `AI_Electrode_Report.csv`,原零件不修改。
2. 装菜单:运行 `install_to_nx12.bat`(只在有 UGII_USER_DIR 时复制文件)。
3. AI 面板:运行 `start_ai_panel.bat`。左边模型与要求、电极参数,
   右边电极清单表和 AI 对话,大模型/API Key 在右上角「设置」里。
   表格双击火花位可改单个电极。导出会同步 config.json。

## 中文要求示例
`紫铜,精密外观,两粗一精,基准台15,校表位8,直身位4,延伸1,最大电极60`
支持:材料、产品类型、粗精公数量、火花位、基准台、校表位、直身位、
延伸、避空、最大电极、合并距离、毛坯余量。

## 大模型怎么选(用 API Key 的那种)
默认就是 DeepSeek。点面板右上角「设置」:选模型 -> 点「去官网获取 Key」
申请并复制 Key -> 粘贴到 API Key 框(遮挡显示、右键粘贴) -> 保存 -> 测试连接。
可选 DeepSeek、通义千问、Kimi、智谱 GLM、OpenAI、自定义接口,都要填 Key;
本地规则和 Ollama 是无需 Key 的兜底选项。
Key 按服务商分别保存在本机 `%APPDATA%\NXElectrodeAI\keys.local.json`,
填一次长期有效,覆盖更新/重装不用重填,切换服务商自动显示对应的 Key。
API Key 只在「设置」里填一次,软件自动保存到本机数据目录,更新不丢、不用另外配置。
大模型只把要求转成参数或解释拆分,参数过本地校验,不能直接执行 NX 操作。

## 边界(重要)
- 火花位等数值来自教程参考,各厂标准不一致,以你的工厂标准为准。
- 生成的仍是预览毛坯+基准台;抽面是实验功能,延伸、缝合/加厚、
  火花位偏置还没自动完成。没有在真实 NX12 上实测,第一次用副本零件试。
- 若你的 NX 有 Electrode Design 许可证,原生向导(放电面、毛坯、夹持、
  干涉检查、电极图/BOM)可能更完整,本插件定位是自动分组+参数+清单。

## 目录
- `skill/SKILL.md` 配套拆电极 skill(教程整理,含来源)
- `engine/electrode_ai.py` 核心规则、中文解析、对话、大模型调用
- `engine/models.py` 大模型供应商预设
- `engine/gui.py` AI 面板
- `nx12/application/AI_Electrode_NX12.py` NX12 内插件脚本
- `tests/test_core.py` 测试:`python tests/test_core.py`


## 自动更新

软件启动时自动检查新版本，也可以点主界面右上角「检查更新」。更新托管在 GitHub：https://github.com/ahaha132/nx12-electrode-ai-plugin/releases 。有新版弹窗确认后，自动下载 Setup 安装包到 `%TEMP%\NXElectrodeAI-update`，校验文件大小和 SHA256（不符自动重下一次），然后等软件退出、静默安装（`/S`，不需要管理员权限）到 `%LOCALAPPDATA%\Programs\NXElectrodeAI` 并自动重启；安装目录里的 config.json 不会被覆盖；API Key 和卡密激活状态存在 `%APPDATA%\NXElectrodeAI`，更新不受影响、不用重填/重新激活。只接受 Setup 安装包做自动更新，zip 只是手动下载备用；v0.4.2 及更早版本需手动下载 Setup 安装一次。

发新版：改 `engine/updater.py` 里的 `APP_VERSION` 后推送 main（或打 `v*` 标签），GitHub Actions 会跑测试、用 PyInstaller onedir 编译、用 NSIS 打 Setup 安装包和 zip、生成 version.json 并发布 Release；同版本 Release 已存在时自动跳过。
