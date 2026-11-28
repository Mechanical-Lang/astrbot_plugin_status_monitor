## 这个 PR 做了什么

<!-- 一句话说明。结构改动请单独提，并在 docs/DESIGN.md §11 记一行。 -->

## 影响面

- [ ] 插件行为（注入内容 / 白名单 / 页面）
- [ ] 采集端（C#，需重新编译）
- [ ] 仅文档
- [ ] 仅 CI / 仓库配置

## 自查

- [ ] `python tools/test_state_injection.py` 通过
- [ ] 本地 `python -m compileall .` 通过（CI 也会跑）
- [ ] 白名单判定仍在 `compose(consume=True)` 之前，且仍是精确匹配
- [ ] 没有新增真实 IP / QQ 号 / 绝对路径 / 密钥 / 日志里的个人信息
- [ ] 行为变化已写进 `CHANGELOG.md`
- [ ] 改了版本号的话，`metadata.yaml` 与 `core/constants.py` 的 `PLUGIN_VERSION` 一致（CI 会校验）
