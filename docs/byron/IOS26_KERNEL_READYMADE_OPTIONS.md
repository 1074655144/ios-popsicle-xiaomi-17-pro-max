# iOS 26 内核适配：现成方案评估（byron / SM8850）

日期：2026-12-01
状态：**调研结论，尚未实际拉取或编译这些外部仓库**
约束不变：只 `fastboot boot` RAM 启动，不 flash、不 unlock、不改 AVB。

## 结论先行

有现成方案，但**不是"byron 专用的 iOS26 内核二进制"**，也没有一条命令就能替换的镜像。

真正有价值的发现是：**业界已经绕开了我们卡住的那道墙**。我们之前分析的路线是
"把 366 个 PANDORA 补丁搬到 xnu-12377"，static 分析已证明底座缺失、不可行。
而下面这些项目在 xnu-12377 上**重新做了一套面向高通的底座**
（4K 页、arm64e 加载、平台专家替代、自定义 loader、APFS/ramdisk 挂载、USB console），
已经把 iOS 26 用户态跑进桌面。所以正确方向不是继续给 stock VMAPPLE 内核打 PANDORA 补丁，
而是**换内核底座**，再把 byron 已有的 SM8850 驱动搬过去。

## 候选方案对照

| 方案 | 匹配点 | 不匹配点 | 是否 RAM-only | 推荐度 |
|---|---|---|---|---|
| `ShueiTsuki/data-a-live`（已归档）→ `yechenan/data-a-live` | **同 SoC：SM8850 / Xiaomi 17 Pro `pandora`**；Adreno 840 驱动、显示、触控、按键、电池、温控、ADSP 全有 | iOS 16.7.16 + **xnu-8796**，不是 iOS 26 | 是（`fastboot boot` + 固定文件；开机菜单才写 boot_b） | 驱动来源 ★★★★★ / 内核底座 ★★ |
| `iola1999/hackios-redmi-k90-annibale` + `iola1999/hackios-xnu-kernel`(`k90-port`) + `iola1999/hackios-xnu-userland`(`k90-port`) | **同系统：iOS 26.6.2 / 23G90 / xnu-12377 / iPhone18,3 身份**；锁屏主屏、Wi‑Fi、相机、TrollStore 均已实机 | SoC 是 SM8750 (`annibale`)，不是 SM8850；现版发布流程会刷 `boot_a` | 早期流程可 RAM，现版默认写 `boot_a` | 系统链 ★★★★★ / 启动约束 ★★ |
| `hchyhchyxh/hakios-arm64e-xuanwu` | xnu-12377 + iOS 26 arm64e；**全程 RAM-only**（`fastboot oem stop/stage/run`，不写分区）；仓库内含完整内核源码 `xnu-src/xnu-12377.121.6`（约 122 MB）与 `docs/SETUP-fresh-clone.md` | SoC 是 SM8750 (`xuanwu`)；触屏/Metal 仍在收尾 | **是**，最贴合本项目约束 | ★★★★★（首选模板） |
| `superboyyy/hakios-arm64e-dada` | 有现成内核补丁 `kernel/xnu-12377.121.6-dada.patch`（3,447,829 字节），即"相对 Apple xnu-12377 的全部内核修改" | 同 SM8750；从 Mu-Silicium UEFI 启动、镜像放 Android DSU 分区（写分区） | 否 | ★★★★（补丁来源） |
| `oosexgang/hakios-xnu-kernel` | 上游通用底座：xnu-12377、defconfig、设备包机制、`Documentation/porting.md`、`make phone FROM=URL`、QEMU 验证；已在真机跑 iOS 26.6.2 (23G90) | 尚无 SM8850 设备包；GPU 只做到 A660 系列 | 是（`./bench`、`bench run`） | ★★★★（上游基线） |
| `UniXNU` / `Osilvfe/UniXNU-fairlady` | **`fairlady` 是 SM8850**（OnePlus 15T），同 SoC | 用户态是 iPadOS 17 / iOS 21H461，不是 iOS 26 | 多为 RAM/UEFI | ★★（仅作硬件参考） |

