# iOS 26 rootfs 接入启动链：数据来源盘点

状态：**规划/分析**，尚未实现 rootfs 接入。骨架 `loader-boot-ios26.img` 当前
`ramdisk_size=0`、payload 无 rootfs 段，rootfs 完全没进启动链。

## 0. iOS 16 是把 rootfs 怎么接进去的（作为对照）

两条路径，代码都在仓库里：

1. **extents 路径（iOS 16 实际用的）**：`mkadt_pandora.py --root-extents iosroot.json`
   把 pinned 文件的 FIEMAP 三元组（logical/physical/length，单位 4 KiB）写成 ADT
   `/chosen/fuxi-root-extents` + `fuxi-root-blocks`。内核靠 **PANDORA 补丁 0088**
   读这个属性，boot-args `rd=ufsroot0` 从 userdata 的物理块挂 HFSX rootfs。
   log/fw 同理：`pandora-log-extents`（0129）、`pandora-fw-extents`（0144）。
2. **ramdisk 路径（mkpayload 内置，iOS 16 没用）**：`mkpayload.py --ramdisk IMAGE`
   把整镜像作为额外段塞进 payload，ADT `/chosen/memory-map RAMDisk=<phys,size>`，
   boot-args `rd=md0`。

**关键**：这两条都依赖 PANDORA 补丁（0088）或 XNU 的 md/APFS ramdisk 支持。
stock VMAPPLE xnu-12377 **既没有 0088，也不认 byron 的 ufsroot**——所以"照搬 iOS 16
的 extents 数据"在 iOS 26 上无处落地。这是上一轮"extents 不可跨版本"结论的根因。

## 1. rootfs 数据从哪找（iOS 26）

好消息：**iOS 26 的 rootfs 数据本地已经全有了**，不需要重新下载或解密：

| 数据 | 位置 | 状态 |
|---|---|---|
| OS 主卷（rootfs）| `xnu26-out/aea/094-96558-090.dmg` | ✅ 9.1 GiB 裸 APFS（NXSB @0x20），已解密 |
| SystemOS cryptex | `xnu26-out/aea/094-95851-092.dmg` | ✅ 5.0 GiB 裸 APFS，已解密 |
| 3 个 trustcache | `xnu26-out/ipsw/Firmware/*.trustcache` | ✅ 已并入骨架 payload |
| kernelcache | `xnu26-out/ipsw/kernelcache.release.v57` | ✅ 已提取 macho |
| AppOS cryptex | IPSW 内 `094-96441-094.dmg`（普通 dmg）| ⬜ 未解包（非 AEA，直接可取） |
| dyld shared cache | 在 OS/SystemOS 卷内 | ⬜ 未单独导出（`ipsw extract --dyld` 可从 IPSW 取） |
| 解密密钥清单 | `xnu26-out/aea/AEA_DECRYPTED.json` | ✅ 已有 |

工具链已验证：`ipsw extract --files/--dyld/--dmg` 能从 IPSW / 解密卷读文件
（之前已用它读出 `SystemVersion.plist` 确认 26.6.2/23G90）。

**所以 rootfs 的"数据"不缺，缺的是把它接进启动链的机制**：
- 走 ramdisk 路径（`--ramdisk`）：需要把 9.1 GiB APFS 镜像作为一个段塞进 payload。
  但 stock VMAPPLE 内核要认 `rd=md0` 的 APFS ramdisk，还需 `memory-map RAMDisk` 属性
  被正确解析——这在 byron + 未适配内核上未验证。
- 走 extents 路径：需要先给内核移植 0088 等价的驱动，等于回到"PANDORA 重编"那道墙。

一句话：**数据在本地，卡点是内核适配，不是找数据。**

## 2. 还需要在手机上提取什么

按"是否真的需要"分级。当前手机未连接，以下均未执行。

### A. 对 iOS 26 骨架引导实验：不需要手机提取任何东西

骨架镜像自包含（loader + 内核 + ADT + trustcache），`fastboot boot` 即可。
串口预期 0 字节（stock 内核无 QcomXnuUsbDebug），主看屏幕/重启行为。

### B. 若要把 rootfs 接进启动链：需要重新在手机侧准备 pinned 文件

iOS 16 的 `device/byron/extents/*.json` 已失效——源文件已按用户要求清除
（备份在 `E:/byron-ios-backup/data-local-tmp/`），f2fs 物理块位置随之作废。
如果最终走 extents 路径（需内核先支持），必须在手机上**重新**：

1. `adb root` + 推送 `tools/pinfile/pinprobe`（静态 arm64，无 libc 依赖；当前
   `E:/byron-ios-backup/data-local-tmp/pinprobe` 有备份）
2. `pinprobe create /data/local/tmp/iosroot.img` —— 但注意 iOS 26 rootfs 是
   **9.1 GiB APFS**，不是 iOS16 的 16 GiB HFSX，大小和格式都要按新镜像来
3. 用 `dd`/重打包把解密出的 APFS 镜像写进这个 pinned 文件
4. `pinprobe extents --json` 重新采集物理块 → 喂 `mkadt_pandora.py --root-extents`
5. 保持手机端文件 pinned 不删（删了 JSON 立即失效）

**但这条路的硬前提仍是内核得有 0088 等价驱动**，否则采集了也没用。

### C. 若走 ramdisk 路径：手机端零提取

`mkpayload --ramdisk` 把镜像和 ADT 属性都打进 payload，不需要手机文件。
只是要在真机上验证 stock 内核能否解析 `rd=md0` + APFS——这与内核适配是同一个问题。

### D. 与目标版本无关的板级数据：已有，不用重采

- `device/byron/adt_overrides.json`：PHYS_BASE / GIC / FB / DSP_SHM 等硬件常量，
  iOS 26 骨架已在用（dram-base=0x8c0000000）
- `device/byron/stock_dump.json`、`live/`：面板/电池/时钟等硬件事实

## 3. 结论

- **rootfs 数据**：本地已解密齐全（9.1 GiB APFS + 5.0 GiB cryptex + trustcache），
  不缺数据，缺的是"把 APFS 挂成根"的内核机制（PANDORA 0088 / rd=md0）。
- **手机提取**：骨架引导不需要；真要接 rootfs，仅在 extents 路径下需要重新
  pinned + 采集（且前置是内核支持），ramdisk 路径不需要。
- **不要做的事**：不要把 iOS 16 的 `iosroot.json` extents 直接拿来用——源文件已删、
  文件系统是 HFSX 不是 APFS、且内核不认，三重无效。
