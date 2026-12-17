# LoopPoint 工作流控制仓库

统一控制 SPLASH-2 应用构建、完整启动镜像生成、QEMU 功能测试与切片，以及外部 EMU 的完整 ROI 测量。

```text
looppoint-workflow/
├── workflow.py                   # 统一命令入口
├── controller/
│   ├── common.py                 # 输入身份、命令收据、复用 ELF 边界解析
│   ├── images.py                 # 应用构建、补丁、冻结镜像重打包
│   ├── kernel.py                 # 固定源码版本与配置，自行编译 Linux
│   ├── qemu.py                   # 并发功能测试与 ROI 验收
│   └── backends.py               # 调用 QEMU LoopPoint 和外部 EMU
├── configs/
│   ├── workflow.example.json     # 可移植配置模板
│   └── local.json                # 本机绝对路径，Git 忽略
├── dependencies.lock.json        # 源码提交、补丁与冻结输入哈希
├── deps/
│   ├── splash2-riscv/            # 程序子模块
│   ├── qemu/                     # QEMU 子模块
│   └── linux/                    # Linux v6.6.30 子模块
├── tools/image_build/
│   ├── repack_frozen.py          # 更新 rootfs、内核内嵌归档与固件内嵌内核
│   └── roi_smoke.c               # 动态指令回调、ROI 起止收据
├── patches/
│   └── fmm-team-ready-roi.diff   # FMM ROI 起点调整，可配置
├── tests/
└── artifacts/                    # 镜像、日志与切片，Git 忽略
```

详细的 Linux 镜像生成链路、每一步输入输出及一套可复制的完整命令，见 [docs/linux-image-build.md](docs/linux-image-build.md)。

EMU 通过 `emu.binary` 使用外部构建产物，其配置和命令行参数由使用者提供。

## 版本与构建范围

| 依赖 | 固定版本 |
| --- | --- |
| SPLASH-2 | `9f12c483bc0df09cfb783b847e48f63eaaa9219e` |
| QEMU | `e3734c9524e2657cf33a1ba5fd8337e2faf79a7b`，分支参考 `fix/looppoint-thread-local-lru` |
| Linux | `5697d159afef8c475f13a0b7b85f09bd4578106c`，标签 `v6.6.30` |
| 参考交叉编译器 | `riscv64-linux-gnu-gcc` 13.3.0 |
| 冻结组件 | `dependencies.lock.json` 逐文件 SHA-256 |

当前实现支持 FFT 和 FMM 的双 hart 冻结镜像模板。应用由固定提交的 SPLASH-2 源码重新编译。默认 `build` 路径复用 Linux、启动固件和 `/init` 的既有冻结组件。新增 `kernel` 阶段可从公开源码重新编译 Linux 并替换内核 payload。启动固件与 `/init` 仍沿用模板，完整系统从零构建尚未完成。

镜像重打包工具由本地恢复工作实现。它根据冻结组件的实际二进制布局校验并替换 `/bin/fft` 或 `/bin/fmm`，更新 initramfs 大小，再更新固件中嵌入的内核。工具源码保存在本仓库。

LoopPoint 的源码同步分析、SCFG/DCFG、循环验证、map、region、聚类和 checkpoint 算法由 QEMU 子仓库提供。

## 准备环境

需要 Python 3.9+、Git、Bash、GNU make、m4、libtool、RISC-V GNU 工具链、宿主 GCC、pkg-config 与 GLib 开发文件。交叉构建使用上游 `build.sh -r -p PROGRAM -u profiling`。

```bash
cp configs/workflow.example.json configs/local.json
```

编辑配置，填写以下路径。

