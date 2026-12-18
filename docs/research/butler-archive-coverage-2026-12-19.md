# 2026-12-19 开发接续 W2：冷归档独立覆盖核验

继承 [W1](./butler-continuation-2026-12-19.md) 与已推送提交 [ee9d330](https://github.com/chenzihuan67/cognitive-os/commit/ee9d33040174fa53d091059c425b3cb01c4aef11)。W1 GitHub Actions [Production foundation](https://github.com/chenzihuan67/cognitive-os/actions/runs/50330195473) 与 [Butler isolated integration](https://github.com/chenzihuan67/cognitive-os/actions/runs/50330195500) 均 completed/success；Windows 与 Linux Butler 专项各 39 项实际通过，含 MCP client、smoke、Vault 浏览器流程。W1 Linux production log 为 234 项，其中 3 项依环境跳过，不能视为全部实际通过。

## 实现边界

- 原 instance_archive 只核查特定通用数据库，未对 Studio/Butler 任务语义作独立核验。新增独立只读检查器，不改变普通备份或还原行为。
- 携带原始 marker 的冷归档在源实例离线后仍能检查 SHA-256、SQLite 完整性、schema、身份、项目范围、固定输入与请求/审批绑定、合成报告结果。核对前后归档文件清单一致，不写归档、不激活。
- 结果按证据覆盖分级，保留未决请求、运行、未知、失败、撤销、待审和旧版验收的区别。无效 Studio 数据库、缺失项目任务、错误 marker、审批绑定或输出语义即使重新计算归档摘要也不能通过。
- 顺带堵住 Studio spec 被加入重复 JSON 字段且重算内部摘要时的验证缺口：固定合成执行要求原始 spec 与 canonical 内容完全一致，批准的参数同样要求规范编码和合法会话字段。
- 选择拒绝不符合单一、开放 Synthetic 项目及当前 schema 的归档，不自动迁移未知 schema。只验证报表覆盖和明确声明的结构；resource、health、lessons、其他数据库的深层语义尚未认证。不能把读取历史证据当作恢复运行时、授予批准或确认真实外部效果。

## 验收

本地 Linux / Python 3.12.16 与 3.13 使用完整 unittest 回归；详见本轮测试结果。原有测试保留。新增 11 项冷归档测试及 1 项重复登记/摘要篡改测试。通过测试只证明合成闭环及明确声明的边界，不证明用户实际机器可运行、真实数据迁移、GPU、Windows ACL、真实 agent 或外部模型。

| 环境/套件 | 总数 | 通过 | 跳过 | 失败 |
|---|---:|---:|---:|---:|
| Python 3.12 完整回归 | 246 | 245 | 1 | 0 |
| Python 3.13 完整回归 | 246 | 244 | 2 | 0 |
| Python 3.12 Butler 专项 | 51 | 51 | 0 | 0 |
| 冷归档专项（包含于上行） | 11 | 11 | 0 | 0 |

Python 3.12 跳过 Windows 控制台集成；Python 3.13 另因该解释器环境无 MCP SDK 跳过 MCP 测试。逐项比较原 217 项测试身份，保留 217 项，新增 29 项。独立 smoke 合成报表 SHA-256 `38291a495c4273c4bcb5d29c03ae100a5e5629b5126b47c44d2a2ab22661f4b4`，restart_verified=true、inference=false。本地 Chromium 缺二进制未完成实际浏览器验收；W1 的远端结果另见上方；W2 以此提交下的 CI 结果为准。
