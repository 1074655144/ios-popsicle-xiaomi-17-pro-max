# 按 PANDORA 配置重编 xnu-12377：缺口分析

## 结论先行

**不能靠"打补丁 + 改上下文"完成。** 我按 PANDORA 配置（DEVELOPMENT + 4 KiB 页 +
FUXI/SWEET 驱动路径）对 xnu-12377.121.6 做了 366 个补丁的逐项 dry-run，结论是：

- PANDORA 的**根基补丁**（machine config、4K 页、`SWEET.h`）在 xnu-12377 上**无文件可改**——上游
  已彻底删除 SWEET/FUXI 机器配置和 `pexpert/pexpert/arm64/SWEET.h`。
- xnu-12377 强制 `arm64e`（`ARCH_FLAGS_ARM64 = -arch arm64e`），PANDORA 补丁假设普通 arm64。
- 366 个补丁中只有 16 个能在上游文件上直接 apply；88 个上下文冲突；34 个依赖前置补丁。
- 剩余 228 个补丁只碰新增文件（byron 驱动），可原样带入——但**没有配套内核配置它们就跑不起来**。

这不是工程量大小的问题，而是**缺少承载补丁的底座**：xnu-12377 上游没有 SWEET/PANDORA
这套板级代码，需要在新内核上重新实现，而不是把 8796 的 diff 搬过去。

## 分析方法（可复现）

工具：`tools/port/analyze_pandora_to_xnu26.py`。三层检查：

1. **存在性**：对每个补丁的目标文件，用 GET 查询 apple-oss-distributions/xnu 的
   `xnu-12377.121.6` tag（HEAD 查询会误报，必须用 GET）。
2. **上下文**：把上游存在的 98 个文件下到临时 git 树，逐个 `git apply --check`。
   注意：临时树**必须 `git init`**，否则 `git apply --check` 会静默返回 0（假阳性）。
3. **基础设施缺口**：统计被多个补丁依赖但上游缺失的文件。

## 数据

| 项 | 数量 |
|---|---|
| 补丁总数 | 366 |
| 唯一目标文件 | 283 |
| 目标文件在 xnu-12377 存在 | 98 |
| 目标文件在上游不存在（新增/已删除） | 185 |
| 涉及上游文件的补丁 | 138 |
| ├─ 可直接 apply | **16** |
| ├─ 真上下文冲突 | **88** |
| └─ 依赖前置补丁（假冲突） | 34 |
| 只碰新增文件的补丁 | 228 |

按补丁系列（涉及上游文件的 138 个）：

| 系列 | clean | conflict |
|---|---|---|
| sweet (0001-0081) | 0 | 少数 |
| fuxi (0082-0101) | 12 | 57 |
| unixnu/pandora-core (0102-0150) | 2 | 20 |
| pandora-drivers (0151-0332) | 2 | 40 |
| popsicle (0333-0367) | 0 | 少数 |

详细逐补丁结果在 `xnu26-out/analysis/PORT_ANALYSIS.json` 和 `dryrun_all_upstream_nocrlf.json`
（均为 gitignore 的分析产物）。可直接 apply 的 16 个主要是独立的日志/加密小改动：
`0020-sweet-portable-aes-cbc`、`0022-sweet-ramdisk-root-without-iomedia`、
`0023-sweet-builtin-sha256-for-libkern`、`0024-sweet-mockfs-virtual-ramdisk-io`、
`0025-sweet-builtin-amfi-no-entitlements`、`0028-sweet-ufs-root-device`、
`0029-sweet-unsealed-root-volume`、`0042-sweet-short-exec-log`、`0048-sweet-devnull-tee`、
`0049-sweet-iokit-trace`、`0052-sweet-hfs-rename-swap`、`0101-fuxi-gpu-nc-cache-sync`、
`0123-pandora-initproc-panic-wait`、`0150-pandora-ios-vtable-layout`、
`0284-cslog`、`0321-work-interval-log`。

## 缺哪些补丁（按依赖顺序）

### 第一层：必须重新实现的底座（无文件可改）

