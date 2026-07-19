# 光阴 · 我的人生（time-blog）

按时间线记录生命中的每件事——图文、视频、地理位置都能按年归档的个人时间线博客。
单文件 Flask 应用 + SQLite，零外部数据库依赖，开箱即部署。

- **后端**：Flask 3.x，单文件 `app.py`（约 400 行）
- **存储**：SQLite（`blog.db`，首次启动自动建表）
- **媒体**：本地文件存储到 `static/uploads/`，单文件上限 100 MB
- **认证**：Session + `werkzeug` scrypt 密码哈希，渐进式兼容旧 SHA-256 哈希
- **运行**：systemd 守护，监听 `0.0.0.0:5000`

## 功能概览

| 路由 | 说明 | 权限 |
|---|---|---|
| `/` | 首页时间线（按年分组） | 公开 |
| `/blog` | 全部文章索引，支持按年/标签过滤 | 公开 |
| `/entry/<id>` | 文章详情 | 公开 |
| `/login` `/logout` | 登录 / 登出 | 公开 |
| `/admin` | 后台仪表盘 | 登录 |
| `/admin/new` `/admin/edit/<id>` `/admin/delete/<id>` | 文章增删改 | 登录 |
| `/admin/upload` `/admin/media` | 媒体上传与管理 | 登录 |
| `/admin/settings` | 站点标题/副标题/备案等设置 | 登录 |
| `/admin/users` 及其子路由 | 用户管理（新增 / 改密 / 改角色 / 删除） | **仅 admin 角色** |

## 部署

### 1. 环境要求

- Python 3.10+（开发机用 3.13.5）
-Linux / 任何能跑 systemd 的系统

### 2. 克隆并安装依赖

```bash
git clone https://github.com/jeffreyrobeson/time-blog.git
cd time-blog
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
```

`requirements.txt` 只有三项：

```
Flask==3.1.1
python-dotenv==1.1.0
Werkzeug==3.1.3
```

### 3. 配置 `.env`（必需）

在项目根目录创建 `.env`：

```env
SECRET_KEY=<一串足够长的随机字符串>
```

> **`SECRET_KEY` 是唯一会被代码读取的环境变量，必须配置**。读取不到，应用启动时会直接 `RuntimeError` 拒绝运行（避免回退到随机值导致重启后所有 session 失效）。
>
> 生成建议：`python3 -c "import secrets; print(secrets.token_hex(32))"`

> ⚠️ 历史上 `.env` 还曾包含 `ADMIN_USER` / `ADMIN_PASS_HASH`，**当前代码并不读取它们**（见下文「创建首位 admin」一节）。留着不影响运行，但建议清掉以免误解。

### 4. 创建首位 admin 账号

**首次部署是空库，没有任何默认账号可登录**——必须手动建第一个 admin。
项目自带的 `init_admin.py` 脚本会走与登录一致的 `werkzeug` scrypt 哈希，且**只在空库时运行**（避免误建重复 admin）。

> 前置条件：`init_db()` 启动时才建 `users` 表。请**先跑一次应用**（哪怕立即 Ctrl+C）让表生成，再执行下面的脚本。
> 后续新增 / 改密 / 改角色请直接在后台 `/admin/users` 操作，不再用本脚本。

交互式（会提示输入用户名和密码，密码不进 shell 历史）：

```bash
./venv/bin/python3 init_admin.py
```

或一行传参：

```bash
./venv/bin/python3 init_admin.py admin 你的强密码
```

### 5. 用 systemd 守护运行

新建 `/etc/systemd/system/time-blog.service`：

```ini
[Unit]
Description=Time Blog - Timeline Life Story
After=network.target

[Service]
Type=simple
WorkingDirectory=/root/time-blog
ExecStart=/root/time-blog/venv/bin/python3 app.py
Restart=always
RestartSec=5
EnvironmentFile=/root/time-blog/.env

[Install]
WantedBy=multi-user.target
```

启动并设为开机自启：

```bash
systemctl daemon-reload
systemctl enable --now time-blog.service
systemctl status time-blog.service
```

启动后访问 `http://<服务器IP>:5000/`。

### 6. （建议）反向代理 + HTTPS

`app.py` 直接用 Flask 内置开发服务器监听 `0.0.0.0:5000`，**不适合直接裸露到公网**。
建议前置 Nginx 做 HTTPS 终止 + 限速 + 大文件转发：

```nginx
server {
    listen 443 ssl http2;
    server_name your-domain;

    client_max_body_size 100m;          # 与 app 的 MAX_CONTENT_LENGTH 一致

    location / {
        proxy_pass http://127.0.0.1:5000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

## 数据与备份

需要备份的内容：

| 路径 | 内容 | 说明 |
|---|---|---|
| `blog.db` | 全部文章 / 用户 / 设置 / 媒体元数据 | 含密码哈希，**不要提交到 git** |
| `static/uploads/` | 用户上传的图片 / 视频 | 用户数据，按需备份 |
| `.env` | `SECRET_KEY` | 泄露会导致 session 可被伪造，**不要提交到 git** |

`.gitignore` 已默认排除上面三者及 `venv/`、`__pycache__/`。仓库里只存代码。

## 安全说明

- 密码使用 `werkzeug.security` 的 scrypt 哈希存储；登录时若检测到旧的无盐 SHA-256 哈希会**自动就地升级**到 scrypt（用户无感）。
- 用户管理路由受 `admin_required` 装饰器保护，普通 `editor` 角色无法越权管理用户。
- 删除用户有双重保护：禁止删除当前登录的自己 + 禁止删除最后一位 admin（避免无人可管）。
- 单文件上传上限 100 MB（`MAX_CONTENT_LENGTH`）。

## 项目结构

```
time-blog/
├── app.py              # 全部后端逻辑(路由 + DB + 认证)
├── requirements.txt
├── .env                # 本地配置,不入 git
├── blog.db             # SQLite,自动生成,不入 git
├── static/uploads/     # 上传媒体,不入 git
└── templates/
    ├── index.html       blog.html   detail.html
    └── admin/          dashboard edit login media settings users edit_user
```

## 许可

私人项目，未设开源许可。