| 配置 | 含义 |
| --- | --- |
| `splash2_source` | 固定版本的干净程序仓库，默认 `deps/splash2-riscv` |
| `linux_source` | 固定提交的 Linux 子模块路径，默认 `deps/linux` |
| `qemu_source` | 含 `experiments/looppoint-header/looppoint.py` 的 QEMU 源码路径 |
| `qemu_binary` | 已构建、支持 `nemu` 机器与插件接口的 QEMU |
| `frozen_root` | 冻结镜像组件根目录 |
| `tool_path` | 可选本地工具目录，例如提取的 libtool 可执行文件目录 |
| `harts` | 当前模板为 `2` |
| `tcg` | `single` 或 `multi` |
| `fmm_team_ready_roi` | 是否应用 FMM ROI 调整补丁，默认 `true` |
| `restorer` | checkpoint 生成所需的恢复器文件 |
| `kernel_cross_compile` | 内核交叉工具链前缀，重建当前要求锁定的 GCC 13.2.0/Binutils 2.42 |
| `emu.binary` | 外部兼容 EMU 可执行文件 |
| `emu.arguments` | EMU 参数数组，可使用 `{image}`、`{output}`、`{region_config}` |
| `emu.environment` | EMU 启动环境配置 |

配置中的相对路径以本仓库根目录解析，命令中的 `--build`、`--output` 也遵循该规则。冻结目录需要满足以下结构，且哈希与锁文件一致。

```text
FROZEN_ROOT/
├── fft/
│   ├── rootfs.cpio
│   ├── kernel.Image
│   ├── firmware.bin
│   └── image.json
└── fmm/
    ├── rootfs.cpio
    ├── kernel.Image
    ├── firmware.bin
    └── image.json
```

子模块按主仓库记录的提交检出。

```bash
python3 workflow.py --config configs/local.json prepare
```

已有本地 QEMU worktree 时，可以在配置中使用其路径，仅初始化程序和 Linux 子模块。

```bash
python3 workflow.py --config configs/local.json prepare --repositories splash2 linux
```

`prepare` 取得源码。`qemu_binary` 指向单独构建完成的 QEMU 可执行文件，具体编译配置遵循该子仓库要求。

## 构建镜像

```bash
python3 workflow.py --config configs/local.json build \
  --workloads fft fmm --output artifacts/build-001
```

构建前检查程序源码提交、已跟踪文件修改、冻结组件与补丁哈希。每次构建使用独立的源码副本，上游共享的 `libhooks.a` 按依赖顺序构建。生成以下产物。

```text
artifacts/build-001/
├── build.json
├── source/                       # 本次构建的应用源码及 ELF
├── logs/                         # 命令、退出码、耗时及 stdout/stderr
└── images/
    ├── fft/
    ├── fft-selftest/
    └── fmm/
        ├── rootfs.cpio
        ├── kernel.Image
        ├── firmware.bin
        ├── image.json            # 下游 LoopPoint 可读取的镜像身份
        └── repack.json           # 模板布局及重打包输入/输出哈希
```

FFT 默认使用 `-m16 -p2`，自检镜像增加 `-t`。FMM 参数和输入数据继承冻结根文件系统。本阶段只替换应用并保留模板启动方式，线程数绑定双 hart 模板。

`fmm_team_ready_roi=true` 会应用保存的补丁，将 ROI 起点移动到 worker 取得 ID、团队就绪后，并新增两道 barrier。该设置会改变 ROI 范围与同步行为，构建收据记录其开关和补丁哈希。设为 `false` 可构建上游原始 ROI 位置。

## 从源码重新编译 Linux

已核实旧内核基于公开的 Linux `v6.6.30`，提交为 `5697d159afef8c475f13a0b7b85f09bd4578106c`。源码可在以下仓库取得。

```text
https://github.com/OpenXiangShan/riscv-linux.git
https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git
```

源码追溯和此前重建使用的对应官方发行包，其 SHA-256 已与 kernel.org 的 `sha256sums.asc` 核对。当前默认构建入口使用同版本 Git 子模块，发行包保留为显式替代。

```text
linux-6.6.30.tar.xz
b66a5b863b0f8669448b74ca83bd641a856f164b29956e539bbcb5fdeeab9cc6
```

本次追溯找到的原始构建路径为 `/nfs/home/liqianruo/multithread-riscv-workloads/linux-6.6.30`。其 81,717 个发行版常规文件逐一与源码包比较，全部相同。只读检查了该目录，没有修改原持有者的文件。共享旧 `vmlinux` 转出的原始 Image 与 FFT/FMM 冻结内核，除了内嵌 initramfs 区域以外逐字节相同。

