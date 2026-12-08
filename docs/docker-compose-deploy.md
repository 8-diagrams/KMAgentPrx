# 使用 Docker Compose 部署 KMAgentPrx

## 云主机准备

云主机需要安装 Docker Engine、Docker Compose v2，并允许部署用户通过 SSH 登录。推荐让服务只监听 `127.0.0.1`，再由 Nginx、Caddy 或云负载均衡提供 HTTPS；只有确认要直接暴露端口时才把 `KMA_BIND_ADDRESS` 改为 `0.0.0.0`。

以下示例使用：

- 部署目录：`/opt/KMAgentPrx`
- 上传目录：`/tmp`
- SSH 目标：`deploy@example.com`

## 首次完整部署

在开发机打完整包并上传：

```bash
chmod +x pack_full.sh pack_commit.sh
UPLOAD_TARGET='deploy@example.com:/tmp/' ./pack_full.sh
```

脚本输出包名、SHA-256 和上传结果。完整包名类似：

```text
KMAgentPrx-full-20261208-120000.tgz
```

登录云主机并解压：

```bash
ssh deploy@example.com
sudo mkdir -p /opt
sudo tar -xzf /tmp/KMAgentPrx-full-20261208-120000.tgz -C /opt
sudo chown -R "$USER":"$USER" /opt/KMAgentPrx
cd /opt/KMAgentPrx
cp .env.example .env
chmod 600 .env
```

编辑 `.env`，至少修改：

```dotenv
BYTEPLUS_BASE_URL=https://ark.ap-southeast.bytepluses.com/api/v3
BYTEPLUS_API_KEY=真实的BytePlus ModelArk Key
ADMIN_TOKEN=高强度随机Token
KMA_BIND_ADDRESS=127.0.0.1
KMA_HOST_PORT=8000
LOG_DIR=./data/logs
LOG_LEVEL=INFO
LOG_ROTATION=100 MB
```

Knowledge Video 是 BytePlus allowlist 能力，示例端点是 `ap-southeast`；如果 account team 为项目分配了其他区域端点，应以分配结果为准。

`.env` 只在云主机生成。打包脚本和 Docker build context 都明确排除 `.env`、`.env.*`，只允许 `.env.example`。

构建并启动：

```bash
docker compose config --quiet
docker compose build --pull
docker compose up -d
docker compose ps
curl -fsS http://127.0.0.1:8000/health
```

SQLite 位于 Compose 命名卷 `kmagentprx_agent-data`，重新构建镜像或替换源码目录不会删除数据。Loguru JSONL 日志位于同一命名卷的 `/app/data/logs`，轮转压缩但不自动删除，因此需要监控卷容量。`docker compose down -v` 会同时删除 SQLite 和持久化日志。

部署成功后，根路径会跳转到内置 Agent 客户端：

```text
https://你的域名/client
```

在页面填写管理台生成的 `ak_...` 下游 Key 即可使用。管理后台位于 `/admin`，OpenAPI 文档位于 `/docs`。

也可以下载或单独复制 `app/static/client.html` 后直接双击打开。文件模式下默认连接 `http://127.0.0.1:8000`，可在“高级设置”修改为云端 API 地址。服务端通过 `CORS_ALLOWED_ORIGINS=null` 允许 `file://` 页面；如从另一个网站托管客户端，应把该网站的完整 HTTPS Origin 加入此配置。

## 完整包更新

在开发机重新打包上传。云主机上先保留旧目录和正式 `.env`，再切换源码：

```bash
cd /opt/KMAgentPrx
docker compose down
cd /opt
archive=/tmp/KMAgentPrx-full-20261208-120000.tgz
backup="KMAgentPrx.backup.$(date +%Y%m%d-%H%M%S)"
sudo mv KMAgentPrx "$backup"
sudo tar -xzf "$archive" -C /opt
sudo cp "$backup/.env" KMAgentPrx/.env
sudo chown -R "$USER":"$USER" KMAgentPrx
cd KMAgentPrx
docker compose config --quiet
docker compose up -d --build
```

把 `archive` 替换为实际上传的文件名。Compose 项目名固定为 `kmagentprx`，因此新目录会继续使用原有命名卷。

## 按 Commit 增量更新

`pack_commit.sh` 只读取某个 Git commit，不包含未提交修改。仓库需要先创建 commit：

```bash
git add .
git commit -m 'deploy update'
UPLOAD_TARGET='deploy@example.com:/tmp/' ./pack_commit.sh HEAD
```

云主机先查看包内容，再覆盖到部署目录：

```bash
archive=/tmp/KMAgentPrx-commit-abc123-20261208-120000.tgz
tar -tzf "$archive"
sudo tar -xzf "$archive" -C /opt
cd /opt/KMAgentPrx
cat .kmagentprx-package/deleted-files.txt
docker compose up -d --build
```

增量包不会自动删除云端文件。`deleted-files.txt` 仅记录该 commit 删除的路径，确认后再手工处理，避免部署脚本误删数据或正式 `.env`。

## 常用运维命令

```bash
docker compose logs -f --tail=200 agent-proxy
docker compose exec agent-proxy ls -lh /app/data/logs
docker compose exec -T agent-proxy python -m app.tools.export_sessions --include-tasks > sessions.jsonl
docker compose restart agent-proxy
docker compose exec agent-proxy python -c 'import urllib.request; print(urllib.request.urlopen("http://127.0.0.1:8000/health").read().decode())'
docker compose down
```

不要使用 `docker compose down -v`，除非明确要删除 SQLite 数据卷。
