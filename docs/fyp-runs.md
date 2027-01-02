# 原机配置、自动登记与逐轮交接

同机同用户继续使用现有软件入口。常驻连接仍按原会话身份复用。批处理和独立读者仍在自己的进程执行。连接诊断成功后保存本机安装和解释器标识。再次调用 `native connect --open 新目录` 时，配置相同则返回 `REUSED_CONFIGURATION` 及上次实测时间，不启动厂商程序。确有故障需重测时加 `--refresh`。已绑定的 COMSOL 安装传给该服务的独立工作进程，显式安装选择及原身份校验继续生效。

## 使用原授权

- 普通单案沿用 `python -B scripts/case_flow.py new TASK --execute`。存在原清单时直接使用。全新 FYP 工况已有原文、选点、授权和评分绑定时自动生成本地清单。多案保留选点顺序，其他条目的 task 指向同目录任务。资料不能唯一对应时沿用原完整清单，不能把第一案当作全部。
- 受管队列可用 `python -B scripts/managed_queue.py --selection FILE SHA256`。使用原主机批准的 selection 文件，按原顺序生成并复用清单及 host 配置。轮到工况时才需要对应构建。已有手工登记仍用原 `--profile FILE SHA256`。恢复前由原服务读取状态并核对归属。
- 新独立对照用 `python -B scripts/managed_queue.py --comparison-task TASK SHA256`，按批准顺序重复该选项。复用已有比较清单。新实验还没有清单时，沿用原配对核验，从已批准的独立实验和评分来源自动生成清单。仅在原范围含停止演练时传 `--drill`。自动登记不授予额外权限。旧实验不要重建登记。
- 现有执行者仍持有互斥与 Guard。首投开始计时，保存、独立重开、复核和纠偏共享原截止。中断先查原作业，历史握手不证明当前作业存活或科学达标。

## 看板

本地 FYP 正式提交账本事件后，每个已提交且有终态的原生 Job 在清单旁的 `.fyp-runs` 留一份脱敏明细。Run ID 同时绑定主机、工况、操作、输入、原钟和进程身份。按资产配对逐项原文参考、实测值、单位、误差和已有裁决。保留原始迭代上限和实测步数，不能据此推定下一案轮数。无有效解不评分。原生账和正式科研裁决仍是核验依据。

宿主已获共享表写权限时，复用该身份的 Google 默认应用凭据，安装可选依赖 `.[fyp-board]`，在启动原入口的宿主环境设置 `P2S_FYP_SPREADSHEET_ID` 为协同看板 ID。仅向既有「运行与交接」A:N 追加文本。程序不写任务分配、冻结页、审核正文或许可信息。缺少网络或写权限时保留本地记录。后续轮次自动重试，或用 `python -B -m server.fyp_board 清单所在目录` 单独补传。宿主仅有连接器授权时可读取待同步 JSON 的 cells，先按首列 Run ID 查重，再追加原 14 列并核对，勿混用两种写入者。

同一请求[原子追加](https://developers.google.com/workspace/sheets/api/reference/rest/v4/spreadsheets/batchUpdate)并写入[表内唯一元数据](https://developers.google.com/workspace/sheets/api/guides/metadata)。回执丢失时核对原键。冲突或表头变化只影响同步。没有看板配置的主机仍能正常运行。
