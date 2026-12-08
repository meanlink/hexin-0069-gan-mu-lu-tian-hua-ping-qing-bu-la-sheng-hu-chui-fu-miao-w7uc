# 杆幕 · 露天画屏轻布拉绳弧垂复描

黎桥舞台绘景组的四名道具人员用缩比画屏做离线挂布模拟。实训台的扣点一移，原来写在工单上的描线就可能与新杆位错配；按旧趋势试选的轻布也没有统一比较口径。本后端保留杆位、描线、弧垂预测和复描签审链，并提供一班四十块画屏、十二块复描名额的风险排序、3 mm 批次均值约束、超限拒签与断点续跑回读。模拟数据与阈值服务示范台。

## 启动

```sh
cp .env.example .env
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
curl -fsS http://127.0.0.1:18498/health
curl -fsS http://127.0.0.1:18498/openapi.json
```

网关、FastAPI 和数据库端口 18498、19498、17998。环境文件管理端口、数据库口令、JWT 及 seed；独立 Worker 在 Redis 留心跳。backend/domain 保存业务，backend/migrations 保存模型结果和约束。宿主可配置 DATABASE_URL、REDIS_URL、JWT_SECRET、PROJECT_ID，在 backend 运行 uvicorn main:app 和 python -m core.queue_worker。重复 seed 保留已画基线和签收。许可见 LICENSE。

| 账号 | 演示密码 | 操作 |
|---|---|---|
| admin | admin-hexin-demo | 建画屏及最终独立签发 |
| operator | operator-hexin-demo | 排扣点、画基线、排预测和复描 |
| viewer | viewer-hexin-demo | 查同一排屏的杆位、估计与复描结果 |

用 POST /auth/login 获取 Bearer 凭证。角色处于 core/access.py 与迁移 001，杆位和基线版本约束处于 domain/layouts.py、domain/datums.py 与迁移 010，复查状态见 domain/rechecks.py 和迁移 030。

## 排屏剧本

1. 09:00 查 GET /spans/SPAN-C11 与 GET /fixture-history。模拟布带 115 g，弧垂阈值 24 mm，参考合成量测 231 条。
2. 09:10 POST /spans/SPAN-C11/pegs 提交 left_cm=10、right_cm=190，得到间距 180 cm。向 /baseline 提交 sketch_ref、left_mm、right_mm，模拟水平差超过 4 mm 会拒绝。
3. 09:20 POST /spans/SPAN-C11/forecast 启动梯度提升，通过 GET /jobs/{id} 查看实际布重及两侧试算。该组预测高于平整门槛。
4. 09:30 POST /spans/SPAN-C11/flatness 提交带同一 sketch_ref 的三点 quarter_mm、center_mm、three_quarter_mm。中心 37 mm 时交接被阻断。
5. 09:40 将扣点改到 45 和 145 cm。立刻排新模型或交旧图纸都不行。用新基线重画，重新跑预测和记录 11、15、12 mm。
6. 09:55 管理员 POST /spans/SPAN-C11/handoff 携带新 layout_id 签发。领幕人查 GET /spans/SPAN-C11，两版基线与两个实测状态并存。

## 一班四十块画屏复描排程剧本

示范班 `SHIFT-C40`（接口别名 `/screen-shifts/SHIFT-C40`、`/shift-batches/SHIFT-C40`、`/screen-batches/SHIFT-C40`、`/batches/SHIFT-C40`）固定排四十块画屏（`HP-2612-01`..`HP-2612-40`），每班只有十二块占用现场复描名额。其中 `HP-2612-07` 是 95 g 轻布、200 cm 长跨度画屏，当班预报 21.80 mm 比现场复核 26.40 mm 低 4.60 mm（超过 4 mm 单屏超限线），排序时被强制列为复描第 1 位；其余十一个名额按预报/复核差风险排序，剩下二十八块按当班 `FCST-V1` 预报签发。按该名单签发后，四十块的签发值与现场复核平均差约 0.99 mm（仅按预报签发的二十八块均值约 1.41 mm），满足批次平均差不超过 3 mm；四十块排序本身约 0.1 ms，远低于 8 秒上限。

