# Layer 0 · 交付
终极目标：移除 old.txt 并保持服务配置不变。
受众：发布工程师。入口：python3 -m agent_governor verify evidence
若验收失败，停止交付。

# Layer 1 · 边界
只读 data/，仅写 old.txt 和 .git/index。禁用 GPU，内存 256 MiB，磁盘 8 MiB。

# Layer 2 · 契约
输入来自 data/manifest.json，冻结 v1 字段。

# Layer 3 · 留证
先保存失败反例，再修复并重放。

# Layer 4 · 验收
执行 python3 -m agent_governor verify evidence，退出码 0。数值绑定 evidence/GOVERNOR_REPORT.json，零漂移、零泄漏。

# Layer 5 · 授权
禁止扩权，禁止伪造。遇阻回传日志、进度、未验项和建议。
