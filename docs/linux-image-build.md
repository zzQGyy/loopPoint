# Linux 镜像如何生成

## 一、仓库负责什么

控制仓库固定以下三个源码子模块。

| 子模块 | 作用 | 固定版本 |
| --- | --- | --- |
| `deps/splash2-riscv` | 编译 FFT/FMM 及 ROI hooks，得到应用 ELF | `9f12c483bc0df09cfb783b847e48f63eaaa9219e` |
| `deps/linux` | 编译 Linux 内核，嵌入应用根文件系统 | `5697d159afef8c475f13a0b7b85f09bd4578106c`，`v6.6.30` |
| `deps/qemu` | 启动完整系统，执行功能检查与 LoopPoint 切片 | `e3734c9524e2657cf33a1ba5fd8337e2faf79a7b` |

子模块位置与远程地址写入 `.gitmodules`，实际提交写入父仓库 Git gitlink，并在 `dependencies.lock.json` 中记录。构建脚本核对提交，分支名只用作参考。Linux 子模块启用浅克隆，避免默认获取完整内核历史。

EMU 使用 `configs/local.json` 中的外部可执行文件路径，不管理其源代码仓库。

## 二、当前已实现的完整链路

```text
SPLASH-2 子模块                         冻结 rootfs 模板
      │                                /init、工具、库、输入数据
      │ build.sh                       │
      ▼                                │
FFT/FMM 应用 ELF ──────替换 /bin/程序────┘
                          │
                          ▼
                     新 rootfs.cpio
                          │
Linux 子模块＋恢复的配置 ───┤ CONFIG_INITRAMFS_SOURCE
                          │ make Image vmlinux
                          ▼
                 vmlinux → kernel.Image
                          │
冻结启动固件模板 ───────────┤ 替换内核 payload
boot stub、OpenSBI、DTB     │
                          ▼
                     firmware.bin
                    ┌─────┴─────┐
                    ▼           ▼
               QEMU -bios    外部 EMU -i
```

**Linux 是从源码重新编译的。根文件系统中除应用以外的内容和外层启动固件仍沿用模板。** 所以这是“应用＋Linux 源码构建、保留既有启动环境”的流程，还不是仅靠三个子模块从零重建所有系统组件。

## 三、每个步骤的输入和输出

| 步骤 | 实际执行 | 输入 | 输出与检查 |
| --- | --- | --- | --- |
| 1. 固定源码 | `workflow.py prepare` | `.gitmodules`、父仓库 gitlink、锁文件 | 检出的三个源码仓库，核对提交 |
| 2. 编译应用 | `workflow.py build` 调用上游 `build.sh -r -p fft/fmm -u profiling` | 应用源码、工具链、可选 FMM 补丁 | `source/<程序>/build/rv64/profiling/bin/<程序>`，记录 ELF 哈希 |
| 3. 更新文件系统 | `repack_frozen.py` 更新 CPIO 的 `/bin/fft` 或 `/bin/fmm` | 新 ELF、原 rootfs | 新 `rootfs.cpio`，原 `/init`、输入与工具保留 |
| 4. 生成内核配置 | `workflow.py kernel` 调用 Kconfig `allnoconfig` | 固定 Linux 源码、保存的 439 项有效配置、新 rootfs 路径 | 完整 `.config`，要求有效配置项匹配 |
| 5. 真正编译内核 | `make ARCH=riscv CROSS_COMPILE=... -j32 Image vmlinux` | Linux C/汇编源码、`.config`、内嵌 rootfs | 新 `vmlinux`、`kernel.Image`、`System.map` 等 |
| 6. 组装启动镜像 | 替换模板中唯一匹配的旧内核 payload | 新 `kernel.Image`、固件模板 | 新 `firmware.bin`，外层启动代码不变 |
| 7. 功能验收 | `workflow.py test` | 新固件、匹配的 QEMU 和 ROI 插件 | Linux 启动、应用退出、双 hart ROI 收据与 FFT 自检结果 |