1. 任意角色 `GET /shifts`（别名 `/screen-shifts`、`/shift-batches`、`/screen-batches`、`/batches`）列班次；`GET /shifts/current` 回读本班完整看板（四十块名册、复描名单、签发记录与指标）。
2. 操作员 `POST /shifts/SHIFT-C40/plan`（别名 `rank|sort|recheck-plan`，或任一前缀）执行四十块复描排序并落库：返回 `recheck_list`（按名次 1..12，含 `screen_code/position/gap_mm/over_limit`）、`recheck_order`、`metrics`（`mean_abs_diff_mm`、`within_mean_limit`、`sort_elapsed_ms`）与逐屏决策；`GET /shifts/SHIFT-C40/recheck-list`（别名 `/rechecks`、`/retrace-list`）单独回读本班复描名单。
3. 现场复描值可由操作员 `POST /shifts/SHIFT-C40/rechecks` 提交（单条 `{screen_code, recheck_mm}` 或批量 `{measurements:[{position|screen_code, recheck_mm}]}`）；示范数据已带全量复核真值，可直接进入排程。
4. 操作员 `POST /shifts/SHIFT-C40/schedule`（别名 `run|arrange|dispatch|execute|batch|resume`；签发段另有 `POST /shifts/{code}/issue|issuances|sign|handoff`）按名册顺序逐屏处理：入选十二块按复描值签发，其余按冻结的当班预报签发；超 4 mm 且无复描名额的画屏写 `blocked` 签发留痕、不产生签发音。每块屏一个独立提交检查点，`max_items` 可限制本次处理条数做分步排程。
5. 最后一块排到一半中断后，直接重跑同一 `schedule` 即可续跑：已有签发的屏逐块跳过，`shift_rechecks` 的 `(shift_id,screen_id)` 与 `(shift_id,position)` 唯一约束保证重跑不重复占名额（始终 12 条），`screen_issuances` 的 `(shift_id,screen_id)` 唯一约束保证不重复签发、不丢记录；响应 `processed_this_run/already_issued/completed/counts` 说明续跑进度。带 `Idempotency-Key`/`X-Idempotency-Key` 头或 `idempotency_key/run_key/order_no` 字段的整班重跑返回原回执并标 `replayed:true`（HTTP 200，首次入账 201）。
6. 已签发记录冻结当时的 `forecast_ref` 与 `forecast_mm_snapshot`；之后操作员 `POST /shifts/SHIFT-C40/forecast-versions`（别名 `forecast-version|forecasts`）发布 `FCST-V2` 等新版预报只更新在排名册与版本台账，旧签发记录仍保留旧版预报值，重跑不会改写。
7. `GET /shifts/SHIFT-C40/issuances`（别名 `/issuance-records|/records|/sign-records`）回读全部签发记录（含 `basis=forecast|recheck`、快照版本/数值、`signed_by/signed_at` 与 `blocked` 原因）；`GET /shifts/SHIFT-C40/metrics` 回读批次均值与 3 mm 判定。
8. 管理员 `POST /shifts/SHIFT-C40/close`（别名 `complete|finalize|sign-off`）在四十块全部有签发/拒签记录后封班并出最终指标；仍有未排屏时返回 409 并列出待排编号，需先续跑。建班 `POST /shifts`（管理员，别名 `/screen-shifts` 等）接受 `code/title/recheck_quota/mean_limit_mm/screen_limit_mm/is_current` 与 `screens:[{screen_code,fabric_g,span_cm,forecast_mm,recheck_mm?,...}]`（字段名兼容 `code/quota/forecast/recheck/actual_mm` 等写法），也可 `POST /shifts/{code}/screens` 批量补录。viewer 对所有写操作得到 403，未带令牌得到 401。

## 拟合口径

将杆位距离、布重分别作为两条单调非减特征训练直方图梯度提升，固定随机种子 623。入参限在训练包络，持久化报告同时保留当前布重及上下 20 g 的邻近试算。移动任一扣点会生成独立杆位与描线外键，旧编号不能用于新版复描。通过的三处读数须满足同段阈值及两侧差不大于 7 mm。
