# Cryptic V1.2.3-RC2 → GA 上线验收清单

> 本清单用于把当前安全修复候选版推进到正式商业发布（GA）。RC2 源码通过了本地自动化测试，但尚未连接商户 Cloudflare / TronGrid 生产账号，也未在真实 Windows 10/11 设备完成安装验收。所有标记为“必须”的步骤完成前，不应对外宣传为已完成生产验证。

## A. 管理员密钥

- [ ] 将 `Cryptic_ADMIN_ONLY_ED25519_PRIVATE_KEY.pem` 保存到仅管理员可访问的加密磁盘/密码库；不要放进源代码目录、客户端安装目录、Git、普通网盘或客户支持群。
- [ ] 将 `Cryptic_ADMIN_ONLY_OFFLINE_CARD_PRIVATE_KEY.pem` 单独保管；它只用于离线卡密签发，不可与云端签名密钥互换。
- [ ] 管理员电脑启用磁盘加密、强口令和 MFA；建立离线备份并记录访问人员。
- [ ] 如怀疑私钥泄露，停止签发，轮换密钥并发布固定新公钥的客户端版本；安排旧权益迁移。

## B. Cloudflare Worker / D1

从项目根目录进入 PowerShell：

```powershell
npx wrangler d1 create cryptic-production
```

将新建数据库返回的 `database_id` 填进 `wrangler.toml`，然后执行：

```powershell
npx wrangler d1 execute cryptic-production --remote --file=license-admin/schema.sql
npx wrangler secret put MERCHANT_WALLET
npx wrangler secret put TRONGRID_API_KEY
python license-admin/export_worker_secret.py C:\Secure\Cryptic_ADMIN_ONLY_ED25519_PRIVATE_KEY.pem
npx wrangler secret put ENTITLEMENT_SIGNING_PRIVATE_KEY_B64
npx wrangler deploy
```

- [ ] 商户钱包地址已通过独立 TRON 钱包核验，且明确使用 TRON 主网 USDT-TRC20；不要使用交易所充值地址，除非已确认可获得准确 TXID 和完整链上到账信息。
- [ ] D1 schema 执行无报错，表、索引均已存在。
- [ ] `GET https://<你的 Worker 域名>/v1/health` 返回 `ok:true`、`ready:true`。
- [ ] `wrangler tail` 或 Cloudflare 日志可查看请求错误；确认没有把私钥、设备令牌或完整支付凭证写入日志。
- [ ] 配置 D1 备份，至少完成一次独立库恢复演练；设置 Worker 5xx、D1 错误、TronGrid 429/5xx 告警。
- [ ] 生产 Worker URL 仅通过 HTTPS 提供给客户端：`CRYPTIC_CLOUDFLARE_WORKER_URL`。

## C. 真实支付端到端验收（必须使用小额真实测试）

- [ ] 使用新的测试设备注册，生成订单；核对套餐、唯一金额（六位小数）、收款钱包、到期时间。
- [ ] 在不同常见钱包/交易所测试最小提现金额与六位小数精度；确认没有自动四舍五入或扣手续费改变到账金额。
- [ ] 支付后等待 TRON 主网交易 solidified；提交正确 TXID，确认 Worker 使用固化交易正文、固化执行回执及官方 USDT Transfer 事件核验。
- [ ] 使用相同订单 + 相同 TXID 重试：应恢复同一权益，但会员时长和订单流水不得重复累加。
- [ ] 在另一台设备/另一订单提交相同 TXID：应拒绝，且不发放权益。
- [ ] 测试错误金额、错误收款地址、错误合约、失败回执、缺失日志、超时、429/503、过期订单、篡改 claim token；均不得开通权益。
- [ ] 测试网络在成功付款后中断；重连并重试应恢复服务端已完成的权益，不应要求客户重复转账。
- [ ] 核对 D1 orders / entitlements / referrals / audit_logs 记录一致，且无重复交易。

## D. Windows 10/11 x64 客户端验收（必须）

构建机要求 Python 3.11 x64、Node.js、Inno Setup 6：

构建机要求 Python 3.11/3.12 x64 和 NSIS（`makensis`）。从仓库根目录按 `README.md` 的“构建 Windows 发行版”一节执行 PyInstaller、组件自检和 NSIS 安装包构建步骤；本仓库不包含 `build/build_windows.ps1` 或 Inno Setup 脚本。

- [ ] 在干净 Windows 10 x64 和 Windows 11 x64 虚拟机安装、启动、退出、重启验证。
- [ ] 测试安装覆盖升级、卸载后用户数据保留、无管理员权限安装、目录不可写时回退到 `%APPDATA%`。
- [ ] 测试 DPI 100/125/150/200%、多显示器、主副屏切换、睡眠唤醒、热键注册/释放、快捷键冲突。
- [ ] 实测 OCR、截图、翻译引擎、剪贴板、日志轮转、网络断开/恢复。
- [ ] 验证 Windows DPAPI 密钥存储、API Key 不出现在 settings JSON、备份/恢复行为。
- [ ] 验证杀软误报、SmartScreen；正式发布前购买并配置代码签名证书，对 EXE 和安装包签名。
- [ ] 固定构建依赖版本并保存构建日志、SBOM、源码提交号和发行物 SHA-256；当前 requirements 是版本范围，不是锁定文件。

## E. 商业运营与支持准备（当前 RC2 尚不包含）

- [ ] 建立客服与订单查询流程，能按 TXID / 订单 ID 查单。
- [ ] 建立退款、撤销权益、补单、设备解绑/恢复的双人复核和审计流程；RC2 没有客户管理后台或公开管理员 API。
- [ ] 发布隐私政策、服务条款、退款政策、价格与税费说明；按经营主体所在地和客户所在地完成合规审查。
- [ ] 建立状态页、值班告警、客服响应时间、故障通知和数据泄露应急流程。
- [ ] 明确离线卡密和在线 USDT 支付的售后规则，以及私钥轮换/旧凭证迁移政策。

## GA 放行标准

只有 A–E 中所有“必须”项目均有可审计证据，且支付、权益、安装升级与恢复演练全部通过，才能将 RC2 标记为 GA。自动化单测通过不能替代真实生产支付或 Windows 实机验收。
