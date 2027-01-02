# 正式提交接口冻结记录

基线为 PR #79 的 `2e066c8bd4e79f0a9331cd4fbe7dd121bb47a555`。2027-01-01 两台原机均已通过现有 Managed MCP 真实首投。复用这套封装，不另建启动器。本文和测试仅供开发维护，运行中的任务不读本文，不需要增加表单、握手、签批或预检。

## 已观察到的边界

| 原机与路线 | 当时记录的 Job | 北京时间首投 | 证据范围 |
| --- | --- | --- | --- |
| PC7 Fluent | 47752 | 21:24:29.1011609 | 原窗口经 Dot 转交的首投回执，MCP SDK 1.30.0 |
| PC9 COMSOL | 47736 | 21:32:06.8795791 | 脱敏首投回执，记录当时已有一次提交，状态 RUNNING |

这两条首投记录支持入口实际到达首投。后续补件确认 PC9 的 47736 在求解返回后、同进程保存重载比对时失败，退出码 1，残留 0，未达独立重开。历史 PID 不作为操作标识。两机后续状态以原机持久账及原生回执为准。

## 复用方式与职责

1. 原所有者沿用 `scripts/managed_stdio.py` 的既有登记。查询用 `workflow_status(operation_id, enrollment_sha256)`，开始或合法接续用 `workflow_run(operation_id, enrollment_sha256)`。沿用原操作号和原登记摘要。不要向接口传命令、路径、临时授权、替代资产或新时钟。队列回执 QUEUED_ONLY 仅代表受理，IN_PROGRESS 只观察同一工作。
2. `Service.call → work → drive → dispatch` 复用已登记的执行者和互斥，按原普通、FYP 或比较实验路线进入 `managed_workflow.run`。先读取原账，按原案判断首次提交、观察、复诊或核销。科研层只提交符合原范围的提议，不直接调用启动器。禁止用第二个驱动接管在途工作。
3. 首投沿用 `local_cases.claim/execute/supervise`。原生工作进程就绪后在首次放行边界由 `Watch.arm` 记录首投、四小时绝对截止及单调时钟上限。Guard 绑定、意图持久化在发布 release 之前。中断后不以缺回执或 PID 消失推定未投。修订沿用 `case_revision.run/perform` 及 `RemainingWatch`，共用首案剩余预算，不从重开、热修复或重连重新起算。
4. 原任务和输入摘要、原所有者、父案、实际 Job 及创建时刻、首投和截止由已有登记和本地账关联。原机从 `.paper2simu-local/cases.sqlite3`、终态和 Guard 回执核对提交与清场。Fluent 保存解对及独立零步读回、COMSOL 保存模型和独立读者均按原通道取证。FYP 消息、CI、提交成功、科学判定各自独立。

## 维护约束

一般科研、诊断、补证、评分或候选生成改动不得修改冻结提交层。只有出现该层新的真实故障，提供单独证据并得到用户明确确认后才可修改该层。禁止为通过测试直接刷新摘要。这个约束只用于开发变更，已授权的日常执行无需再次批准。

下表为基线 Git 原文件 SHA256，供追溯。开发回归 `tests/test_managed_submission_freeze.py` 只检查列出的入口与提交实现片段，换行规范化为 LF。stdio 启动脚本整体固定。科研诊断、候选和结果分析代码不在提交保护范围内。

| 文件 | 基线 SHA256 |
| --- | --- |
| `scripts/managed_stdio.py` | `559333cf1466951b1aaac4d65b34e23580ff6b69ff726dfbc3001a46cf005066` |
| `server/managed_workflow.py` | `44d8b646a1c9edf28266c51c8e454743e738ef44013ff91f7aa163703f4d4a6e` |
| `server/standalone.py` | `c477b459ec8f1f10660454d3eacd74c32d9e9c68f1f7b46b8c0e51463a41d9cc` |
| `server/local_cases.py` | `afe48b158b5d9b1a9295e7d3db8da57dd25d7ecf222d2aa5d06787e694994914` |
| `server/managed_job.py` | `f00e4ecdd185bd05cc63346998d45143814e9670662087bca4e3a8118b84ccd2` |
| `server/windows_job.py` | `49e5c0ebbaf9ad00176b3dd70d685389f3e5b97b2b08c0e1c6393103a8de6efd` |
| `server/clinic_guard.py` | `6c89cece70a409934027199f868ceb10de3e14b0f05d5f0b2706b1e3f57966c1` |
| `server/case_revision.py` | `94ec6b3453e617d9af2bdbf323719889dbe91dc3f0f2775f13a482734f56bfa8` |
| `scripts/NativeComsol.java` | `f1b10564e7421c3775ab5c49be8b175ec78556c976c11c9cc63f3a3e579aed57` |

另按同一基线校验 Service.drive、普通与比较实验首投分支及 Java 建模至 RETURNED 的片段。保存后比对、只读补证与科研分析不改变上述调用。

运行 `python -B -m pytest -q tests/test_managed_submission_freeze.py`。Windows 上用现有合成工作进程运行 `python -B -m pytest -q tests_windows/test_win_managed_workflow.py tests_windows/test_win_fyp_migration.py`，覆盖 MCP 请求、重复驱动、Guard、重开及同钟接续。合成程序不证明真实商业软件的科学结果。

PR #81 的 `e788963a461880d11bf01eee60136cac032c0fb5` 沿用相同的 workflow_run 签名和核心监督函数。其 stdio、状态查询、归属核对、修订与 RNG 恢复存在独立实现。此记录只冻结 #79，不替换 #81。