| 补丁 | 作用 | xnu-12377 状态 |
|---|---|---|
| `0004-sweet-machine-config` | 注册 SWEET machine config | `MakeInc.def` 的 SUPPORTED 列表只剩 Apple Silicon + VMAPPLE，无 SWEET |
| `0102-pandora-machine-config-4k` | 注册 PANDORA + 4K 页开关 | `SWEET.h` 文件不存在（404），补丁第 179 行的目标为空 |
| `0103-unixnu-native-4k-bootstrap-capacity` | 4K 启动容量 | `start.s` 上下文行号全变（真冲突） |
| `0104-unixnu-native-4k-user-abi` | 4K 用户 ABI | `mach_loader.c` 代码结构改变（真冲突） |
| `0105-unixnu-native-4k-signature-hash-cache` | 4K 签名缓存 | `ubc_internal.h` 上下文变（真冲突） |
| `0106-pandora-4k-build-fixes` | 4K 构建修复 | 依赖 `fuxi_adreno.c`（前置补丁） |
| `0107-pandora-ios-address-layout` | iOS 地址布局 | `MakeInc.def:335` 上下文变（真冲突） |
| `0110-pandora-platform-names` | 平台名 | `KernelConfigTables.cpp` 仅 1/8 锚点命中（真冲突） |

**关键**：`pexpert/pexpert/arm64/SWEET.h` 在 12377 返回 404，而 `0102` 的全部 4K 页逻辑
都写在这个文件里。xnu-12377 的 `MakeInc.def` 里 `SUPPORTED_ARM64_MACHINE_CONFIGS =
T6000 ... VMAPPLE`，没有 SWEET/FUXI/PANDORA，且 `ARCH_FLAGS_ARM64 = -arch arm64e`。
所以 4K 页 + 普通 arm64 这套 PANDORA 假设在 xnu-12377 上**没有落点**。

### 第二层：必须重建的驱动骨架（185 个缺失文件里被反复依赖的）

这些文件在 xnu-12377 上游不存在，需要整体移植（不是打补丁）：

| 文件 | 被依赖补丁数 |
|---|---|
| `bsd/dev/pandora_adsp.c` | 55 |
| `bsd/dev/sweet_ufs.c` | 51 |
| `bsd/dev/pandora_gpu.c` | 48 |
| `iokit/Kernel/arm/SweetFramebuffer.cpp` | 34 |
| `bsd/dev/pandora_amp.c` | 34 |
| `bsd/dev/pandora_wlan.c` | 22 |
| `iokit/Kernel/arm/PandoraAudio.cpp` | 18 |
| `bsd/dev/pandora_cpu.c` / `pandora_therm.c` | 各 14 |
| `bsd/dev/fuxi_keys.c` | 13 |
| `iokit/Kernel/arm/PandoraAdrenoGpu.cpp` | 11 |
| `pexpert/pexpert/arm64/SWEET.h` / `config/MASTER.arm64.sweet` | 各 7 |

完整列表见报告的 `skeleton_files` 字段。

### 第三层：88 个上下文冲突补丁

主要是 xnu-8796 → xnu-12377 之间上游代码变更导致 hunk 对不上：
`bsd/kern/*`（exec/exit/bsd_init/trustcache）、`osfmk/arm64/*`（start.s/arm_vm_init/sleh）、
`osfmk/kern/exception.c`（被 3 个补丁同时改）、`makedefs/MakeInc.def`（被 4 个补丁改）、
`iokit/KernelConfigTables.cpp`。这些可以逐个 rebase，但前提是前两层先落地。

## 编译状态

**未能在本机完成编译**，原因（如实记录）：

- 本机是 Windows（MINGW64），无 `xcode-select`、无 clang/ld.lld、无 KDK。
- xnu-12377 编译需要 macOS 26.5 KDK + Xcode 26.1（见 `.github/workflows/xnu26.yml`），
  该 workflow 已存在但只验证 stock VMAPPLE 编译；macOS runner 在本账号长期排队。
- 源码下载遇到网络问题：`git clone` 多次因 HTTP/2 stream reset / SSL EOF 失败；
  codeload tarball 下载到 17 MB 被超时截断。改用逐文件 GET 拉取了 98 个关键文件完成分析。

也就是说：本次交付的是**静态缺口分析**，不是"重编成功"。"按 PANDORA 配置重编"
这个目标在当前环境**未达成**，达成它需要 macOS 26.5 KDK 环境和第一层底座的重新实现。

## 与既有结论的关系

- 与 `IOS26_BOOT_SKELETON.md` 一致：即便有 stock VMAPPLE 内核，也进不了 iOS 26。
- 与 AEA 解密结论一致：rootfs 已可解开，但内核适配仍是最大的缺口。
- iOS 16 PANDORA 链路（`kernel.development.pandora`）**未受影响、未改动**，仍是可开机的基线。

全程未触碰手机、分区或 AVB。