旧配置从共享的 `include/config/auto.conf` 恢复，保存为 `configs/kernel/linux-6.6.30.allconfig`。它包含 439 个有效选项，通过 Kconfig `allnoconfig` 重新生成完整 `.config`。每次编译前要求有效选项一致，只替换 initramfs 的输入文件路径。原目录当前 `.config` 后来已经变动，不将它冒充旧配置。

在 `kernel_cross_compile` 填入匹配工具链前缀后运行以下命令。

```bash
python3 workflow.py --config configs/local.json kernel \
  --build artifacts/build-001 \
  --output artifacts/kernel-001 \
  --work-dir /absolute/path/to/local-scratch/kernel-001 \
  --jobs 32
```

默认从 `linux_source` 指定的 Git 子模块构建，检查提交和已跟踪文件无修改后，将受 Git 跟踪的源码导出到独立构建目录。未跟踪的旧编译产物不会混入。若明确传入 `--source-archive /path/to/linux-6.6.30.tar.xz`，则改用校验过哈希的官方源码包，作为离线替代路径。输出与临时构建目录均需为空。推荐使用本地磁盘作为 `--work-dir`，避免大量小文件编译落在 NFS。每个 case 都由 make 编译/链接新的 Image，后续 case 复用已编译的目标文件，只更新内嵌归档及受影响目标。

生成结果包含 FFT、FFT 自检、FMM 的 `kernel.Image`、`firmware.bin`、`vmlinux`、`System.map`、完整 `.config`、`vmlinux.symvers` 和下游镜像 manifest。内核对象树保留在 `--work-dir`，该目录属于临时构建产物。

新内核覆盖的是内核代码与内嵌归档。外层 boot stub、设备树和 OpenSBI 等启动固件仍保留，构建器校验旧 kernel payload 唯一且新旧长度一致，防止静默改变启动布局。

```bash
python3 workflow.py --config configs/local.json test \
  --build artifacts/kernel-001 --output artifacts/kernel-qemu-001
```

切片和 EMU 命令也使用 `--build artifacts/kernel-001`，并继续引用原应用构建的源码和 ELF。

同一源码、配置和工具链能够重建可运行内核，但普通重建的用户名、主机名、时间和内嵌应用内容会变化，不将启动通过当成完整 Image 哈希相同的证明。本轮未证明完整固件 bit-for-bit 复现。

原始配置未启用 `CONFIG_MODULES`，因此“直接给旧内核加载一个新模块”也不是可用前提。如需修改 timer 行为，应单独设计内核修改和对照实验，不能在恢复基线时悄悄改配置。

## QEMU 功能测试

```bash
python3 workflow.py --config configs/local.json test \
  --build artifacts/build-001 --output artifacts/qemu-001
```

FFT、FFT 自检和 FMM 分别启动独立的 QEMU 进程并发运行。每项检查以下证据。

- QEMU 正常退出，并在 UART 中看到对应应用的 `SPLASH_EXIT ... wait_status=0`。
- ROI 起点与终点各命中一次，退出时 ROI 窗口已经关闭。
- 两个 hart 都有 ROI 内动态应用指令回调。
- FFT 自检输出 `TEST PASSED`。

`results.json` 汇总每项结果、宿主墙钟耗时及 ELF、镜像、QEMU 和插件哈希。FMM 数值正确性需要另外提供独立判定依据。QEMU 功能测试记录的宿主墙钟耗时用于运行诊断，目标周期由兼容 EMU 测量。

### ROI 边界

控制器复用 QEMU 子仓库 `derive_tcg_runtime_artifacts()` 的 ELF 控制转移解析。S 使用 `__parsec_roi_begin` 调用返回后的 PC，E 使用调用 `__parsec_roi_end` 前的 call PC。完整 ROI 功能测试与 EMU 配置均按这个口径生成。应用地址范围同样来自该解析结果。

