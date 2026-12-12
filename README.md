# NX12.0 AI 自动拆电极插件 v0.2.2

先按网上 UG 拆电极/拆铜公教程整理成配套 skill(`skill/SKILL.md`),
再把 skill 的规则做进插件。插件可选择大模型,也可以完全离线用本地规则。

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
申请并复制 Key -> 粘贴到 API Key 框 -> 保存选择 -> 测试连接。
可选 DeepSeek、通义千问、Kimi、智谱 GLM、OpenAI、自定义接口,都要填 Key;
本地规则和 Ollama 是无需 Key 的兜底选项。
Key 也可以放环境变量 AI_ELECTRODE_API_KEY,不写进配置文件。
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

软件启动时自动检查新版本，也可以点主界面右上角「检查更新」。更新包托管在 GitHub：https://github.com/ahaha132/nx12-electrode-ai-plugin/releases ，有新版弹窗确认后自动下载、校验、替换 exe 并重启，配置和密钥不受影响。

发新版：打标签推送即可，GitHub 自动编译 exe 并发布 Release。例如 `git tag v0.4.1 && git push origin v0.4.1`。
