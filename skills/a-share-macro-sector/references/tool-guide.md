# 离线研究工具

两个命令分别核对研究时点与持仓权重，使用 Python 3.9 或更高版本的标准库。输入是一份 UTF-8 JSON，但事实、来源、业务分类仍需研究者核实。保存文件时可将虚构示例复制到自己的研究目录；工具只读输入，结果写入标准输出。在任意目录均可运行：

```sh
skill_dir="${CODEX_HOME:-$HOME/.codex}/skills/a-share-macro-sector"
python3 "$skill_dir/scripts/research_tools.py" evidence "$skill_dir/assets/tool-examples/evidence.json"
python3 "$skill_dir/scripts/research_tools.py" evidence "$skill_dir/assets/tool-examples/evidence-close.json"
python3 "$skill_dir/scripts/research_tools.py" exposure "$skill_dir/assets/tool-examples/exposure.json"
```

若使用仓库副本，将 `skill_dir` 设为仓库中 `skills/a-share-macro-sector` 的绝对路径。缺字段、日期无效、分母错误、键或证券重复等会在标准错误流给出原因并返回退出码 2；资料尚未公开是正常研究结果，返回 0。结果不包含买卖信号。

## evidence：用截止日当时能取得的版本

输入 `as_of` 和 `items`。日期用 `YYYY-MM-DD`。只给 `as_of` 表示**北京时间当日结束**。开盘、盘中和收盘回放应另加 `as_of_at`，例如 `2025-07-01T15:00:00+08:00`；工具按含端点的精确时刻比较。两种命令均可给 `published_at`；如有持仓分类依据还可给 `basis_known_at`。时间戳须带明确 UTC 偏移或 `Z`，北京时间日期须与对应日期字段一致。美东原文的夏令时使用 -04:00，冬令时使用 -05:00，应依真实原始记录填写。缺少精确时刻时留空（省略字段），不要补造午夜或收盘时刻。

| 每条字段 | 含义 |
|---|---|
| `id`、`series` | 唯一证据编号；`series` 标识相同对象、单位、统计口径和发布方。不同机构的预测分别建系列。 |
| `kind`、`reference_on` | `observation` 对应实际观测的期末/发生日；`announcement` 对应文件或决定日期；`forecast` 对应预测目标期末，可以晚于截止日。 |
| `published_on`、可选 `published_at` | 这个特定版本首次公开的北京时间日期及带时区时刻。后来的修订是另一条记录，沿用同一系列、种类和所属日。 |
| `source`、`value` | 发布方和可查原文链接或档案标识；完整文本值，包括单位、初值或修订版本等。缺版本不能用最新值补历史。 |
| `effective_on` | 已确定生效日的公告可填。草案有建议日期时写在 `value` 并注明草案。字段仅供日期比较。 |

每个 `(series, kind, reference_on)` 选截至研究时点能确认已公开的最后一个版本。同日多版本若都有具体发布时间，按真实先后取舍。无法确定两个已公开版本的先后时，工具报错。在精确截止模式下，当天只有日期的记录先列入 `time_unknown_ids`，保留上一个已确认可用版本。不同政策条款、提案阶段与正式规则应有可区分的系列或事件标识；工具不自动判断法律状态、撤销或跨系列替代。`effective_date_relation` 比较生效日期，不能推导当天某分钟的法律效力。

输出 `eligible` 保留可用记录及种类。归档区仅列出 `superseded_ids`（已可知、被当时更新版本取代）和 `not_yet_public_ids`（当时不可用），不输出被排除行的数值。向当时的模拟研究者只提供 `eligible`，编号请使用无语义编号。示例中 E02 取代 E01，E03 到七月才可见；E04 在六月可知但生效日尚未来临，E05 是三季度预测。

收盘样例 `evidence-close.json` 中，T01 在美东 6 月 30 日 21:00（UTC−4）公布，对应北京 7 月 1 日 09:00；T04 在 UTC 07:00 准时公布，两项都可用于北京 15:00 截止的分析。T02 在 15:01 公布，归入未来。T03 只有北京当日日期，归入时间未知。这里检验可获知性；当刻可知不代表可以用当刻收盘价成交。

## exposure：按单只ETF的基金净资产归集

输入 `fund`、`thesis`、`source`、`as_of`、`holdings_on`、`published_on`、`denominator`、`positions`。只处理一份同日的、可加总的非杠杆多头持仓快照，其中 `denominator` 固定为 `fund_nav`。出具日、查询日、指数调整日都不能代替确认可公开取得的基金持仓披露日。只有指数权重或股票仓位内占比时，另行说明其分母和用途，不与基金净资产混算。

每个持仓填 `id`、`weight_pct`、`bucket`、`basis`；可归类项还要填 `basis_known_on`（分类依据首次公开日）。权重是正数百分数，如 `6.25` 表示 6.25%，允许最多四位小数。按证券代码和交易所去重，现金若明确披露可合并一条。每个持仓只计一次，对同一假设作一次分类；同一只基金的其他投资假设另运行一遍。

| bucket | 跟当前假设的关系 |
|---|---|
| `direct` / `headwind` | 根据当时证据可辨认的直接受益方 / 承压方。 |
| `indirect` | 经客户投资、订单或其他中介传递，受益仍有附加条件。 |
| `mixed` | 多业务或方向相反，整家公司持仓不能归给单一环节。 |
| `other` / `unknown` / `cash` | 有据判断无直接相关性 / 证据不足 / 明确披露的现金。 |

持仓报告在研究日之后才公开，返回 `status: not_yet_public`，不给出敞口。持仓已公开而业务分类证据滞后时，该行转入 `unknown`，并记入 `late_basis_ids`。这只是披露日所覆盖的历史组合，不代表截止日实时持仓。若权重因杠杆、衍生品、净负债或取整超过100%，保留原文件并手工核查，不应强行归一化。

收盘研究中，给报告填写 `published_at`，给每行分类证据按需填写 `basis_known_at`。截至收盘当天只知道报告日期，返回 `status: publication_time_unknown`，不输出持仓。若报告在此前已公开、但某项归类证据是否在当日收盘前公开尚未确认，该证券权重留在已披露合计，方向记入 `unknown`，原因列入 `basis_time_unknown_ids`，不输出未确认的依据原文。若已知当日收盘后方才公布，分别归入 `not_yet_public` 或 `late_basis_ids`。

输出的 `bucket_pct` 是各类证券的净资产权重，不能等同于业务收入、利润敞口或ETF的预期收益。`positions` 列出当时可确认的逐项归类与理由，供回溯核对。输入覆盖率为 `disclosed_input_pct`，`unreported_to_input_pct` 是 100% 减输入权重；若只录入了前十大，未录入部分也在此。方向未能归类的合计 `unresolved_direction_pct = unreported_to_input_pct + mixed + unknown`，属汇总口径，不再与原栏相加。示例中输入覆盖55%，直接受益18.5%，未录入45%，混业12%，分类证据过晚3.5%，方向未能归类共60.5%。
