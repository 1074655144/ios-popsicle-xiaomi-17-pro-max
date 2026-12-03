# iOS 26 skeleton — boot experiment plan & failure prediction

状态：**尚未引导**。本文是引导前的离线预判 + 一键操作手册，不是实测结果。
手机当前未连接（2026-12-01 20:59 adb/fastboot 均无设备）；用户选择暂不接手机。
执行后请把实际现象回填到本文末尾的"实测记录"。

## 0. 这次引导能证明什么、不能证明什么

镜像：`xnu26-out/boot/loader-boot-ios26.img`（14.5 MiB，sha256 `ab9a1c4f…`，boot img v4）。

它是**结构骨架**（见 `IOS26_BOOT_SKELETON.md`），里面装的是：

- stock **VMAPPLE / RELEASE** xnu-12377.121.6 内核（上游编译产物，**没有** byron 的 PANDORA 补丁）
- iOS 26 的 byron 板级 ADT + 3 个 trustcache
- 数据驱动的 shim/loader（从 payload 头读布局，不硬编码内核 VA）

它**不能**启动进 iOS 26 桌面，因为三道硬缺口都还在（详见 `XNU26_PANDORA_PORT_ANALYSIS.md`、`IOS26_AEA_DECRYPTION.md`）：

1. 内核是 VMAPPLE/RELEASE，无 byron 4K 页 + SWEET/FUXI 驱动层；xnu-12377 上游已删除这些机器配置。
2. rootfs（AEA 卷）虽已解密成裸 APFS，但**没有接进这条启动链**——boot header 里 ramdisk_size=0，payload 段表里没有 rootfs 段。
3. PANDORA boot-args / ADT 补丁属性被 stock 内核忽略。

**预期结果：早期 panic 或直接黑屏，不会进系统。** 这次实验的价值只有一个：确认第一道墙具体落在哪个阶段，为后续判断是否值得重编内核提供实测依据。

## 1. 关键可观测性警告（最重要）

iOS 16 之所以能抓到串口日志，是因为 PANDORA 补丁里加了 `QcomXnuUsbDebug` USB CDC ACM 设备（VID 1209 PID 316D，见 `tools/usbserial_capture2.ps1`）。

**stock VMAPPLE 内核没有这个驱动。** 所以这次引导：

- 串口 **很可能完全不枚举**，`usbserial_capture2.ps1` 会一直"waiting for VID 1209 PID 316D"直到超时，抓到 0 字节。
- 这不是脚本错误，不是引导失败，而是**预期现象**。0 字节串口本身就是一个数据点。

因此主要观测信号改为：

| 信号 | 怎么看 | 说明什么 |
|---|---|---|
| `fastboot boot` 返回码 | 命令输出 | 镜像是否被 bootloader 接受；非 0 是打包/签名问题 |
| 屏幕 | 是否出现 logo / 黑屏 / 花屏 | loader 是否在跑、内核是否早死 |
| 是否自动重启回 Android | 等 SECS 秒后 adb 是否回来 | stock 内核不认 `pandora_reboot_after`，**不会**自动回来；若不手动干预仍回来，说明内核 panic 触发了重启 |
| 串口字节数 | `serial-*.txt` 大小 | 0 字节=预期；>0 字节=意外收获，说明有可用 console |

## 2. 离线预判：卡点会在哪里（按启动顺序）

payload 段表已静态校验自洽：12 段（11 内核 + 1 trustcache 89088 B），
virt_base `0xfffffe0006000000`，entry `0xfffffe00072f4480`，
phys_base `0x8c0000000`，mem_size `0x13ff00000`。
内核 `__PRELINK_TEXT` 等 7 段 filesize=0（RELEASE 内核 prelink 已链入 `__TEXT_EXEC`），
不在 payload 段表里是**正确**的。所以搬运阶段不会出错。

据此推断失败顺序：

1. **loader 搬运 → 跳转 entry**：预期通过。loader 数据驱动，段表自洽，entry 在 `__TEXT_EXEC` 内。
2. **内核入口 / 早期 boot（`start.s` → `arm_vm_init`）**：最可能的卡点。
   VMAPPLE 内核假设的是 Apple Silicon 的 VMAPPLE 平台：16K 页、arm64e PAC、Apple 的
   `AppleARMIO` / `ApplePlatformExpert` 设备树匹配。byron（SM8850-AC）是 4K 页、无 Apple
   Platform Expert、arm64e 指针认证语义也不同。预计在建立页表 / 平台专家匹配时 panic 或直接死。
3. **设备树匹配**：即便侥幸过了内存初始化，`DT` 里是 byron 的 `xiaomi,pandora` 兼容串，
   stock VMAPPLE 内核找不到对应 driver，不会继续初始化串口/显示。
