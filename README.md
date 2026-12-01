# 体育赛事编排调度服务

赛程主管、裁判组和代表队通过调度服务管理比赛项目、场次编排、成绩录入和排名计算，确保每个赛项的赛程不冲突、成绩可溯源。

运行 `make setup` 安装依赖，`make run` 启动服务。OpenAPI 规范位于 `/openapi.json`，交互式接口文档位于 `/docs`。运行 `make test` 检查服务契约。

```sh
curl http://127.0.0.1:8000/api/health
curl -X POST http://127.0.0.1:8000/api/dispatch/jobs -H 'Content-Type: application/json' -d '{"reference":"RADIO-017","message":"发送排期"}'
curl -X POST http://127.0.0.1:8000/api/dispatch/claim -H 'Content-Type: application/json' -d '{"worker":"node-01"}'
curl http://127.0.0.1:8000/api/dispatch/jobs
```

用领取响应中的 `id` 与 `token` 向 `POST /api/dispatch/jobs/{id}/ack` 发送完成回执。租约有效期为 60 秒。重复投递相同编号及内容会返回原记录，编号冲突或租约失效返回 HTTP 409。数据保存在 `backend/runtime/`。`POST /api/intake/{模块}` 按各模块的字段契约登记资料。

## 短跑风速与纪录资格

短跑成绩是否能参与纪录核定，由独立的纪录资格规则判定，与名次计算解耦：

- `wind_rule`（风速规则）：版本化维护顺风风速上限，取最新一条「已确认」规则，无规则时回退默认上限 2.0 m/s；午间补报可登记并确认 1.8 m/s 的新版本。
- `wind_receipt`（风速回执）：登记可归到**同一场次和同一次成绩**的风速测量回执，区分「正式/后补」；只有已确认回执才作为正式回执参与核定，草稿或待确认回执仍属补件。
- 纪录资格（`record_eligibility`）：风速小于或等于当次适用上限（**含等号**）即具备纪录资格；超过上限只取消纪录资格，名次与普通名次奖不受影响；回执缺失时不否决，保留补件。
- `award`（奖项设置）：「确认奖项」时纪录奖必须通过资格核定——通过则颁发并快照定案时的风速与适用上限（后续规则调整不追溯，可凭快照还原）；超上限则退回；缺回执则保留下一步补件。名次奖不设风速门槛，照常颁发。

