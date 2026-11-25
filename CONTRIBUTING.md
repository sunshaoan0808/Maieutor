# Contributing to Maieutor / 贡献指南

欢迎提交 Bug 报告、文档改进和 Pull Request。开始前请阅读 [README.md](README.md) 的开发、测试与部署说明。PR 应说明变更动机、关联问题以及测试方法；功能修复请补充回归测试。不要提交密钥、真实用户数据或服务器配置。

## 贡献与授权

提交贡献即表示你同意以本项目的 MIT 许可证授权你的贡献。

By submitting a contribution, you agree to license your contribution under this project's MIT License.


## Python dependencies / 依赖锁更新

项目支持 Python 3.11 / 3.12（后端 Docker/CI 采用 3.11）。`backend/requirements.txt` 与 `backend/requirements-dev.txt` 仅用于声明直接依赖和最低版本；安装、部署、CI 使用含传递依赖版本和下载哈希的 `requirements.lock` / `requirements-dev.lock`。

更改依赖后，在 backend/ 下安装 uv 并重新生成两份锁文件：

~~~bash
python -m pip install 'uv>=0.8,<1'
uv pip compile requirements.txt --python-version 3.11 --python-platform linux --generate-hashes -o requirements.lock
uv pip compile requirements-dev.txt --python-version 3.11 --python-platform linux --generate-hashes -o requirements-dev.lock
python -m pip install --dry-run --require-hashes -r requirements-dev.lock
~~~

必须验证 Python 3.11 和 3.12 的兼容性并运行后端测试；依赖源码和两份锁文件必须一起提交。锁文件中的 sha256 hash 不得人工修改。CI、Docker 都应执行 `pip install --require-hashes -r ...`，禁止使用未锁定的依赖重新部署。前端继续使用 `npm ci` 与 `package-lock.json`。
