# iOS 26 内核换底座：实测定论 + 可执行下一步（byron / SM8850）

日期：2026-12-02 23:45 GMT+8
状态：**离线调研完成，未编译、未写手机**。约束不变：只 `fastboot boot` RAM 启动，不 flash、不 unlock、不改 AVB。

## 0. 为什么必须换底座（实测证据）

首次实机引导（见 `IOS26_BOOT_EXPERIMENT.md`）用照片定稿：

- **loader 侧 100% 通过**：bootloader 接受镜像 → loader 在 EL1 运行 → framebuffer 正常 →
  payload 12 段安全搬运 → ADT/boot_args 落位 → `JUMP 0x8C12F4480` 与独立计算完全一致 → 成功跳进 XNU。
- **XNU 侧全黑**：跳转后内核从未接管 console（屏幕停在 `XNU jumping`），USB 不枚举，未自动回 Android。

结论：**第一道墙在 XNU entry 之后的早期初始化**。修 loader/boot img 已无意义，必须换或改内核。
stock VMAPPLE/RELEASE 内核在 byron 上必死的三重原因（静态分析 + 实测互相印证）：

1. 它是 **VMAPPLE 板级配置**，依赖 Apple Platform Expert / AppleARMIO；byron 设备树匹配不上。
2. xnu-12377 把一批符号移进了 **per-SoC 闭源 KernelSupport 库**（`lib<MACHINE>.os.<CONFIG>.a`）。
   非 Apple 板没有这个库 → 链接/初始化时缺符号。dada 补丁的 `redwood_kernelsupport.c`
   注释原文确认了这一点，并提供了最小替代实现（`master_cpu`、`ml_device_is_prod_fused` 等）。
3. arm64e 的 PAC/指针认证语义、4K vs 16K 页、早期异常向量（dada 把死循环 `b .` 改成
   `Lloader_early_exception`）全都不匹配。

## 1. 关键发现：底座配方其实很简洁

拉取 xuanwu 的 122 MB 定制源码树因 GitHub 传输过慢中止（git clone 10 分钟仅 11 MB，
codeload tarball 数分钟仅 2.3 MB）。但通过 GitHub API + raw 直链拿到了全部关键文件，
其中 **`kernel/apply.sh` 揭示了整个底座的构建配方**：

```bash
git clone --depth 1 --branch xnu-12377.121.6 https://github.com/apple-oss-distributions/xnu.git DIR
git apply kernel/xnu-12377.121.6-dada.patch     # 3,447,829 字节，已下载到 refs/keyfiles/
```

即：**Apple 官方开源 xnu 源码 + 一份 3.4 MB 全量补丁 = 完整高通底座内核**。
不需要 xuanwu 的定制树起步。xuanwu 仓库自己也带同一份补丁（同尺寸），是在此之上做 SM8750 移植。