结论：**没有 byron + iOS26 + RAM-only 的现成镜像**；但有 xnu-12377 + iOS26 + RAM-only 的
完整可复制工程（xuanwu），以及 SM8850 的全套硬件驱动（data-a-live，即本项目 16 系统的上游）。

## 建议的"先试"顺序

### 方案 A（推荐）：换底座，不动 boot chain

1. 以 `hakios-arm64e-xuanwu` 的 `xnu-src/xnu-12377.121.6` 为新内核源码基线；
   它已经把 4K 页 / arm64e / 平台专家替代 / 自定义 loader 做完了。
2. 从 `xnu-12377.121.6-dada.patch` 抽取与设备无关的内核底座改动
   （4K 页、arm64e 无硬件密钥加载、Apple 闭源替代、ramdisk/APFS 挂载、USB console），
   与 xuanwu 源码做差异比对，避免重复实现。
3. 保留本项目现有 `loader-boot.img` v4 + payload 段表 + byron ADT 的启动链，
   只替换 `kernel.release.vmapple` 为新编译的 byron 内核。
   **这样继续满足 RAM boot、不写分区。**
4. SM8850 硬件驱动从 `data-a-live` / 本项目 `xnu/patches` + `wsl/qcom/` 搬迁
   （GPU/Adreno 840、显示、触控、按键、电池、温控、ADSP），按 xnu-12377 接口重挂。
5. 验证顺序：先 `cpus=1` + 软件渲染进 shell/锁屏 → 再逐项开显示、触控、GPU。

### 方案 B（备选，工作量更大）：整套 HakiOS 栈移植

用 `oosexgang/hakios-xnu-kernel` 的 defconfig/设备包机制，为 byron 新建
`board.dts` + `soc.dtsi`，走 Mu-Silicium UEFI + xnuloader。设备无关部分（loader、驱动框架、
Darwin 用户空间）全部现成，但需要一份 byron 的 Mu-Silicium UEFI port，本机没有。

### 方案 C（不推荐）

- 继续给 stock VMAPPLE 内核打 PANDORA 补丁 —— 已证实底座缺失，不可行。
- 直接拿 K90 Release 镜像刷进 byron —— SoC 不同，且现版要写 `boot_a`，违反约束。

## 现实前置条件（必须如实说明）

- 本机 Windows/MINGW64 无 Xcode/KDK，无法直接编译 xnu-12377。
  xuanwu 的构建链是 **WSL2 Ubuntu 24.04 + 预编译 `xnu-deps` 主机工具 + iOS 16.5 SDK**，
  不需要 macOS KDK；但 `base/xnu-deps/` 是二进制依赖，不入 git，需要单独准备。
- 上游 K90 项目用 macOS runner 编译；本机之前 GitHub Actions macOS runner 长期排队。
- 部分 GPU/DSP/触控固件需要从手机 Android 分区只读 pull；之前为隐私把手机端运行文件清掉了，
  需要时可按只读方式重新采集，不需要写手机。
- 这些外部仓库都明确不分发 Apple IPSW / 厂商固件；系统素材仍用我们已有的 23G90 IPSW
  和解密好的 AEA/APFS 卷。

## 与现有结论的关系

- `XNU26_PANDORA_PORT_ANALYSIS.md`：结论不变，PANDORA 路线不可用；本方案是其替代路径。
- `IOS26_BOOT_SKELETON.md` / `IOS26_BOOT_EXPERIMENT.md`：stock VMAPPLE 骨架引导仍可作为
  "第一道墙在哪"的实测数据点，但不要指望它进系统。
- iOS 16 PANDORA 基线（`kernel.development.pandora`）保持不动。

## 参考仓库

- https://github.com/hchyhchyxh/hakios-arm64e-xuanwu （RAM-only + 完整内核源码 + 构建指南）
- https://github.com/superboyyy/hakios-arm64e-dada （xnu-12377 现成内核补丁）
- https://github.com/iola1999/hackios-redmi-k90-annibale （23G90 / iPhone18,3 系统链）
- https://github.com/iola1999/hackios-xnu-kernel （`k90-port` 分支）
- https://github.com/oosexgang/hakios-xnu-kernel （通用上游 + 移植文档）
- https://github.com/yechenan/data-a-live （SM8850 硬件驱动，本项目 16 系统同源）