这套边界生成依赖最终 ELF，要求每个 hook 有唯一调用点。ELF 或固件发生变化后，使用本次 `image.json` 和重新生成的 maps、checkpoint。

## 调用 LoopPoint 切片流程

先查看实际传给 QEMU 子仓库的命令。

```bash
python3 workflow.py --config configs/local.json slice \
  --build artifacts/build-001 --workload fft \
  --output artifacts/slices-fft --method dcfg --through maps --dry-run
```

移除 `--dry-run` 后执行。`--method scfg` 使用 SCFG 查循环，`--method dcfg` 使用动态发现路径。

```bash
python3 workflow.py --config configs/local.json slice \
  --build artifacts/build-001 --workload fft \
  --output artifacts/slices-fft --method dcfg --through maps
```

map 阶段之后，按 QEMU 子仓库产出的审查输入完成只读校验。需要继续时，提供该子仓库要求的审查收据和恢复器。

```bash
python3 workflow.py --config configs/local.json slice \
  --build artifacts/build-001 --workload fft \
  --output artifacts/slices-fft --method dcfg \
  --through checkpoints --resume --review /absolute/path/to/review.json
```

`--through regions` 可停在区域与聚类阶段。阶段状态以切片目录中的 `result.json`、`status` 等后端收据为准，启动器的退出码单独保存在 `*-launcher-*/process.json`。

## 外部 EMU 使用同一个镜像

QEMU 使用 `-bios firmware.bin` 加载完整系统，EMU 使用 `-i firmware.bin`。在 `configs/local.json` 配置实际的 EMU、平台内存、difftest 和 DRAMsim 参数。

```json
{
  "binary": "/absolute/path/to/compatible/emu",
  "arguments": [
    "-i", "{image}",
    "--ram-size=512MB",
    "--diff", "/absolute/path/to/matching-nemu.so"
  ],
  "environment": {}
}
```

将这一段填入配置中的 `emu` 字段。需要分配宿主核时，可将 `binary` 设为经过验证的调度包装器，并在参数中传入 EMU。8 个 host worker 的核心放置由所选包装器控制。

先生成启动预览。

```bash
python3 workflow.py --config configs/local.json emu \
  --build artifacts/build-001 --workload fft \
  --output artifacts/emu-fft --dry-run
```

确认参数后移除 `--dry-run`。启动器自动写出 `region.cfg`，设置 `LP_REGION_CONFIG` 和 `LP_QEMU_CONTROL=keep-timers`，使用支持该通知协议和 region 测量接口的外部 EMU。上述配置按匹配的 difftest PC 观察接口使用，其他观察接口需要补齐对应构建与输入。

运行退出后检查 `region-end.json` 存在且 `measured_cycles` 为正。完整测量的有效性还需核对 S/E 命中、ROI 指令、异常和输出正确性。checkpoint 重复运行和加权外推比较继续使用已有测量后端，其接入与本轮新镜像的实测验收待完成。

## 内核重建验收

独立验收脚本直接读取产物。它核对 `vmlinux → Image` 转换、固件中的真实新内核、模板启动代码未变、嵌入归档、439 个有效配置项，以及实际启动命令、UART、ROI 收据。

```bash
python3 tools/kernel_build/verify.py \
  --build artifacts/kernel-001 \
  --applications artifacts/build-001 \
  --tests artifacts/kernel-qemu-001 \
  --output artifacts/kernel-validation.json
```

源码包模式的验收额外传入 `--archive /path/to/linux-6.6.30.tar.xz`。

验证通过只代表列出的构建/功能检查通过。目标处理器性能、异常开销归因、FMM 独立数值正确性和 EMU 实测仍分别验收。

## 本地验证

```bash
python3 -m unittest discover -s tests -v
```

测试包括镜像布局边界、容量、ELF/固件身份变化、切片输入目录、checkpoint 恢复器要求、外部 EMU 配置、内核配置一致性和 boot payload 布局保护。运行验证记录保存在 `artifacts/`，源码仓库保存脚本、配置模板、补丁和依赖版本。
