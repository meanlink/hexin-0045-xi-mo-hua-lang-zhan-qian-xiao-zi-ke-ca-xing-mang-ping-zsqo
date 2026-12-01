# 惜墨 · 画廊展签消字可擦性盲评

南格式画廊的三名寄存台成员回收临展展签。原来每位评委各写一张 1–4 档记号，同一块牌可能总被熟悉材质的两个工位评过。直接平均会把评委宽严当成牌面差异，也缺少从样条到柜位的记录。本服务登记回收牌、盲评擦拭样条和评委覆盖，校正评分后管理入柜及下场展览配发。数据和评委工位是合成示例。

```sh
cp .env.example .env
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:18474/health
docker compose exec -T backend python -m scripts.seed_demo
```

网关、API、数据库端口为 18474、19474、17974。接口契约在 `/openapi.json`。网关、FastAPI、worker、PostgreSQL 和 Redis 各有探活。端口、数据库密码、JWT 和 seed 开关在 `.env` 配置。

| 角色 | 密码 | 工作 |
|---|---|---|
| operator | `operator-hexin-demo` | 开回收单、录盲评、请求评分、配发 |
| admin | `admin-hexin-demo` | 确认可复用牌面并入柜 |
| viewer | `viewer-hexin-demo` | 查看牌面、评分和柜位 |

## 回收流程

1. 08:30，开 `GALLERY-045` 回收 `FACE-LAM-07`，准备三条粉笔擦拭样条。
2. 08:45，两个工位各标三条 4 档。第三个工位曝光为零，工单保留“重评”状态。
3. 09:00，第三个工位补录三条。后台学习材料、擦拭介质及次数和评委宽严因素。
4. 09:05，每条样条的中性评委评分达到 3 档以上的概率均超过 65%，牌面可复用。
5. 09:12，管理员确认复用，放入 `CAB-07`。
6. 14:30，操作员把展签配发给 `SHOW-WEST-03`，柜位立即可重用。

累积有序逻辑模型从 216 个固定种子的有序标签拟合有顺序的三个分隔点、材料与工位系数。样条潜在质量通过工位偏置和当前标号的惩罚似然解得，输出取中性评委的高档概率。每条至少两位评委、每个工位有结果、最高最低工位样本差不超过 1，才进入拟合。`/wipe-cases` 管理样条和工作流，`/faces`、`/panel`、`/cabinet` 提供档案。四组 SQL 分别定义牌面、盲评、拟合、柜位；本地可用 `backend/requirements.txt` 与 `uvicorn main:app`、`python -m core.queue_worker`。许可证见 `LICENSE`。
