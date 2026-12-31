# <batch>-<n> <任务名>

## 目标
（一句话可验证的结果）

## 上下文与证据
（相关文件/接口/竞品参数/报错；给出绝对或仓库相对路径）

## 文件白名单（只准改这些）
- `path/one.tsx`
- `path/one.test.tsx`
（需要改白名单外的文件：停下，报告，不要改）

## 契约
（接口路径/方法/请求响应字段、组件导出签名、路由路径、样式 token、状态与文案）

## 禁止
- 禁止任何 git 命令（add/commit/push/checkout/reset 都不行）
- 禁止打印或写入 token / API key / 连接串
- 禁止删库、写生产数据库、跑迁移到生产
- 禁止修改白名单以外的文件
- 禁止改测试去迁就实现（测试只能按契约补断言）

## 验收（自己必须真实跑，贴尾部输出）
```bash
cd /root/Maieutor/frontend && npx tsc --noEmit
npx eslint <paths>
npx vitest run <tests>
cd /root/Maieutor/backend && /root/.venvs/maieutor-m1/bin/python -m pytest tests/<file> -q
```

## 输出格式
- 改动文件列表（新增/修改）
- 导出签名 / 接口契约实际落地值
- 质量门命令与真实尾部输出
- 未做/不确定/被阻塞项（直说）