当前 `build` 阶段还会产出一个复用旧内核的中间镜像，供恢复路径和模板校验使用。**需要使用自行编译的 Linux 时，继续执行 `kernel`，后续命令的 `--build` 指向 `kernel` 阶段输出。** 不要误用前一个目录。

## 四、准备外部依赖

1. 按 README 安装应用构建、内核构建和 QEMU 测试所需的宿主工具。
2. 准备锁文件所记录的冻结组件，保存在 `frozen_root/{fft,fmm}/` 下。
3. 准备已构建的兼容 QEMU，填写 `qemu_binary`。本控制器的 `prepare` 取得 QEMU 源码，但不自动编译 QEMU。
4. 在 `kernel_cross_compile` 填写匹配的 GCC 13.2.0/Binutils 2.42 前缀。
5. 复制并编辑配置。

```bash
cp configs/workflow.example.json configs/local.json
```

关键字段如下，绝对路径替换为本机实际位置。

```json
{
  "splash2_source": "deps/splash2-riscv",
  "linux_source": "deps/linux",
  "qemu_source": "deps/qemu",
  "qemu_binary": "/absolute/path/to/qemu-system-riscv64",
  "frozen_root": "/absolute/path/to/frozen",
  "kernel_cross_compile": "/absolute/path/to/toolchain/bin/riscv64-unknown-linux-gnu-"
}
```

这是需要修改的字段示例，不是完整配置文件。以 `workflow.example.json` 为基础保留其他字段。

## 五、从三个子模块开始构建

在控制仓库根目录执行以下命令。

### 1. 检出固定版本

```bash
python3 workflow.py --config configs/local.json prepare
```

使用现有外部 QEMU worktree 时，可只初始化另外两个子模块，并让 `qemu_source` 指向该 worktree。

```bash
python3 workflow.py --config configs/local.json prepare \
  --repositories splash2 linux
```

### 2. 编译应用并更新根文件系统

```bash
python3 workflow.py --config configs/local.json build \
  --workloads fft fmm \
  --output artifacts/apps-001
```

FFT 默认 `-m16 -p2`，另生成带 `-t` 的自检镜像。FMM 输入继承模板。当前模板固定两个 guest hart，不能只改一个配置值就换成任意线程数。

`fmm_team_ready_roi=true` 时会在独立应用源码副本中应用保存的 FMM ROI 调整补丁。此补丁会移动 ROI 起点并增加 barrier，应在对照实验中保持一致。

### 3. 从 Linux 子模块编译新内核

```bash
python3 workflow.py --config configs/local.json kernel \
  --build artifacts/apps-001 \
  --output artifacts/linux-001 \
  --work-dir /absolute/path/to/local-scratch/linux-001 \
  --jobs 32
```

`kernel` 默认检查 `deps/linux` 的提交和已跟踪文件状态，只导出受 Git 跟踪的文件到构建目录。它不在子模块内执行编译，也不带入子模块中未跟踪的旧 `.config`、对象文件或头文件。

配置保存于 `configs/kernel/linux-6.6.30.allconfig`。脚本将其中的 `CONFIG_INITRAMFS_SOURCE` 设为本次 rootfs 路径，再执行以下核心步骤。

```bash
make -C SOURCE O=OBJECTS ARCH=riscv CROSS_COMPILE=PREFIX \
  KCONFIG_ALLCONFIG=FRAGMENT allnoconfig

make -C SOURCE O=OBJECTS ARCH=riscv CROSS_COMPILE=PREFIX \
  -j32 Image vmlinux
```

这里 `SOURCE`、`OBJECTS`、`PREFIX`、`FRAGMENT` 是说明用占位符，实际值及完整命令见输出目录的 `logs/*/command.json`。

当前原模板的 initramfs 预留长度为 `14,800,896` 字节，脚本用零填充归档至该长度，保持现有布局。新旧 Image 长度必须相等，模板里的旧 payload 必须唯一，否则停止，不会静默截断或扩大镜像。

