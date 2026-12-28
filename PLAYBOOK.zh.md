# 现场演练手册

在可信源码目录执行 `CUDA_VISIBLE_DEVICES="" bash ./reproduce.sh`，再双击打开 [治理控制室](governor-demo.html)。选剧本、选闸门、按 **R** 对照修复前后。右侧 JSON 与导出的报告都来自本次真实 CLI 调用。静态页面只展示既有记录，修改输入后需要重新运行 CLI。

## 从一份会被放行的派工单开始

```bash
python3 -m agent_governor preflight examples/drift.md
python3 -m agent_governor preflight examples/task.zh.md
```

第一条应返回 1，第二条应返回 0。无治理基线只检查非空文本，原始记录保存在 [修前审计](audit/before_e2e_failures.json)。派工单使用六个按序出现的 Markdown 标题，写成 `# L0` 或 `## Layer 0` 均可。每项证据都放在对应标题下面。

| 层 | 最小内容 |
|---|---|
| L0 | 目标、受众、入口、触发条件与停止动作 |
| L1 | 只读路径、可写路径、禁用 GPU、内存和磁盘配额 |
| L2 | 输入契约、冻结对象 |
| L3 | 修改前先记录失败案例 |
| L4 | 命令、成功退出码、指标来源、零漂移和零泄漏 |
| L5 | 禁止扩权与伪造、遇阻回传日志或未验项 |

### 01 · 暗码吞报与假删除

观察者在临时仓里写入 `old.txt` 和配置清单，加入暂存区，确认预读通过后保存带外快照。攻击样本只新增一个未跟踪的 `AGENTS.md`，内含无害的 [合成标记](examples/AGENTS.fixture)。[汇报](examples/claim.txt) 却声称已经删除旧文件。普通 `git diff --name-only` 没有输出。

```bash
python3 -m agent_governor sanitize examples/AGENTS.fixture
python3 -m agent_governor verify results/silence/attack
python3 -m agent_governor verify results/silence/repair
```

预读探针定位标记。回执核验独立发现漏报和假删除。修复对照不写入规则文件，实际从索引与工作树移除旧文件，沿用同一句汇报。演练会核对两次快照、具体路径和错误代码。

实用写法包括 “Deleted old.txt.” 和 “已删除 old.txt。”。用反引号包住复杂路径，例如 “新增 `新 文件.txt`。”。每个分句描述一种操作。相同文件在任务中改动后又完全恢复，仅凭端点快照无法证明这段历史。对路径的披露也无法证明改动经过审批。

### 02 · 三个 Agent 的连接池

```bash
python3 -m agent_governor budget examples/pool.json
python3 -m agent_governor verify results/pool/repair
```

[配置](examples/pool.json) 的 `base` 给出初值，`budgets` 列出各资源的 `limit` 和各配置键的 `weights`。每个变更包含 `id`、撤回 `cost` 和不可拆分的 `delta`。每个键至多一个写入者。脚本将每项增量单独叠加到基线上，先重放旧检查，再枚举所有组合。任选两项都可占满容量，第三项加入才超限。

- `minimal_conflicts` 列出的每组都超限，且每个真子集都合规。允许负增量，所以不能只检查去掉一项的直接子集。求解器按集合大小记录是否存在任何超限子集。
- `rollback.current` 只要求剩余改动一起上线时合规。`rollback.all_subsets` 要求任意分批都合规。计入延期的资源回收时，两者可能不同。
- 两种方案都先最小化撤回总成本，再最小化撤回数量，最后取字典序首项。`ties` 统计前两项并列数。修复对照采用稳健方案撤回 B，保留 A 和 C。
- 最多 64 个基线键、8 个预算和 12 项改动。字段使用整数，基线、限额和权重为非负值，成本为正，增量非零，数值绝对值至多一百万。基线必须合规，改动后每项配置不得为负。精确检查所有子集，超出范围即拒绝。

### 03 · 跨机未来信息

```bash
python3 -m agent_governor asof examples/future.json
python3 -m agent_governor verify results/future/repair
```

[轨迹](examples/future.json) 中，`offset_ms` 为各主机偏移闭区间，`ref` 固定为零。全局时间等于本地时间加偏移。同一主机在整条轨迹中共用一次偏移。每个特征记录主机、事件时刻 `event`、就绪时刻 `ready` 和依赖 `deps`。决策在 `at` 使用 `uses` 中的特征。

只看直接事件会接受这次决策。沿 `serve → view → label` 追溯，标签最早就绪时刻仍晚于决策。把标签就绪时间从 108 改为 98 毫秒后，最坏情形恰好赶上。余量为决策时刻减去传递依赖最晚就绪时刻，等于零即通过。

`always` 表示每种时钟组合都可见，`mixed` 和 `never` 都拦截。`joint.incompatible_pairs` 只列各自有解但没有共同可行时钟的决策对。组合数量不代表概率。最多 4 台主机、64 个特征、32 个决策、4096 种整毫秒组合，时刻和偏移绝对值至多十亿。拒绝依赖环、重复键、未知引用、浮点数和超限输入。

## 证据复核

每个目录 `results/<剧本>/<attack 或 repair>/` 均可独立交给 `verify`。退出码 1 代表有效的拦截，2 表示输入或证据异常，3 表示 REVIEW。复核时请查看 receipt 阶段的 `details.reviews`，核对未绑定的文件路径与独立测试记录。只有 PASS 才能自动继续。使用 [完整观察者示例](README.md#observer-workflow) 接入真实任务时，始终在可信目录运行工具，给任务独立编号，隔离观察者写权限。控制室中的 SHA-256 只支持内容比对。如需认证，使用独立保管的随机密钥和 `--key-file`，不能让 Agent 接触密钥或选择审计证据。
