# COMSOL 保存后网格统计复核

本页仅适用于比较实验首案求解返回后，保存副本在原 JVM 的 loadCopy 比较中报告 `saved result differs: mesh_element_count`，且原终态封存了 `solved-before-results.mph` 的情况。成功提交、失败终态、补读证据和科学评分分别保留。

## 原机只读补证

由原所有者在原登记环境中使用新版本的解压目录及原受管 Python。保持原 `P2S_ENROLLMENT`、`P2S_ENROLLMENT_SHA256` 和原安装位置。用原始脱敏事故回执路径及传递时核实的 SHA256，按下式运行。该命令只做补读，不调用 workflow_run 或创建新的实验。

```powershell
& $py -B -m server.comsol_checkpoint $receiptPath $receiptSha256
```

回执沿用现场已提供的 receipt.json，包含原任务、FYP、指标、原终态与作业标识、原时钟、原生日志摘要及两份模型的字节摘要。先核原所有者、比较实验回放、原任务和原生终态。原账只绑定提取前检查点。结果文件使用外部回执中的摘要独立核对，不能追认为当时已完成的正式保存。两个文件都锁定只读。用原绝对截止及单调钟剩余量限制独立读者，保留互斥、资源核查、Windows Job 和 Guard。原钟已过不启动补读。若其他作业占用，保持原排程。

读者在独立 JVM 内 loadCopy 两次。针对单一实数稳态解和单部件、单几何的三维网格，核对解向量、求解器返回的网格、坐标、各类元素连接关系与几何实体编号。只在检查点的内存副本中建立原配方的结果节点。先取原配方量，再对全部三维域按 tet、pyr、prism、hex 分项统计，保留质量度量名称。读者不调用研究计算、写入模型或生成正式 results.csv。两份 TSV、独立 PID、进程清场、Guard 回执和摘要保存在原运行目录下独立的 `checkpoint-read/`。已完成则复用核过的回执，残缺时保留现场，不能据此新投。

输出 `MATCHED_READS_ONLY` 仅表示这两份副本本次读数相符。`DIFFERENT` 给出差异键及两个读数。两者都保留 `HOLD_RECONCILE`、原 `FAILED`、原始抽取值 `UNKNOWN` 和 `NOT_RUN` 评分。原始首次取值若未记录就无法从重开重建。由原执行者按原流程在原截止后核销，终态和清场核实失败继续保留原状。

### 旧读者在网格查找处失败

仍使用上面的原回执和命令。若旧版网格读者在组件网格查找处退出 1，原始终态、Guard、零残留、源文件指纹和无 TSV 均可核实，兼容读者可在原钟内向同级 `checkpoint-read-mesh/` 补读一次。目录独立，意图中绑定旧读者、终态、日志以及新旧实现摘要。重复请求只复核已有记录。新读者失败也不能覆盖旧目录或滚动重试。

读者打印部件、几何、求解器原始返回值及枚举的网格标签。非空解标签必须匹配同一部件和几何。若返回空值，从解的扩展网格按几何单位提取节点和体单元，对全部体单元逐一比对角点坐标与连接关系，允许编号不同。只有唯一匹配可读。没有匹配、标签冲突或存在多个匹配时保留失败记录。核对依据为 COMSOL 6.3 的 [SolverSequence](https://doc.comsol.com/6.3/doc/com.comsol.help.comsol/api/com/comsol/model/SolverSequence.html)、[节点](https://doc.comsol.com/6.3/doc/com.comsol.help.comsol/api/com/comsol/model/XmeshInfoNodes.html)、[单元](https://doc.comsol.com/6.3/doc/com.comsol.help.comsol/api/com/comsol/model/XmeshInfoElements.html)及[网格数据](https://doc.comsol.com/6.3/doc/com.comsol.help.comsol/comsol_api_mesh.49.036.html)。开发者可用接口库编译仓库中的 dev-tests/CheckpointMeshTest.java 运行替身测试，不需初始化 COMSOL。

### 原登记中已有待审网格变化

普通 FYP 案收到旧版 `NO_BOUND_TRIAL` 后，如在原任务中已经绑定了当前版本能从原配方准确生成的待审数值候选，`workflow_status` 保留原回执并提示 `workflow_run`。由原执行者使用原操作号与登记摘要调用。旧请求按原字节留存。对同一账本、同一候选，单纯重连或切换版本不重复触发复审。原读回、工况核对、独立否决和时间预算照常生效。审阅无法通过时不投算。

## 新建配方

对于定义明确为全三维域体单元数和最小质量的新配方，可在 extract 中使用下式。参数使用该模型的真实部件、几何与原质量定义。

```java
r.putAll(NativeComsol.volumeMesh(m, componentTag, geometryTag, qualityMeasure));
```

该方法通过 [SolverSequence.getMesh](https://doc.comsol.com/6.3/doc/com.comsol.help.comsol/api/com/comsol/model/SolverSequence.html) 取解的网格标签。按 [COMSOL 6.3 网格统计接口](https://doc.comsol.com/6.3/doc/com.comsol.help.comsol/comsol_api_mesh.49.026.html) 显式设置三维域选择及质量度量，分类型对照网格与统计对象的数量。若无法解析解网格，保留缺证，禁止退回猜测的网格标签。旧调用的首读和重载读数超差时在 native.log 输出键名与两值，比较容差保持原值。

已登记的配方不可直接替换。相同代码版本与原有任务的兼容回放不授予改动既有资产的权限。独立首算若尚未提交，先对照已登记代码确定是否涉及该调用。任何实际改变的配方仅用于获准的新建实验，保留原登记与去重。

## 普通纠偏

带科研审阅的 response-v1 任务在有效首算后沿用原 `workflow_run`。只把可核实的单因素数值变化交给提议与独审，复核原始重开读数、输入、来源、实际候选摘要及剩余时间。故障补证不生成可评分样本或复算资格。保留 HOLD、否决和已存裁决，无需附加 GCI 或通用误差预算。
