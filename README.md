# Cryptic 翻译助手 V1.2.4 · 商业发行版

Windows 桌面实时翻译工具：输入翻译 + 截图原地翻译 + 实时穿透翻译，三模块共用一套
翻译引擎与「翻译墙」历史。本版本在前一版（RC2）基础上完成**安全加固、稳定性修复、
交互与排版打磨**，并把全部修复固化成可执行回归测试。

---

## 一、这个版本改了什么

### 安全（授权链）

| 编号 | 问题 | 修复 |
|---|---|---|
| C1 | 客户端信任池里混入「32 字节全零种子」对应的 Ed25519 公钥（`3b6a27bc…`）。该种子是公开常量，任何人都能离线签出任意机器码的终身卡密。 | 从信任池彻底移除；新增**信任根自检**：加载时用一批公开种子推导公钥，命中即拒绝并告警；`--self-check` 会输出结果。 |
| C8 | 卡密「一码一次」按**签名原文**去重，同一签名换 HEX / BASE64URL / 大小写即被视为新卡，可无限叠加时长。 | 改为对**解码后的 64 字节签名 + 机器码 + 到期日**做哈希，三种编码归一；同时保留旧 ID 判定，老卡重放依旧拦截（幂等迁移）。 |

### 稳定性

| 编号 | 问题 | 修复 |
|---|---|---|
| C5 | `secrets.bin` 损坏 → 启动即崩（`UnicodeDecodeError`），且商业功能永久锁死；迁移旧明文 Key 时还会先删明文再写加密库，失败即丢密钥。 | 凭据库：读取失败→隔离成 `.corrupt-时间戳` →尝试 `.bak` 恢复→重建，全程不抛异常；写入失败不再中止。明文 Key 改为**加密库写成功后才删**，失败保留并在下次启动重试。 |
| C9 | 状态文件是合法 JSON 但缺 `users` 键时，整份状态被覆盖成默认值（订单、已核销卡密、翻译墙一起清空）。 | 改为**增量迁移**：缺什么补什么，其余字段原样保留；`next_wall_id` 按现有最大 id 推导。 |
| C6 | `load → 修改 → save` 不在同一临界区，并发时会静默丢更新（翻译墙卡片消失、会员字段回滚）。 | 新增 `AppConfig.update_state()`，整段持锁；会员引擎、权益同步全部改走它。 |
| C7 | 翻译缓存落盘不带时间戳，每次重启都把过期条目「续期」；缓存路径写死在模块常量，打包后落进 `%TEMP%\_MEIxxxx`，重启即失效。 | 落盘格式改为 `{key: [时间戳, 译文]}`，旧格式按文件 mtime 判定过期；路径由 `AppConfig.data_dir` 注入；新增 `flush_now()` 保证退出前落盘。 |
| C2 | 断网探针用 `socket.gethostbyname("8.8.8.8")`——IP 字面量不产生任何网络 I/O，断网也返回成功，网络状态永远显示「在线」；同时 `socket.setdefaulttimeout()` 是**进程级**全局设置，会拖累所有请求。 | 改为真实域名 DNS 解析 + TCP:53 握手双重探测，局部超时，不碰全局设置。 |
| C5′ | 英文系统（代码页 cp1252）下 `--self-check` 打印中文直接 `UnicodeEncodeError`。 | 启动统一把 stdout/stderr 置为 UTF-8 + replace。 |

### 交互与稳定性（穿透层 / 热键）

