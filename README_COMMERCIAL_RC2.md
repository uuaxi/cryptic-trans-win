> ⚠️ 本文件是 V1.2.3-RC2 的历史记录，已被根目录 README.md（V1.2.4）取代。

# Cryptic 翻译助手 V1.2.3-RC2（商业安全修复候选版）

## 版本说明

该版本基于用户提供的 V1.2.2 源码进行修复。它不是已经在用户的生产 Cloudflare 账号、TronGrid 账号和 Windows 实机完成验收的正式 GA 发行版。

## 本轮修复

- 移除客户端硬编码共享 HMAC 作为 VIP 授权根；会员状态只认可服务端 Ed25519 权益凭证或商户签名离线卡密。
- 禁止客户端只凭 TXID/客户端传入金额本地开通会员。
- 新增 Cloudflare Worker + D1 商业后端：设备凭据、唯一金额支付订单、服务端链上核验、TXID D1 原子唯一认领、短期签名权益凭证、跨设备邀请码及奖励账本。重复提交相同订单/TXID 可幂等恢复，不会二次累加会员时长。
- Worker 独立校验 TronGrid 交易成功状态、TXID、区块时间戳、USDT-TRC20 合约、收款地址和订单唯一金额。
- 缺失/非法/过旧/明显未来时间戳拒绝；云端没配置、网络失败、非 200、无效响应全部失败关闭。
- 本地 JSON 同目录临时文件、flush/fsync、原子替换、`.bak` 与 `.corrupt-*` 保留恢复。
- Windows DPAPI 凭据存储 API Key、设备 token 和支付订单 token；JSON 设置不再写入 API Key。
- 自定义 LLM Base URL 强制 HTTPS（只允许 localhost 开发环境 HTTP）。
- 会员页创建订单、支付核销及邀请码网络操作改为 Qt 后台任务，减少 UI 线程阻塞；有效本地签名凭证在有效期内不重复请求云端。
- 补充 Windows 构建材料、图标、依赖范围、Inno Setup 发行路径、Cloudflare 部署说明和安全测试。

## 运行自检

```powershell
python -m compileall -q core ui main.py
python main.py --self-check
python -m unittest discover -s tests -v
```

Windows 发行构建请在 Windows 10/11 x64 + Python 3.11 上执行：

本文件是 V1.2.3-RC2 历史记录；`build/build_windows.ps1` 不包含在当前源码中。V1.2.4 的 Windows 构建步骤以根目录 `README.md` 的“构建 Windows 发行版”一节为准。

## 重要

- 云端支付功能必须先按 `license-admin/DEPLOY_CLOUDFLARE_D1.md` 部署 Worker/D1，并设置 `MERCHANT_WALLET`、`ENTITLEMENT_SIGNING_PRIVATE_KEY_B64`、`TRONGRID_API_KEY`。旧版客户端单步 TXID claim 接口已禁用。
- 云端权益签名私钥与离线卡密签发私钥分离保存，均不能放入客户端源码包或 EXE。
- 当前源码包不包含任何真实用户数据、HWID、API Key、`.env` 或私钥。
- 该 RC2 不应在未完成真实 Windows 实机和生产支付验收前标记为 GA。