已拿到手的离线资产（`E:\AI工作目录\refs\keyfiles\`）：

| 文件 | 作用 |
|---|---|
| `xnu-12377.121.6-dada.patch` | dada 全量内核补丁（3,447,829 B，91,637 行，210 文件 / 132 新增）|
| `xuanwu-SETUP-fresh-clone.md` | xuanwu 完整构建/上机指南（13 KB）|
| `base_xnu-build.sh` / `base_xnu-env.sh` | 内核编译命令与环境变量 |
| `xnu-deps_setup.sh` | Linux 上自建编译工具链的脚本（14 KB）|
| `kernel_apply.sh` / `kernel_HISTORY.txt` | 底座构建配方 + 变更历史 |
| `xw_board_config.h` | xuanwu 的板级配置（BCM2837 通用板路径）|

## 2. dada 补丁里 device-agnostic 底座改动（要搬的核心）

补丁共 210 文件，其中**设备无关、正是我们缺的底座部分**：

| 子系统 | 文件 | 作用 |
|---|---|---|
| 平台专家替代 | `pexpert/pexpert/arm64/board_config.h` + `BCM2837.h` | 新增 `ARM64_BOARD_CONFIG_BCM2837` 通用 ARM 板配置，绕开 VMAPPLE |
| 闭源库替代 | `osfmk/arm64/redwood_kernelsupport.c`（新） | 补 iOS 26 移入闭源 KernelSupport 的符号 |
| 早期初始化 | `osfmk/arm64/start.s` / `locore.s` | `GENERIC_PSCI_SMP`、早期异常向量 `Lloader_early_exception`（不再死循环）|
| 页表/内存 | `osfmk/arm/pmap/pmap.c/.h`、`osfmk/vm/*` | 非 Apple 板的页表路径 |
| arm64e | `pac_asm.h` / `pac_std_asm.h` / `sleh.c` | 无硬件 PAC 密钥的指针认证与异常处理 |
| 板级配置 | `config/MASTER.arm64.bcm2837`（新）、`makedefs/MakeInc.*` | 让 xnu make 系统认识新板 |
| APFS/ramdisk | `bsd/miscfs/apfs/`（全套 + libdeflate/libzbitmap） | 从 ramdisk 挂载 APFS，接 rootfs |
| 可观测性 | `osfmk/arm64/loader_return.c`（新，1024 行） | **无串口时 panic/日志通过 `/chosen/loader-return` stub 返回给 loader** |
| kprintf/console | `pexpert/arm/pe_kprintf.c` / `pe_init.c` | 早期打印 |

设备相关（`hakios_dada_*` / `redwood_*` 共 40+ 驱动）是 SM8x50 专用，byron 按需挑选移植。

## 3. 编译环境结论（比之前判断乐观）

之前"本机无法编译"是基于 Windows/MINGW64 的判断。实测本机：

- WSL2 **Ubuntu 24.04** 已装（正是 xuanwu 要求版本），clang 18.1.3、python3.12、git、839 GB 可用。
- **不需要 macOS / Xcode / KDK**。Linux 路线靠 THEOS 的 cctools + iOS 16.5 SDK。
- `xnu-deps/setup.sh` 会自建整套依赖：拉取 6 个 Apple 开源仓库（AvailabilityVersions、libdispatch、
  libpthread、bootstrap_cmds、tcsh、unifdef）+ 下载 macOS 13.3 SDK（DriverKit headers）+ THEOS
  `sdks/iPhoneOS16.5.sdk`。前置：`THEOS` 的 Linux toolchain cctools（`~/theos/toolchain/linux/iphone/bin/ld`）。

**卡点**：`~/theos` 与 iOS 16.5 SDK 本机是否有，尚未确认（下一步先查）。

## 4. 建议执行顺序

### 阶段 0：确认工具链前置（本机只读，已执行）

WSL 内实测结果（2026-12-02）：

| 项 | 状态 |
|---|---|
| Ubuntu 24.04 / clang 18 / python3.12 / git / cmake / flex / bison / m4 | ✅ 已具备 |
| `llvm`（llvm-strip/nm/objdump）、`ninja-build` | ❌ 缺，apt 可装 |
| `~/theos`（cctools ld） | ❌ 缺 |
| `~/theos/sdks/iPhoneOS16.5.sdk` | ❌ 缺（SDK 资产 17 MB，可直链下载）|
| WSL `sudo` | ⚠️ **需要密码**，非交互装 apt 包会卡住 —— 需用户执行或配置免密 |
| Apple xnu tag `xnu-12377.121.6` | ✅ 存在（sha 9b6e7590），源码仓库 173 MB |
| macOS 13.3 SDK（DriverKit headers） | ✅ 直链可达 |

结论：**编译可行，但需先补齐 THEOS + SDK + apt 包**。apt 安装因 sudo 需密码无法自动化，
需用户手动执行一次。这些是小文件/直链，可下；
真正的耗时项是 xnu 源码 173 MB 走 GitHub 慢速通道（实测 git clone 10 分钟仅 11 MB）。
需就"下载策略"做决策（见第 8 节）。

### 阶段 1：搭出可编译的底座树 —— ✅ 已完成（2026-12-02 23:56）

1. ✅ Apple `xnu-12377.121.6` tag 源码已下载并验证：`E:\AI工作目录\refs\xnu-source.tar.gz`
   （18 MB，gzip 校验 OK，6511 文件），解压为 `refs/xnu-xnu-12377.121.6`（97 MB，纯净基线保留）。
2. ✅ 工作副本 `refs/xnu-dada-tree`（124 MB，git init + pristine commit）已应用 dada 全量补丁：
   `git apply --whitespace=nowarn --check` 返回 **RC=0 零错误**（干净应用），
   实应用后 git 工作树干净。关键底座文件全部就位：
   `pexpert/arm64/BCM2837.h`、`osfmk/arm64/redwood_kernelsupport.c`、`loader_return.c`、
   `config/MASTER.arm64.bcm2837`、`bsd/miscfs/apfs/`、`bsd/dev/hakios_dada_gpu.c` 等。
3. ✅ 工具链已就位（2026-12-03 00:26，用户提供 sudo 密码后）：
   - apt：`llvm18 / ninja / autoconf / automake / flex / bison / m4` 全装齐。
   - THEOS cctools：`~/theos/toolchain/linux/iphone/bin/`（iOSToolchain-x86_64，ld64-609，
     nm/otool/strip/lipo/libtool/codesign_allocate 全齐）。
   - iOS16.5 SDK：`~/theos/sdks/iPhoneOS16.5.sdk`（233MB）。
   - `xnu-deps/setup.sh --stage1` **RC=0**：mig/unifdef/tcsh 编译通过，xnu SDK 链接建立。
   - 交叉编译冒烟：`xnu-clang -arch arm64 -c` 产出 **Mach-O 64-bit arm64 object**，链路打通。
   - 两处 raw 下载坑已修：host/bin 脚本丢失可执行位（chmod +x）；
     `xnu-clang` 写死 `clang-21` 而本机为 clang-18（sed 改为 `$drv-18`）。
4. ✅ `xnu-deps/setup.sh --stage2` **RC=0**：导出内核头文件 + libfirehose/libpthread 编译完成。
5. ⏳ 内核编译（2026-12-03 00:31，进行中）——**遇到系统性的 xnu-12377 API 漂移**。

#### 编译实测与已修问题（arm64 模式，5 轮迭代）

| 轮次 | 错误 | 处理 |
|---|---|---|
| 1 | `redwood_goodix.c` 缺 `redwood_focaltech_fw.h`（dada 补丁引用了未随补丁分发的厂商固件头）| 建 stub（FW_LENGTH=0）+ probe 里 early-return 跳过 PRAM 下载，不写空数据到触控芯片 |
| 2 | `__builtin_clzg/ctg` 需 clang19+，本机 clang18 | xnu-clang 包装器加 `-D` 宏映射到 `clzll/ctzll` |
| 3 | `arm_init.c` PAC 系统寄存器缺 `.arch_extension pauth` | 3 处补 `.arch_extension pauth` |
| 4 | `sleh.c` 同类 PAC 问题 | 2 处补 `.arch_extension pauth` |
| 5 | 大量 C++ 错误（`OSObject_Methods` 未知等）+ `start.s` PAC | **根因：架构选错，应为 arm64e 而非 arm64** |

#### 关键澄清：dada 树已是完整 rebase（早前"122 修复在私有树"的判断作废）

通过 GitHub trees API 拿到 xuanwu 完整 tree（6224 blob / 85.9 MB），与本地 dada 树逐文件比对
git blob SHA：**6221/6224 完全相同，仅 3 个文件不同**（`bsd/conf/files`、`hakios_dada_touch.c`、
`redwood_adreno.c`，均为 xuanwu 机型的后续调试增强：WiFi 可选编译 / touch 帧日志 / GPU 探测参数，
非编译必需）。

结论：

- `base/docs/ARM64E.md`（34 KB）里记录的 424→122 错误是 xuanwu rebase **过程中**的历史；
  最终修复已全部进入 dada 补丁。我们的 `xnu-dada-tree` **就是编译验证过的完整基线**，无需另找内核树。
- 正确配置由文档确认：`XNU_ARCH=arm64e MACHINE=BCM2837 RC_DARWIN_KERNEL_VERSION=12377.121.6`
  （`HAS_APPLE_PAC` 由 `__arm64e__` 决定，PAC 代码仅在 arm64e 下自洽）。
- arm64e 的 DriverKit/iig 需要 **`MacOSX26.1.sdk`** 的 Kernel.framework headers
  （iig shim 找 `sdk26/MacOSX26.1.sdk/...`），而非 arm64 模式的 MacOSX13.3。

**当前进度**：工具链 100% 就绪，源码树确认完整，arm64e 配置已切对。唯一待补：
下载 MacOSX26.1.sdk（87 MB，提供 arm64e DriverKit headers），随后继续 arm64e 编译。
已停止无用的 xuanwu tarball 下载。全程未碰手机。

### 阶段 2：接回已验证的 boot chain

1. 用 `tools/ios26_boot_skeleton.py` 的同款方法，把新内核通过 `mkpayload.py` 打成 SWEETXNU payload，
   trustcache 与 byron ADT 沿用现有资产，loader 前缀沿用已验证的 `loader-boot.img`（那部分完美）。
2. **ramdisk/rootfs**：dada 补丁的 APFS 从 ramdisk 挂载路径 + 我们已解密的 APFS 卷（见
   `IOS26_AEA_DECRYPTION.md`）需要接进 payload，这是 stock 骨架缺的第二块。
3. 保留 `fastboot boot` RAM-only，不写分区。

### 阶段 3：按 xuanwu 验证过的顺序逐项 bring-up

`cpus=4 bootcpu=2 -v console_zoom=1 ...` 先进 shell/锁屏（软件 GL），再逐项开显示、触控、GPU。
byron 是 SM8850（Adreno 840），与 xuanwu SM8750（Adreno 830）/ dada 同族，驱动可按接口重挂。
SM8850 驱动来源：本项目 `xnu/patches`（366 个）+ `wsl/qcom/` + data-a-live 上游。

## 5. 两条可选路线

- **路线 A（推荐，工作量可控）**：dada 补丁底座 + 保留现有 loader/payload 链。设备无关底座现成，
  只需补 byron 的 ADT/驱动 + rootfs 接入。编译器链用 WSL + THEOS。
- **路线 B（备选，先抓日志）**：先给现有骨架内核打一个 early-console/loader-return 补丁，
  把 XNU 早期 panic 地址抓出来。价值是精确定位，但仍需工具链，且不解决"必须换底座"的根本问题。

## 6. 与既有结论的关系

- `XNU26_PANDORA_PORT_ANALYSIS.md`：PANDORA 补丁搬迁路线仍不可用；本文是其替代路径的落地计划。
- `IOS26_KERNEL_READYMADE_OPTIONS.md`：候选评估结论不变；本文落实为"配方 + 资产 + 步骤"。
- `IOS26_BOOT_EXPERIMENT.md`：实测定稿，证明 loader 侧完美、必须换内核。
- iOS 16 PANDORA 基线（`kernel.development.pandora`）保持不动。

## 7. 已下载资产清单

`E:\AI工作目录\refs\`（全部离线可用）：

- `xnu-source.tar.gz`（18 MB）— Apple xnu-12377.121.6 官方源码压缩包，gzip 校验通过
- `xnu-xnu-12377.121.6/`（97 MB）— 解压的纯净源码基线（保留不动）
- **`xnu-dada-tree/`（124 MB）— 已应用 dada 补丁的完整高通底座源码树（git 干净，可直接编译）**

`E:\AI工作目录\refs\keyfiles\`（全部离线可用）：

- `xnu-12377.121.6-dada.patch` — 3,447,829 B，核心底座补丁
- `xuanwu-SETUP-fresh-clone.md` — 13,050 B，构建/上机指南
- `base_xnu-build.sh` / `base_xnu-env.sh` — 编译命令 + 环境变量
- `xnu-deps_setup.sh` — 14,404 B，工具链自建脚本
- `kernel_apply.sh` / `kernel_HISTORY.txt` — 底座配方 + 变更历史
- `xw_board_config.h` — 板级配置（BCM2837 路径）

注：xuanwu 122 MB 源码树与 xnu 173 MB 源码的 git/tarball 下载均因网络过慢中止，
未落盘。核心补丁已本地化，源码可在确定下载策略后再取。

## 8. 待决策：大文件下载策略

三个大件都要走 GitHub 慢速通道，需选一种策略：

| 策略 | 做法 | 优/劣 |
|---|---|---|
| A. 后台慢慢下 | WSL 内 `git clone` Apple xnu + THEOS，挂后台数小时 | 省事，但慢；断点续传需 `git fetch` 补齐 |
| B. 直链 tarball | codeload/raw 单文件下载，可断点续传（`curl -C -`）| 可恢复、可并行，推荐 |
| C. 换网络环境 | 用代理/镜像加速 GitHub | 最快，但需用户提供代理 |
| D. 只下必需子集 | 用 GitHub API 按文件抓 xnu 源码里被补丁改动的 210 个文件 + 编译必需文件 | 规避 173 MB 全量，但可能被隐藏依赖坑 |

**建议 B + D 组合**：先用 `curl -C -` 后台断点续传下载 xnu tarball 与 SDK，
同时按 API 抓取关键文件作为先行分析。全程不碰手机；需要固件时再请用户插线只读采集。

## 9. 实跑结果：arm64e 内核已成功编译（2026-12-03 13:07 GMT+8）

编译命令：

```bash
XNU_ARCH=arm64e MACHINE=BCM2837 RC_DARWIN_KERNEL_VERSION=12377.121.6 \
  /home/qq107/xnu-work/base/xnu-build.sh -j8
```

最终产物：

| 项 | 值 |
|---|---|
| 内核 | `mach.development.bcm2837` |
| 路径 | `~/xnu-work/base/xnu-src/xnu-12377.121.6/BUILD/obj/DEVELOPMENT_ARM64_BCM2837/mach.development.bcm2837` |
| 格式 | Mach-O 64-bit arm64e executable |
| 大小 | 19,589,424 B |
| SHA256 | `51a2d48dec9495f412f51df15f3e0c83e4a6a1391b8fd09e2bf55682349648fc` |

12 轮编译迭代的收敛过程：

1. `__builtin_clzg/ctg`、PAC `.arch_extension pauth`、Apple `-fptrauth-*` 参数：由
   `xnu-clang` 包装器 + 强制兼容头处理。
2. `IOExtensiblePaniclog` 自定义头重复定义类、宏里杂散 `/`：重写为只提供 iig
   `*_Methods` / `*_KernelMethods` 宏。
3. `arm_user_jop_disabled`、`arm64_cpusubtype_uses_ptrauth`、4 个直接调用的
   `__builtin_ptrauth_*`：在强制兼容头里补 no-op 实现（Qualcomm 平台无硬件 PAC 密钥）。
4. `task->shared_region_id` 守卫从 `__has_feature(ptrauth_calls)` 改为 `HAS_APPLE_PAC`，
   并在 `redwood_kernelsupport.c` 补 `shared_region_find_key` /
   `task_get_vm_shared_region_id_and_jop_pid` / `task_set_shared_region_id`。
5. `ptrauth_utils_sign_blob_generic` 重复定义：C 侧 no-op 实现加
   `!defined(HAS_APPLE_PAC)` 守卫，汇编实现保留。
6. iokit `Tests/TestServices` 与 dada WiFi/BT 后端（`nw_*`、`hakios_bt_*`、
   `hakios_dada_wifi_init`）不参与首版 bring-up，已从 `files` 和生成 Makefile 摘除。
7. `plutil` 硬编码 `/usr/bin/plutil`：改走 `host/bin/plutil` 垫片；
   `check_all_exports` 因 DriverKit 头为本地垫片而跳过（不影响内核链接）。

所有修复文件与补丁已保存到 `E:\AI工作目录\refs\keyfiles\xnu26-build-fixes\`。

### 启动链接入

用 `tools/swap_kernel_payload.py` 把内核换进已验证的 `payload26-tc.bin`，保留原
ADT、boot-args、TrustCache：

- boot-args：`debug=0x8 serial=3 cpus=8 keepsyms=1 rd=ufsroot0`
- 新 virt_base：`0xfffffff006000000`
- 新 entry：`0xfffffff0075434a8`
- 新 kernel_end：`0xfffffff008724000`
- phys_base / mem_size 不变：`0x8c0000000` / `0x13ff00000`
- 11 段（含 89,088 B TrustCache）
- payload SHA256：`4deda388f2a815bc4992552a7f829623adcd2b2f4df69ced43347194cd773e89`

再用 `tools/loader_repack.py` 复用已验证的 loader skeleton（0x39000）重打 boot img：

- `E:\AI工作目录\ios26-kit\boot\loader-boot-ios26-newkernel.img`
- 大小：19,943,424 B
- SHA256：`85569af5ae1c980da882537cdb50a0d0d44572f50d5f6f2dc622a6c684e9506e`

`bootimg_info.py` 解析通过：boot header v4、kernel 19,938,864 B、无 ramdisk、
arm64 Image、`NOUNDEFS|PIE`。

### 当前状态

手机未连接，尚未实机 boot。下一步：手机进 fastboot 后执行（RAM-only，不写分区）：

```bash
E:/AI工作目录/ios26-kit/host-tools/fastboot.exe devices -l
E:/AI工作目录/ios26-kit/host-tools/fastboot.exe boot \
  E:/AI工作目录/ios26-kit/boot/loader-boot-ios26-newkernel.img
```

验证目标：屏幕是否越过旧的 `XNU jumping` 黑屏卡点，并收集新的 panic/console 输出。
rootfs（AEA 卷）仍未接入，WiFi/BT 后端已暂时摘除，因此本轮不预期直接进入 iOS 桌面。

## 10. XNU live-return 诊断通道（2026-12-03，实现完成待实机验证）

**关键发现**：dada 的 `osfmk/arm64/loader_return.c` 内置了无串口诊断通道，
正是为 RAM-boot loader 设计的，但我们之前没接：
- 内核 `start.s` 里有 `loader_stub_slot`：`magic "XNULDRST"` + slot[1]=return stub PA
  + slot[2]=checkpoint 号 + slot[3]=(phys-virt) 偏移。
- 内核每个 `LOADER_CHECKPOINT n`（start.s 早期 1-11）和 `loader_checkpoint(n)`
  （C 代码 30-64）都会写 `loader_live.crumb=n`；若 slot[2]==n，则关 MMU、
  按约定 `x0=log PA, x1=log len, x2=reason(1=early exception/2=checkpoint/0=orderly),
  x3=code` 跳回 slot[1]。panic/超时也会走 `loader_jump()` 回传 1.5 MB 日志 ring。
- 我们没填 slot → slot[1]=0 → `loader_jump()` 直接 return → 日志全丢，这就是
  `XNU jumping` 后完全无输出的根因。

**实现**（源码副本 `E:\AI工作目录\ios26-kit\boot\loader-build\loader.c.live-return`
与 `start.S.live-return`，原文件已备份 `.bak2`）：
- `start.S`: 新增 `loader_return_stub`（存 x0-x3 到 live_arg0-3、恢复 VBAR/栈、
  调用 `loader_live_report()`）。
- `loader.c`: 新增 `arm_live_return()`（跳 XNU 前扫描已搬运段找 `"XNULDRST"`，
  填 slot[1]=stub PA、slot[2]=stopat）和 `loader_live_report()`（显示 REASON/CODE/LOGPA/LOGLEN）。
  boot-arg `stopat=N` 指定让内核停在第 N 个检查点。
- payload 段扫描确认 `"XNULDRST"` 在 seg2 (TEXT)，偏移 `0x2707f0`，三个 slot 原为 0。

**待实机验证**：镜像 `loader-boot-ios26-live6.img`（`-v stopat=6`，
sha256 `4e543bdf…a087`）。手机进 fastboot 后 RAM boot：
- 若屏幕出现 `LIVE XNULDRST slot armed` + `STOPAT 6` + 之后 `REASON checkpoint / CODE 6`，
  说明通道打通，可用二分法把 stopat 逐步加大定位死亡点。
- 若停在 `XNU jumping` 无返回，说明内核在 checkpoint 6 之前就死了（早期 start.s/PAC/MMU 阶段）。
- 备选 checkpoint：11（进 arm_init 前）、30（进 arm_init）、50（首个 kprintf）、52（PE_create_console 前）。