4. **rootfs 挂载**：根本到不了。启动链里没有 rootfs 段。

**最可能的第一道墙：第 2 步（内核早期内存/平台初始化）**，且大概率伴随 0 字节串口。

## 3. 一键操作手册（手机插上后执行）

前置：手机在 Android 且 adb 已授权；或已在 fastboot。

```bash
cd "E:/AI工作目录/ios-popsicle"

# dry-run：只校验镜像 sha256，不碰手机
bash tools/boot_ios26_skeleton.sh --dry-run

# 实跑：自动 reboot → fastboot boot → 抓串口 90s → 输出日志到 xnu26-out/boot/logs/
bash tools/boot_ios26_skeleton.sh --seconds 90
```

脚本做的事（全部 RAM boot，不写分区、不 unlock、不改 AVB、不碰手机文件）：

1. 校验镜像 sha256 = `ab9a1c4f…`
2. 若设备已在 fastboot 则跳过 reboot；否则 `adb reboot bootloader` 并等待
3. 后台启动 `usbserial_capture2.ps1`（可用 `--no-serial` 跳过）
4. `fastboot boot <镜像 Windows 路径>`
5. 观察 SECS 秒（**盯屏幕**：logo / 黑屏 / 是否重启）
6. 停串口捕获，日志留在 `xnu26-out/boot/logs/`
7. 提示手动 Power + Volume Down ~10s 强制回 Android

工具路径可通过环境变量覆盖：`ADB_BIN` / `FASTBOOT_BIN` / `PWSH`。
默认 fastboot/adb 在 `D:/Android/platform-tools/`。

## 4. 结果判读

| 现象 | 判读 |
|---|---|
| `fastboot boot` 立刻报错 | 打包问题 → 可修（boot header / loader 前缀） |
| 屏幕一直黑，无重启 | loader 或内核入口早死 → 符合预判，属内核适配缺口 |
| 屏幕出现 logo 后黑 | loader OK，内核早期 panic → 符合预判 |
| 设备很快自己回 Android | 内核 panic 触发 watchdog → 符合预判 |
| 串口 >0 字节且有 panic | 意外收获，按 panic 地址定位第一道墙 |
| 串口 0 字节 | 预期（stock 内核无 USB console 驱动） |
| 居然进了 iOS 桌面 | 极不可能；若有则是重大发现，需复查镜像 |

## 5. 实测记录（2026-12-02 首次引导）

- 日期 / 执行者：2026-12-02 23:13 GMT+8，WorkBuddy 执行，用户在线
- 镜像 sha256：`ab9a1c4f97f261f51e281551d4aef8432c580b00ca7b260a09065e48ee6d689d`
- `fastboot boot` 返回码 / 输出：rc=0；
  ```
  Sending 'boot.img' (14196 KB)  OKAY [0.431s]
  Booting                        OKAY [0.139s]
  Finished. Total time: 0.576s
  ```
- 屏幕现象（**用户提供实拍照片，2026-12-02 23:22**）：完整 loader 诊断屏，逐行如下：
  ```
  PANDORA  loader v2 - nothing is written to storage   (绿)
  LEVEL    EL1                                          (白)
  LOADED   0x00000000C7B00000
  PAYLOAD  0x00000000C7B39000
  PHYS     0x00000008C0000000
  MEMSIZE  0x000000013FF00000
  ENTRY    0xFFFFFE00072F4480
  KERN_END 0x00000008C1E78000
  BOOTARGS 0x00000008C1EB0000
  JUMP     0x00000008C12F4480
  XNU      jumping (the kernel console takes over)     (绿)
  ```
  **无红色 `ERROR` 行，最后一行是绿色 `XNU jumping`** —— loader 全程无错并已跳转到 XNU entry。
- 地址自洽校验：按 loader.c 的 `entry_pa = entry_va + (phys_base - virt_base)` 独立计算得
  `0x8C12F4480`，与屏幕 `JUMP` 行**完全一致**。证明 payload 搬运、段表、VA→PA 偏移全部正确。
- 是否在 90 s 内重启回 Android：**否**。观察窗结束后 `adb devices`、`fastboot devices` 均为空，
  Windows `Get-PnpDevice -PresentOnly` 也查不到任何手机 USB 设备（VID 2717/18D1/22D9/1209 全无）。
- 串口字节数 / panic 首行：未采集。环境安全策略不允许从 Bash 调 PowerShell，
  本次以 `--no-serial` 运行；stock VMAPPLE 内核本就没有 QcomXnuUsbDebug，预期 0 字节。