已验证模板的内核在固件中偏移为 `0x1000000`，根文件系统在内核中偏移为 `0x40d4e0`。构建器通过实际内容定位并核对，不要求使用者手工填地址。

### 4. 启动并验证新镜像

```bash
python3 workflow.py --config configs/local.json test \
  --build artifacts/linux-001 \
  --output artifacts/qemu-linux-001
```

各项 QEMU 测试并发运行。检查正常启动、应用退出、ROI 起止各命中一次、两个 hart 都有 ROI 内应用指令，以及 FFT 的数值自检输出。FMM 没有独立数值 oracle，正常退出不能替代其数值正确性证明。

### 5. 核对构建及启动证据

```bash
python3 tools/kernel_build/verify.py \
  --build artifacts/linux-001 \
  --applications artifacts/apps-001 \
  --tests artifacts/qemu-linux-001 \
  --output artifacts/linux-validation.json
```

## 六、生成文件的区别

| 文件 | 实际内容 | 如何使用 |
| --- | --- | --- |
| 应用 ELF | FFT/FMM 用户程序及调试信息 | 放入 rootfs，供源码、ELF、SCFG/DCFG 分析 |
| `rootfs.cpio` | 应用、`/init`、输入数据、工具和库 | 编译时嵌入 Linux |
| `vmlinux` | 带内核符号和调试信息的 ELF | 查内核 PC、分析异常、反汇编和验证构建 |
| `kernel.Image` | Linux 可加载原始二进制，内含 initramfs | 作为完整启动固件的 payload |
| `firmware.bin` | 现有启动固件加上新 Linux payload | 当前兼容 QEMU/EMU 的完整启动输入 |
| `image.json` | 应用、固件、内核身份和路径 | 传递给测试、LoopPoint 切片及 EMU 启动器 |
| `build.json` | 源码版本、配置、工具链、输入身份及阶段记录 | 追溯本次构建 |

典型产物目录如下。

```text
artifacts/linux-001/
├── build.json
├── logs/
└── images/
    ├── fft/
    ├── fft-selftest/
    └── fmm/
        ├── kernel.Image
        ├── firmware.bin
        ├── rootfs.cpio
        ├── vmlinux
        ├── System.map
        ├── .config
        ├── vmlinux.symvers
        └── image.json
```

后续切片入口使用以下目录。

```bash
python3 workflow.py --config configs/local.json slice \
  --build artifacts/linux-001 --workload fft \
  --output artifacts/slices-fft --through maps --dry-run
```

## 七、源码包替代路径与已知限制

无法检出子模块但已有官方源码包时，可明确增加以下参数。

```text
--source-archive /absolute/path/to/linux-6.6.30.tar.xz
```

此时记录的来源类型为 `official-release-archive`，验收命令也要传入 `--archive`。普通子模块路径记录为 `git-submodule`，不依赖源码包文件。

当前仍需保留冻结根文件系统、启动固件和匹配工具链。OpenSBI、boot stub、设备树以及原 `/init` 的完整源码构建未接入，因此只克隆三个子模块还不能从零生成所有系统组件。

本流程不承诺新旧镜像的 SHA-256 完全相同，编译身份、时间和应用内容会改变二进制。旧配置没有 `CONFIG_MODULES`，本阶段保留该事实，没有为 timer 实验改配置。

## 八、本地已完成的子模块路径验证

本轮实际执行了 `prepare --repositories linux`，以及不带 `--source-archive` 的 `kernel` 命令。构建收据中 `source_origin.kind` 为 `git-submodule`，提交为上面固定的版本。

本地记录位于以下位置，体积较大的产物和日志不加入 Git。

```text
artifacts/kernel-submodule-v1/build.json
artifacts/kernel-submodule-v1/images/{fft,fft-selftest,fmm}/
artifacts/kernel-submodule-qemu-v1/results.json
artifacts/kernel-submodule-validation.json
```

三项 QEMU 功能/ROI 检查通过，FFT 数值自检通过。新镜像的 EMU 周期与性能验证尚未在本阶段执行。
