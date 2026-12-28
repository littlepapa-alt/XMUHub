# GitHub 资料收件与网站发布

资料发布采用两步确认。资料先进入私有 GitHub Releases，校验无误后，再由本机把字节直传网站的 COS。网站服务器只处理分类元数据、签名上传地址和校验结果。

## 仓库

当前收件仓库是 [XMUHub-materials-inbox](https://github.com/littlepapa-alt/XMUHub-materials-inbox)。它是私有仓库，资料文件放在 Releases 资产中。每个批次使用一个独立 tag，例如 `materials-2026-12-28`。

合作者只需要对这个私有仓库有合适的 GitHub 权限。不要共享个人 Token，也不要把 Token 写进仓库或清单。

## 批次流程

先生成清单。清单包含每个文件的相对路径、大小、SHA-256、资料类型和网站上传状态。

```bash
python3 scripts/github_materials.py manifest \
  "/path/to/按学期课程整理" \
  --output "/path/to/materials-2026-12-28.json" \
  --batch materials-2026-12-28
```

把批次上传到 GitHub Releases。

```bash
python3 scripts/github_materials.py release-push \
  --repo littlepapa-alt/XMUHub-materials-inbox \
  --tag materials-2026-12-28 \
  --manifest "/path/to/materials-2026-12-28.json"
```

合作者可以在同一个 Release 中补充资料。协作批次完成后，在本机拉取并验证。

```bash
python3 scripts/github_materials.py release-pull \
  --repo littlepapa-alt/XMUHub-materials-inbox \
  --tag materials-2026-12-28 \
  --output "/path/to/incoming/materials-2026-12-28"
```

## 网站上传

网站上传需要一个网站脚本令牌。令牌放在本机 `.secrets/upload.env` 或环境变量 `XMUHUB_SCRIPT_TOKEN` 中。资料字节从本机直接发送到网站返回的 COS 签名地址，脚本不会把文件读进网站服务器。

先准备课程节点映射。文件放在清单旁边的 `node-map.json`，例如下面这样。

```json
{
  "模拟电子技术": 123,
  "结晶学": 456
}
```

先做预览检查。

```bash
python3 scripts/github_materials.py site-upload \
  --base https://你的站点域名 \
  --manifest "/path/to/incoming/materials-2026-12-28/materials-2026-12-28.json" \
  --node-map "/path/to/node-map.json" \
  --dry-run
```

确认分类后去掉 `--dry-run`。脚本会保存 `site_upload_id` 和 `site_resource_id`，中断后可以根据清单继续处理。默认创建资料后进入网站审核流程。只有明确需要时才使用 `--approve`。

## 从 GitHub 重新恢复

只要 Release 和清单还在，就可以在任何一台已授权的电脑重新执行 `release-pull`。脚本会逐个校验大小和 SHA-256，然后再进入网站上传步骤。

## 当前边界

- GitHub Releases 是资料的协作收件和异地存档。
- COS 是当前网站的主存储。
- 数据库和审核状态仍由网站备份机制单独保存。
- 资料文件不通过网站服务器中转、缓存或落盘。