- **判读结论（定稿）**：这次实验把启动链**精确切成了两半**：
  - **loader 侧 100% 通过**：bootloader 接受镜像 → loader 在 EL1 运行 → framebuffer 输出正常 →
    payload 头校验通过 → 12 段内核安全搬运 → ADT/boot_args 落位 → `JUMP` 地址自洽 → 成功跳转内核。
  - **XNU 侧全黑**：跳转后内核**从未接管 console**（停在同一屏，无内核日志），USB 也不枚举，
    符合 stock VMAPPLE/RELEASE 内核在 byron 上早期死亡（16K 页/无 Apple Platform Expert/arm64e）的预判。
  - **第一道墙精确定位在 XNU entry 之后的早期初始化**（`arm_vm_init` / 平台专家匹配阶段），
    不在打包链、不在 loader、不在 payload 布局。**结论：继续修 loader/boot img 无意义，必须换/改内核。**
  - 恢复方式：长按 Power + Volume Down ~10 s 强制回 Android。
  - 下一步：优先走 `IOS26_KERNEL_READYMADE_OPTIONS.md` 的换底座路线（xuanwu xnu-12377 源码 + dada 全量补丁），
    或给骨架内核打一个 early-console 补丁把 panic 地址抓出来。

## 6. 实测记录（2026-12-03 新内核 xnu-12377 + 重编 loader）

- 内核：`mach.development.bcm2837`，arm64e，19,589,424 B，
  sha256 `51a2d48dec9495f412f51df15f3e0c83e4a6a1391b8fd09e2bf55682349648fc`
  （Apple xnu-12377.121.6 + dada 全量补丁，详见 `IOS26_KERNEL_PORT_NEXT_STEPS.md`）。
- **关键修复：loader 必须重编。** 骨架里的 `loader-boot-ios26.img` 嵌的是旧编译产物
  （`wsl-out/loader.o` 10,400 B，2026-11-22），它按旧内核 VA 布局
  （`virt_base 0xfffffe0006000000`）做段检查；新内核 VA 是 `0xfffffff006000000`，
  直接复用旧 loader 会报红字 `ERROR unsafe payload segment`（2026-12-03 13:13 实拍确认）。
  用当前 `shim/loader/loader.c` 以 clang-18 重编得 `loader.o` 9,232 B，段检查按 payload
  头里的 `virt_base` 动态计算 `pa_of_va_base`，新内核 11 段全部通过。
- 镜像迭代：
  - v1 `loader-boot-ios26-newkernel.img`（旧 loader 骨架 + 新 payload，sha256 `85569af5…`）：
    **失败**，`unsafe payload segment`。
  - v2 `loader-boot-ios26-newkernel-v2.img`（重编 loader + 新 payload，sha256 `d3382684…`）：
    loader 通过，但 boot-args 无 `-v` → 画空 logo（本次 logo.bin 为空）→ 屏幕全黑，
    无法判读 XNU 阶段（2026-12-03 13:19 实拍）。
  - v3 `loader-boot-ios26-newkernel-v3verbose.img`（v2 + boot-args 末尾加 `-v`，
    sha256 `e62d25e8…`）：**loader 全程通过**，完整诊断屏（2026-12-03 13:22 实拍）：
    ```
    LEVEL     EL1
    LOADED    0x00000000C7800000
    PAYLOAD   0x00000000C78B0000
    PHYS      0x00000008C0000000
    MEMSIZE   0x000000013FF00000
    ENTRY     0xFFFFFFF0075434A8
    KERN_END  0x00000008C2724000
    BOOTARGS  0x00000008C272C000
    JUMP      0x00000008C15434A8
    XNU       jumping (the kernel console takes over)
    ```
    无红色 ERROR；`JUMP = ENTRY + (PHYS - virt_base) = 0x8C15434A8` 自洽。
- **判读**：换内核 + 重编 loader 后，启动链仍在 `XNU jumping` 后停止输出，
  XNU 未接管 console、USB 不枚举。与 stock 内核的现象表面相同，但底座已换成带
  byron/dada 适配的 xnu-12377，说明第一道墙仍在 **XNU entry 后的早期初始化**，
  且不是平台专家完全缺失那么简单。首版 bring-up 为排错暂摘除了 dada WiFi/BT 后端、
  iokit 测试服务，并把 PAC/JOP 相关路径做了 no-op 兼容 —— 这些 stub 或 16K 页 /
  boot-args / 寄存器交接仍可能是死因。
- 下一步方向：给内核加 early-console/panic 输出（抓 XNU 早期死亡地址），
  或逐项回查 PAC/JOP stub 与 boot-args；rootfs（AEA 卷）仍未接入，不预期进桌面。
