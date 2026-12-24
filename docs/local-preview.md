# 本地网站预览

## 使用入口

- 可修改版本使用 <http://127.0.0.1:8089/__local>。
- 原样对照版本使用 <http://127.0.0.1:8090/__local>。

两个入口都提供普通同学和本地管理员身份。账号密码仅保存在 `.secrets/local-preview/`，不需要使用线上账号。

本次环境建立于 2026 年 12 月 24 日。建立时，线上部署目录中的 273 个网页及静态资源文件已逐个比对，与当时本地 `web/` 和 `site/my-college/` 内容一致。此后上传页的界面调整只应用于可修改版，对照版保留原样。数据库取自本机已有的 `xmuhub-20261224-033001.tar.gz` 备份，保留了 351 份资料的元数据。备份之后发生的下载、注册和内容变化不会实时同步到本地。

## 隔离范围

- 准备环境时只读取线上网页文件和部署标记，没有部署、推送、修改服务器配置或重启线上服务。
- 原始数据库快照与线上网页副本保存在已被 Git 忽略的 `data/local-preview/`。
- 可修改版和对照版各有独立数据库，两个版本的浏览器会话 Cookie 也互相独立。
- 两个数据库副本中的原生产密码散列、会话、个人令牌及未完成上传记录已经清除。用户昵称等用于页面展示的元数据仍然保留，整个目录应继续保持私有。
- 后端通过环境变量白名单启动，不继承存储、邮件、生产管理员及脚本令牌配置。本地管理员名单单独放在 `.secrets/local-preview/admins.txt`。
- macOS sandbox 禁止后端连接外网，仅允许回环网络，已实测外连返回权限错误。
- 浏览器侧 CSP 限制资料请求只能访问当前本地站点。本地入口拦截真实资料上传、文件预览与下载、邮件验证及外部存储管理接口，且不转发资料字节。
- 对照版通过入口禁止内容写入。登录和会话过期清理等正常运行行为仍会改变它自己的本地数据库，因此保留的原始快照才是恢复来源。
- 线上服务保持运行。本地首页和表单保留原有文字，所以部分文案仍会提到上传或下载功能，实际请求会被本地入口阻止。

## 后续修改

可修改版读取当前工作区的 `web/` 和 `site/my-college/`。本站专用改动继续遵守 `AGENTS.md`，放在 `site/my-college/`。对照版使用单独保留的网页目录和本地编译程序副本，后续重新编译工作区不会替换它的程序。

静态文件由 Rust 服务在启动时读入内存。修改 HTML、CSS 或 JavaScript 后运行以下命令，然后刷新本地网页。

```sh
python3 data/local-preview/manage.py restart
```

Rust 代码修改后需要先编译，再重启本地环境。

```sh
cargo build -p xmuhub-server
python3 data/local-preview/manage.py restart
```

其他管理命令如下。

```sh
python3 data/local-preview/manage.py status
python3 data/local-preview/manage.py stop
python3 data/local-preview/manage.py start
```

管理进程以独立进程组运行，关闭命令执行窗口后仍可访问。电脑重启后需要再次启动。日志保存在 `data/local-preview/manager.log`、`working.log` 和 `baseline.log`。

当前本地工具、原始快照、数据库副本与运行记录均被已有的 `/data/` Git 忽略规则排除，没有修改生产程序来增加开发登录入口。浏览器需要通过 8089 或 8090 的入口访问，18089 和 18090 是内部后端端口。

## 检查

`cargo clippy --workspace --all-targets` 和 `cargo test --workspace` 应保持通过。

当前两个 Node 检查脚本通过 URL pathname 计算项目路径，对包含中文的路径没有解码。直接在当前目录执行会报找不到目录。本次使用临时 ASCII 软链接运行原检查脚本，没有更改检查规则。

```sh
CHECK_ROOT=$(mktemp -d /tmp/xmuhub-preview-check.XXXXXX)
ln -s "$PWD" "$CHECK_ROOT/repo"
node --preserve-symlinks-main "$CHECK_ROOT/repo/scripts/check-web.mjs"
node --preserve-symlinks-main "$CHECK_ROOT/repo/scripts/check-rules.mjs"
```

用户已授权将本次上传页调整推送到 GitHub 开发分支。此授权仅覆盖代码推送。线上部署和线上数据写入仍需用户另行明确授权，本地 UI 调整和页面测试可以继续进行。

## 已安装的界面技能

以下技能已审阅，并安装到本机 Codex 技能目录，下一轮对话可用。

- [Anthropic frontend-design](https://github.com/anthropics/skills/tree/719bc4d770751e89b8937629f83a2f87bcdef070/skills/frontend-design) 用于页面视觉层级、布局和交互设计。
- [Vercel web-design-guidelines](https://github.com/vercel-labs/agent-skills/tree/18e8440f8e9eebe072fe1617bf19af957e942a97/skills/web-design-guidelines) 用于表单、键盘操作、无障碍、移动端和性能审查。

技能按上述提交固定版本，安装内容已与审阅副本逐文件核对。Vercel 附带规范文件的 SHA-256 与其声明值一致。技能提供设计和审查参考，项目仍使用静态 HTML、CSS 和 ES module，不因此引入框架、构建步骤或运行时 CDN。
