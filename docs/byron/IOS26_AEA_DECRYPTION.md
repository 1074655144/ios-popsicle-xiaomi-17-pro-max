# iOS 26 AEA 卷解密可行性（23G90 / iPhone18,3）

## 结论

**可行，且已在本地实测跑通。** iOS 26 IPSW 里的 AEA1 加密卷是公开可解的：
密钥不是设备绑定的私密材料，而是随容器分发的 HPKE 封装，配合社区维护的
FCS 私钥库即可还原。本机 `ipsw` CLI 内置的 `fcs-keys.gz` 已覆盖 23G90，
**离线即可解出密钥**，不需要联网、不需要手机、不需要越狱。

> 但这只解决了「拿到 rootfs 数据」的问题，**不等于能启动 iOS 26**。
> 内核适配、loader、用户态仍缺，见文末边界。

## AEA1 是什么

iOS 26 起，系统卷不再用普通 `.dmg`，改为 Apple Encrypted Archive v1：

- 魔数 `AEA1`，profile 1 = `HKDF_SHA256_AESCTR_HMAC__SYMMETRIC__NONE`
- prologue（头部 0x870/0x858 字节）是一串 length-prefixed 字段，本机解出的
  关键字段：
  - `com.apple.wkms.url` = `https://wkms.sd.apple.com`
  - `com.apple.wkms.auth-data`（含 `saksKey` JSON）
  - `com.apple.wkms.fcs-response` = `{"enc-request": ..., "wrapped-key": ...}`
  - `com.apple.wkms.fcs-key-url` = Apple 公钥端点
- 密钥封装用 **HPKE (DHKEM-P256-HKDF-SHA256 + HKDF-SHA256 + AES-256-GCM)**：
  取回 P-256 私钥 → 解 `wrapped-key` → 得到 32 字节对称主密钥。
- 载荷按 cluster/segment 分块，AES-CTR + HMAC-SHA256 逐段认证，解密后是
  **裸 APFS 容器镜像**（offset 0x20 为 `NXSB` superblock），不是 UDIF/dmg。

## 密钥来源（两条独立路径，互为验证）

1. **`ipsw` 内置 FCS 私钥库**：`ipsw fw aea <file> -k` 直接从二进制内嵌的
   `fcs-keys.gz` 解出，输出 `base64:...`。本机 v3.1.749 覆盖 23G90。
2. **theapplewiki 公开 key 页**：`Keys:LuckG_23G90_(iPhone18,3)` 列出各卷 key。

两条路径对 23G90 的输出**完全一致**，例如 OS 卷：
`zfQU9b4fjXbkMGumtTXnYB7k7lwVf5evqAMOasJv7M4=`。

| 卷 | 文件 | 公开 key（base64） |
|---|---|---|
| OS / rootfs | `094-96558-090.dmg.aea` | `zfQU9b4fjXbkMGumtTXnYB7k7lwVf5evqAMOasJv7M4=` |
| Cryptex1,SystemOS | `094-95851-092.dmg.aea` | `OsEfMr3+gl5+dLyrP4TeF/qJ8Z+GaaZIJSsyX+wHduU=` |
| AP,ExclaveOS | `094-95494-093.dmg.aea` | `HBKFV2O8UZKkW9lvvWNPDYph12us0FE7zKNShGoDq3c=` |
| RecoveryOS | `094-96185-094.dmg.aea` | `iPvfwlEIqRJwtGorc/8EY/GhktGI3mcR97MoZ75IIdk=` |

这些是**公开固件密钥**，不是设备隐私数据，可入库；解密出的 APFS 镜像属于
`xnu26-out/`（已 gitignore），不入库。

## 实测结果

```
ipsw fw aea <094-95851-092.dmg.aea> -k
  -> base64:OsEfMr3+gl5+dLyrP4TeF/qJ8Z+GaaZIJSsyX+wHduU=
ipsw fw aea <file> -b base64:<key> -o xnu26-out/aea
  -> Using pure Go implementation for AEA decryption
  -> Extracted AEA to .../094-95851-092.dmg
```

| 卷 | AEA 容器 | 解密产物 | 耗时 |
|---|---|---|---|
| SystemOS cryptex | 2,013,265,920 B | 5,261,754,368 B（5.0 GiB） | 数秒 |
| OS rootfs | 8,388,608,000 B | 9,758,048,256 B（9.1 GiB） | 4.9 s |

两个产物 `@0x20` 均为 `NXSB`，是有效裸 APFS 镜像。附带验证：
`ipsw extract --files --pattern '.*SystemVersion.*\.plist$'` 从 IPSW 自动解出
`SystemVersion.plist`，确认 `ProductVersion=26.6.2`、`ProductBuildVersion=23G90`。

## 复现

```bash
# 1. 已有解包资产（见 unpack_ipsw_assets.py）
#    xnu26-out/ipsw/ 内含 4 个 .dmg.aea

# 2. 一键解密（自动派生 key + APFS 校验 + 生成清单）
python3 tools/port/decrypt_aea_volumes.py \
  --ipsw-dir xnu26-out/ipsw --out xnu26-out/aea

# 3. 单独查看/手动解密
ipsw fw aea xnu26-out/ipsw/094-96558-090.dmg.aea -k
ipsw fw aea xnu26-out/ipsw/094-96558-090.dmg.aea \
  -b base64:zfQU9b4fjXbkMGumtTXnYB7k7lwVf5evqAMOasJv7M4= \
  -o xnu26-out/aea
```

`ipsw` CLI 由 winget 安装，脚本会自动探测其路径；也可用 `--ipsw-bin` 指定。
`AEA_DECRYPTED.json` 记录每个卷的 key、大小、sha256。

## 边界与下一步

- **Windows 上挂载 APFS 受限**：本机无 `hdiutil`/7z，ipsw 的 `mount` 依赖
  `/tmp` 语义，在 Git Bash 下报路径错误。要看文件系统内容需在 macOS 上
  `hdiutil attach -imagekey diskimage-class=CRawDiskImage`，或换 Linux + APFS 驱动。
  但**解密本身已完整完成**，挂载只是读取便利性问题。
- **`ipsw extract --files` 在 Windows 上最后一步会报 `/tmp` 错误**，但目标文件
  已成功落盘（实测拿到 `SystemVersion.plist`），属路径兼容问题，不是解密失败。
- **解密 ≠ 启动**：手上仍是 stock VMAPPLE/RELEASE xnu-12377，无 byron 的
  PANDORA 补丁，arm64e 阻断 native_prelink；AEA 卷解开只补上了 rootfs 数据，
  内核适配 + loader + 用户态仍然缺失。见 `IOS26_BOOT_SKELETON.md`。
