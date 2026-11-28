# Cryptic Cloud Commerce 后端部署手册（V1.2.3-RC2）

> 生产支付必须先部署并验证本 Worker。未配置 HTTPS Worker、D1、商户钱包和签名私钥时，客户端会拒绝通过 TXID 本地开通会员。

## 1. 需要准备

- Cloudflare 账号及 Workers/D1 权限。
- 一台商户专用 TRON 地址，只用于接收官方 USDT-TRC20。
- TronGrid API Key（建议配置，避免公共 API 限流）。
- 云端权益签名私钥：单独交付的 `Cryptic_ADMIN_ONLY_ED25519_PRIVATE_KEY.pem`。**禁止放进客户端 ZIP、Git、公开网盘或发送给客户。**
- 离线卡密签发私钥：单独交付的 `Cryptic_ADMIN_ONLY_OFFLINE_CARD_PRIVATE_KEY.pem`。它与云端签名私钥分离，同样不得发送给客户。
- Python 3.11、Node.js/Wrangler。

## 2. 创建 D1

在本目录的上级项目根目录执行：

```powershell
npx wrangler d1 create cryptic-production
```

把返回的 database_id 填入项目根目录 `wrangler.toml` 的 `database_id`。

执行 schema：

```powershell
npx wrangler d1 execute cryptic-production --remote --file=license-admin/schema.sql
```

检查表已创建：

```powershell
npx wrangler d1 execute cryptic-production --remote --command "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name;"
```

## 3. 配置 Worker Secrets

```powershell
npx wrangler secret put MERCHANT_WALLET
npx wrangler secret put TRONGRID_API_KEY
```

配置 `ENTITLEMENT_SIGNING_PRIVATE_KEY_B64`。先将单独的 PEM 私钥复制到管理员电脑安全目录（不要复制到客户端源码/发布目录），再运行：

```powershell
python license-admin/export_worker_secret.py C:\Secure\Cryptic_ADMIN_ONLY_ED25519_PRIVATE_KEY.pem
```

复制命令输出的单行 Base64，执行：

```powershell
npx wrangler secret put ENTITLEMENT_SIGNING_PRIVATE_KEY_B64
```

粘贴 Base64 后回车。不要把 Base64 输出写入源码、日志、聊天记录或 `.env`。

## 4. 部署

项目根目录包含 `wrangler.toml`。部署：

```powershell
npx wrangler deploy
```

部署成功后检查：

```powershell
curl https://YOUR-WORKER.YOUR-SUBDOMAIN.workers.dev/v1/health
```

期望得到 `ok: true` 和 `service: cryptic-commerce`。

## 5. 客户端指向 Worker

把 Worker 的 HTTPS URL 设置到客户端运行环境变量：

```powershell
setx CRYPTIC_CLOUDFLARE_WORKER_URL "https://YOUR-WORKER.YOUR-SUBDOMAIN.workers.dev"
```

设置后重新启动程序。正式构建也可在发布环境中写入该 Worker URL；不要把任何 Worker Secret 打进客户端。

## 6. 实际支付步骤

1. 客户在会员中心选套餐并点击“生成支付订单”。
2. Worker 返回 30 分钟有效的唯一金额（精确到 0.000001 USDT）。
3. 客户必须通过 TRON/TRC20 向商户地址精确转账该金额。
4. 等交易在 TronGrid 可查询且执行状态为 SUCCESS 后提交 TXID。
5. Worker 自己查询 TronGrid，再核验交易成功状态、时间戳、官方 USDT 合约、收款地址和精确金额。
6. D1 batch 事务以 TXID 主键唯一认领订单；重复 TXID/重复订单不再发放权益。
7. Worker 以 Ed25519 服务端私钥签发最长 24 小时的权益凭证，客户端用内嵌公钥验签。客户端不持有签发密钥。

**提醒：** 不要让客户按标价而不是“生成订单”给出的唯一金额付款。交易所提现可能会对精度或最小提现金额有限制，须在正式宣传前用常见钱包/交易所实测。

## 7. 监控、备份和事故处理

- 在 Cloudflare Dashboard 启用 Worker 请求/错误监控与告警。
- 对 D1 设置备份流程，定期导出并在隔离数据库演练恢复。
- 每日检查 `audit_logs`、异常 401/409/429、Worker 5xx、TronGrid 429。
- 管理员人工退款/撤销需要新增受审计管理接口；本 RC2 不提供公开管理端点，不能直接在客户设备本地改写 VIP 状态。
- 云端签名私钥疑似泄露时立即轮换 Worker Secret，并发布更新了 `core/entitlements.py` 公钥的客户端版本；离线卡密私钥泄露时单独轮换 `core/license_client.py` 中的离线公钥。旧公钥移除前要完成有效权益迁移计划。
- 离线发卡时显式指定 `--private-key-pem`，默认使用单独的离线卡密私钥，不要复用云端私钥。
- 设备凭据丢失后的解绑/恢复目前必须由运维人员按 D1 记录人工处理，需核实用户身份并写入审计记录。

## 8. 当前限制 / GA 前必须完成

- 本 Worker 尚未部署到你的 Cloudflare 账号，未执行真实 D1 并发压测、生产 TronGrid 交易或钱包/交易所端到端实测。
- 没有客户管理后台、自动退款、发票、人工订单调整/撤销、邮件通知、客服工单或设备解绑 UI。
- 没有自动续费或自动更新机制。
- 没有 Windows 签名证书，因此发布 EXE 可能触发 SmartScreen/杀软提示。
- `MERCHANT_WALLET` / Worker 域名 / D1 ID 必须由你在生产账号实际配置；不能从源码包推断或伪造。

在这些事项完成并通过 Windows 10/11 实机验收之前，将该版本视为 **安全修复候选版（RC2）**，而不是已验证 GA。