| 编号 | 问题 | 修复 |
|---|---|---|
| C4 | 框选挂起凭单存在**共享字段**里，两次框选叠加时被覆盖；旧截图线程回来用错凭单恢复，穿透层会**永久不可见**，只能重启。 | 每个框选会话自带凭单，闭包传给截图线程；恢复与解锁都在 `finally` 路径执行，异常也不漏。 |
| C4′ | 挂起/恢复用「嵌套深度」当凭单：两次嵌套后第一次 restore 把深度减到 1，第二张凭单值就再也不匹配，穿透层永远不恢复。 | 改为「单调递增凭单 + 待恢复集合」：每张只能用一次、重复恢复幂等、全部归位才真正显示。 |
| C3 | 低级键盘钩子在普通按键分支 `return 0` 却不调 `CallNextHookEx`（等于跳过整条钩子链）；被吞的前缀键（如 `Ctrl+K`）在弦失败/超时时**永不回放**，用户按键凭空消失；默认键位 `Ctrl+K+1..5` 与 VSCode/浏览器等大量软件冲突。 | 所有未处理按键显式走 `CallNextHookEx`；被吞的前缀键在弦失败、超时、松开修饰键、进入录制四种路径下用 `SendInput` 原样回放；默认键位改为 `Alt+1..5`，老配置自动迁移（仅迁移「从未改过」的项）。 |
| D1 | `--self-check` 在 `QApplication` 之前就构造 QWidget，装了 PySide6 的机器上必崩（`Must construct a QApplication before a QWidget`），README 里的自检命令形同虚设。 | 先建 QApplication 再建窗口；顺带加入信任池自检与启动告警输出。 |

### 界面与排版

- **字体/圆角/间距全部归一到设计令牌**：清掉 5 处半像素字号（11.5/12.5）、3 处非字阶字号（10/21/24），圆角统一到 8/12/16/24，间距回到 4px 栅格（有自动化测试守着）。
- **浅色主题对比度**：`accent_primary #007AFF → #0066CC`、`semantic_success #34C759 → #1B7F35`、`semantic_danger #FF3B30 → #D70015`、`semantic_warning #FF9500 → #B25000`。原配色小字号对比度只有 2.0~3.7:1，状态点几乎看不清；现在全部通过 WCAG 2.1 AA（4.5:1）。
- **输入区对齐**：发送按钮原来 54×34，输入框最小 38 高，二者不齐；现在同高 38、底部对齐、圆角统一。
- **顶栏**：图标按钮统一 26×26；邀请徽章从 19 高提到 26 高，与整组按钮同基线。
- **侧栏图标**：修掉一处「把内部标识符 `glyph:xxx` 当文字画出来」的渲染缺陷（改图标后触发），所有形态（矢量/国旗/本地图片）统一入口。
- **未翻译卡片不再重复三遍**：离线兜底时原文会被原样当译文返回，旧版于是把同一句话排成「原文 / 译文 / ↳原文」。现在只留一行并显式标注「离线兜底 · 未翻译」，不伪装成已翻译。
- **设置窗口** 720×560 → 860×660，7 个页面不再挤；修复热键页仍写着「Ctrl+K 预留槽位」的过时说明；修复会员页过长的占位文案被截断。

### 新增

- `--diagnose`：安装完整性诊断。逐项确认 PySide6 / Pillow / cryptography / requests / numpy /
  onnxruntime / cv2 / shapely / pyclipper / rapidocr 以及 **3 个 OCR 模型文件**是否真的在包内，
  并输出结论。装完打不开截图翻译时，先跑这个。
- 设置中心「截图模块」页新增 OCR 组件状态行（就绪/缺失 + 缺失项），不用等框选才发现不能用。

---

## 二、运行与自检

```powershell
python -m compileall -q core ui main.py
python main.py --self-check      # 启动冒烟 + 授权信任根自检
python main.py --diagnose        # 组件完整性诊断（OCR 模型是否齐全）
python -m unittest discover -s tests -v
```

测试套件当前包含 **60 个测试函数**（以 pytest 收集结果为准），覆盖：

- `test_commerce_security.py` / `test_d1_idempotency.py`：原有支付/权益/Worker 幂等用例
- `test_hardening_v124.py`：C1/C8 伪造与重放、C5 凭据库损坏自愈、C9 缺键迁移、C6 并发丢更新、
  C7 缓存 TTL、C2 探针、C3 钩子链与键位、C4 凭单配对、D1 自检入口
- `test_ui_discipline.py`：字号/圆角令牌、主题对比度 AA、控件尺寸关系、卡片去重

## 三、构建 Windows 发行版

**在真实 Windows 10/11 x64 + Python 3.11/3.12 上（推荐）**：

