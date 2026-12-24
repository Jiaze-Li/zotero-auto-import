# zotero-auto-import

轻量的 macOS 工具：把 `~/Downloads` 里**已经发表且包含 DOI** 的论文 PDF 导入本地 Zotero，并放进合适的文件夹。预印本（arXiv、bioRxiv、SSRN 等）和普通 PDF 完全不动。

## 流程

1. 扫描 `~/Downloads/*.pdf`，从前两页文本和 PDF 元数据里找已发表的 DOI；找不到就跳过。
2. 从 `~/Zotero/zotero.sqlite` 的临时副本读取 Zotero 文件夹树（不锁库）。
3. 调用本地 CLI agent（按顺序自动检测 `claude` / `codex` / `gemini` / `ollama`）选择目标文件夹。AI 只做这一步。
4. 弹出审核窗口，可改选目标文件夹、逐篇 Ignore，或 Import All / Ignore All。
5. 确认导入的论文通过本地 Zotero 插件直接导入目标文件夹，并由 Zotero 自动识别元数据；确认入库后，原 PDF 移到废纸篓。

插件不可用时，退回 `open -a Zotero` 导入，此时不会自动归类，只在通知里给出建议文件夹。

审核窗口弹出时不抢键盘焦点，点击窗口后才响应按键。窗口打不开时会通知并暂停自动导入，不再调用 AI；重新运行安装脚本后恢复。

忽略的论文留在 Downloads，之后不再提示（直接关闭审核窗口等于 Ignore All）；用 `--ignore-seen` 可重新处理。

> 论文文件名、DOI、前两页的部分文本和 Zotero 文件夹名会发给所选的 CLI agent。不想外传可用 `--agent ollama`。

## 依赖

- macOS、Zotero 7+、Xcode Command Line Tools（编译审核窗口）
- Python 3.9+，以及 `pypdf` 或 `pdftotext` 之一：`python3 -m pip install pypdf` 或 `brew install poppler`
- 上述任意一个 CLI agent

## 安装

```bash
git clone https://github.com/Jiaze-Li/zotero-auto-import.git
cd zotero-auto-import
./install_background_check.sh
```

脚本会编译审核窗口、打包插件，并安装 LaunchAgent，在 `~/Downloads` 有变化时自动运行。

然后在 Zotero → 工具 → 插件 中安装 `build/zotero-local-auto-import.xpi`。

移动项目文件夹后需要重新运行安装脚本。停用后台监听：

```bash
./uninstall_background_check.sh
```

## 手动运行

```bash
python3 zotero_auto_import.py --dry-run   # 只分类并记录，不弹窗、不导入
python3 zotero_auto_import.py             # 正式运行
```

| 参数 | 作用 |
| --- | --- |
| `--agent claude` | 指定 agent（`claude` / `codex` / `gemini` / `ollama`） |
| `--no-review` | 跳过审核窗口，全部接受 |
| `--archive-dir <路径>` | 导入后把原 PDF 移到该文件夹，而不是废纸篓 |
| `--delete` | 导入后永久删除原 PDF |
| `--ignore-seen` | 重新处理已导入或已忽略过的文件 |

环境变量：`DOWNLOADS_DIR`、`ZOTERO_DATA_DIR`、`ZOTERO_CLI_AGENT`、`OLLAMA_MODEL`。

## 文件

| 路径 | 内容 |
| --- | --- |
| `zotero_auto_import.py` | 主程序 |
| `ReviewDialog.swift` | 审核窗口 |
| `zotero-plugin/` | Zotero 插件源码，只在本机提供导入接口 |
| `build/` | 编译产物，不进仓库 |
| `~/.local/state/zotero_auto_import*` | 日志、已处理和已忽略记录、本机随机 token，不进仓库 |
