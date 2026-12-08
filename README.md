# 杆幕 · 露天画屏轻布拉绳弧垂复描

黎桥舞台绘景组的四名道具人员用缩比画屏做离线挂布模拟。实训台的扣点一移，原来写在工单上的描线就可能与新杆位错配；按旧趋势试选的轻布也没有统一比较口径。本后端保留杆位、描线、弧垂预测和复描签审链。模拟数据与阈值服务示范台。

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

## 拟合口径

将杆位距离、布重分别作为两条单调非减特征训练直方图梯度提升，固定随机种子 623。入参限在训练包络，持久化报告同时保留当前布重及上下 20 g 的邻近试算。移动任一扣点会生成独立杆位与描线外键，旧编号不能用于新版复描。通过的三处读数须满足同段阈值及两侧差不大于 7 mm。