```powershell
pip install -r requirements-windows.txt
pyinstaller Cryptic.spec --noconfirm --clean
# 产物：dist\Cryptic翻译助手_1.2.4.0\ ，自检：
dist\Cryptic翻译助手_1.2.4.0\Cryptic翻译助手.exe --diagnose
$appDir = (Resolve-Path 'dist\Cryptic翻译助手_1.2.4.0').Path
New-Item -ItemType Junction -Path 'dist\cryptic_package' -Target $appDir | Out-Null
makensis /DAPPDIR=dist\cryptic_package "/DASSETDIR=$PWD\assets" "/DLICENSEFILE=$PWD\LICENSE.txt" "/DOUTFILE=$PWD\Cryptic_Translator_1.2.4_Setup.exe" build\Cryptic_installer.nsi
```

**在 Linux + Wine 交叉构建**（本次发行版就是这么打出来的）：

```bash
bash build/build_release_wine.sh /path/to/source /path/to/output
```

该脚本会以 `CRYPTIC_SKIP_OCR_HOOKS=1` 跳过会 `import numpy` 的 hook（某些 Wine 的
`ucrtbase` 缺 `crealf`，会让 PyInstaller 的分析子进程直接中止），构建完成后把
numpy / onnxruntime / cv2 / rapidocr / shapely / pyclipper / tqdm **原样装配进 `_internal`**，
并逐个比对文件数与字节数，确保 1:1 无遗漏。

## 持续集成与安装包下载

每次向 `main` 推送或创建面向 `main` 的 Pull Request，GitHub Actions 都会在 Windows x64 runner 上运行 Python/Worker 测试、构建应用、执行打包诊断并生成 NSIS 安装包。成功运行产生的 `Cryptic-V1.2.4-Windows-x64` 构件包含安装程序和 SHA-256 文件，保留 30 天，可从[仓库 Actions 页面](https://github.com/uuaxi/cryptic-translator/actions/workflows/windows-build.yml)下载。

## 四、云端支付（可选）

签约支付需要先部署 Cloudflare Worker + D1，见 `license-admin/DEPLOY_CLOUDFLARE_D1.md`。
未配置时客户端会明确提示「云端会员服务未正确配置」，**不会**在本地凭 TXID 开通会员。

客户端内嵌的只有公钥；权益签名私钥与离线卡密签发私钥必须保存在服务端/发卡台，
绝不能进入客户端源码包或 EXE。

## 五、目录结构

```
core/          引擎层：翻译、OCR、授权、权益、状态存储、热键、缓存
ui/            界面层：主窗、设置中心、三大截图模块、原子组件、主题令牌
tests/         回归测试（含本轮新增的加固与界面纪律用例）
license-admin/ Cloudflare Worker + D1 发卡/支付后端
build/         Windows 构建脚本（NSIS 安装包 + Wine 交叉构建）
assets/        图标资源
```

## 六、已知限制

- 安装包未做代码签名，首次运行可能出现 SmartScreen 提示（选择「更多信息 → 仍要运行」）。
- Windows N 版（无 Media Feature Pack）缺少 Media Foundation，OpenCV 可能加载失败，
  进而影响截图 OCR；标准版 Windows 10/11 不受影响。
- 实时穿透翻译依赖屏幕像素变化检测，全屏独占的游戏/受保护视频（DRM）无法捕获。
- 机器翻译结果仅供参照，法律/医疗/金融等高风险内容请人工确认。

## 环境变量配置与源码安全

复制 `.env.example` 为 `.env` 后填写需要使用的服务凭据；`.env` 已在 `.gitignore` 中排除。
客户端可选配置包括 DeepSeek、Qwen、OpenAI、Cloudflare Worker、TronGrid 与 UI 字体。
云端 Worker 的商户钱包和签名私钥仍应通过 Cloudflare Worker Secrets 配置，不能写入客户端 `.env` 或源码。

本仓库不包含依赖锁文件。正式 Windows 发布前，应在目标 Windows x64 + Python 3.11/3.12 构建环境生成并归档经过验证的锁文件、SBOM 和构建日志。
