# 色卡索引与后台重建

样杯增多后，同釉系查询不再逐只全量比色。`domain/index.py` 在 SQLite 内维护按
`(釉系, 色卡版次, 杯号)` 收录的派生索引 `glaze_index_entries`，以及每个色卡代次的
构建台账 `glaze_index_builds`（状态、杯号游标、已收录数、批次大小、时间戳）。

## 等价性

索引只做**收窄**，不改变判定：查询先按当前色卡版次、表面亮度和空位公差取包围盒
（任一 Lab 轴差都不超过 `delta_limit`、高度差不超过 `height_limit`，并留
`1e-6` 浮点余量），包围盒是合格杯的必要条件，必为超集；随后对命中的实物杯仍调用
同一个 `matching.explain` 做 ΔE76、高度、釉系、版次、 Finish、库存状态与现行暂占
的完整判定和同一套排序截断。因此索引路径的候选与逐只扫描 `spare_cups` 完全一致
（`search_mode` 分别为 `index` 与 `stock`）。

## 切换时机

- 没有当前色卡的 `ready` 代次时，`match.rank` 走库存逐只路径，行为与旧版一致。
- `stock.chart` 写入新版色卡后，同一事务为新 `(family, revision)` 建立 `building`
  代次，并把该釉系所有在途的旧代次置为 `superseded`。
- 后台 worker（`app monitor worker` → `domain.commands.worker_once`）每拍调用
  `index.worker_tick`，推进一个批次：按杯号 `code > cursor` 分页收录，每批提交游标与
  `INSERT ... ON CONFLICT DO UPDATE` 的索引行。
- 游标扫完后执行一次全量对账（`reconcile`），收齐重建期间柜台的登记与复测；只有
  该代次版次仍是釉系当前色卡时才置 `ready` 并对外切换。若完成时已有更新色卡，代次
  置 `superseded`，**前一版绝不上线**。
- `stock.add` 与 `stock.recheck` 在各自事务内写穿索引（`index.record_cup`），所以
  重建经过游标之后才发生的新增/复测也不会漏。

## 中断与重试

批次以杯号游标为恢复点，每个批次在独立事务内提交（worker 每拍一个事务）。进程中断
后重试从 `cursor_cup` 之后继续；索引主键为 `(family, revision, cup)` 且写入为
upsert，重复重试不会产生重复收录。已 `ready` 的代次再次重建只做幂等对账。

到期暂占由 `holds.expire`（worker 每拍、`match.rank` 与 `hold.reserve` 入口也会
清扫）置为 `expired`，合格杯立即回到候选；`hold.sweep`（别名 `hold.expire`）可显式
清扫并返回释放的杯号。

## 命令

| 命令 | 角色 | 说明 |
|---|---|---|
| `index.status`（别名 `index.view`） | 全部角色 | 按釉系返回当前版次、`mode`（`stock`/`index`）、代次状态、游标、收录数与全部历史代次；不带 `family` 返回所有釉系 |
| `index.rebuild`（别名 `index.build`） | admin/operator | 重建指定釉系当前色卡（或指定 `revision`）；支持 `batch_size`、`max_batches` 分批推进，默认一直跑到 `ready` |
| `hold.sweep`（别名 `hold.expire`） | admin/operator | 立即释放全部到期暂占 |

本地示例：

```bash
python3 -m app call index.status --body '{"family":"GLAZE-PALE"}'
python3 -m app call index.rebuild --role operator \
  --body '{"family":"GLAZE-PALE","batch_size":50,"max_batches":1}'
```

HTTP 侧同样经 `POST /commands/index.status` 与 `POST /commands/index.rebuild`
调用，权限与 `docs/roles.md` 一致。
