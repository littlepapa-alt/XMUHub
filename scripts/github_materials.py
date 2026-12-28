#!/usr/bin/env python3
"""Keep material batches in GitHub Releases and upload verified files to XMUHub.

All material bytes are handled by this computer. GitHub and the site's signed
storage targets receive bytes directly. The XMUHub server is used for JSON
metadata, signed upload targets, and upload confirmation only.

Examples

  python scripts/github_materials.py manifest \
      /path/to/按学期课程整理 --output batch-manifest.json

  python scripts/github_materials.py release-push \
      --repo littlepapa-alt/XMUHub-materials-inbox \
      --tag materials-2026-12-28 --manifest batch-manifest.json

  python scripts/github_materials.py release-pull \
      --repo littlepapa-alt/XMUHub-materials-inbox \
      --tag materials-2026-12-28 --output ./incoming/materials-2026-12-28

  python scripts/github_materials.py site-upload \
      --base https://example.invalid --manifest batch-manifest.json \
      --node-map node-map.json --dry-run

The GitHub commands use the authenticated ``gh`` CLI. The site command reads
XMUHUB_SCRIPT_TOKEN from the environment or .secrets/upload.env and never
prints it.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Iterable


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPO = "littlepapa-alt/XMUHub-materials-inbox"
DEFAULT_PART_SIZE = 20 * 1024 * 1024
IGNORED_NAMES = {".DS_Store", "Thumbs.db"}

TYPE_MAP = {
    "往年试卷": ("往年试卷", "T1"),
    "答案与解析": ("答案", "T2"),
    "复习与习题": ("重点", "T3"),
    "课件": ("课件", "T5"),
    "实验资料": ("实验报告", "T6"),
    "工具": ("工具", "T9"),
}


class WorkflowError(RuntimeError):
    """A user-actionable workflow error."""


def read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def site_token() -> str:
    for key in ("XMUHUB_SCRIPT_TOKEN", "XMUHUB_TOKEN"):
        if os.environ.get(key):
            return os.environ[key]
    values = read_env_file(ROOT / ".secrets" / "upload.env")
    for key in ("XMUHUB_SCRIPT_TOKEN", "XMUHUB_TOKEN"):
        if values.get(key):
            return values[key]
    raise WorkflowError(
        "没有找到 XMUHUB_SCRIPT_TOKEN。请把网站脚本令牌放在环境变量或 .secrets/upload.env 中。"
    )


def safe_asset_name(name: str) -> str:
    """Make a unique, portable release asset name."""
    name = name.replace("\\", "/").strip("/")
    name = re.sub(r"[^0-9A-Za-z._()\[\]{}\-\u3400-\u9fff]+", "_", name)
    return name or "material.bin"


def sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def iter_material_files(root: Path) -> Iterable[Path]:
    if not root.is_dir():
        raise WorkflowError(f"资料目录不存在：{root}")
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.name in IGNORED_NAMES:
            continue
        if any(part.startswith(".") for part in path.relative_to(root).parts):
            continue
        yield path


def infer_metadata(relative: Path) -> dict[str, Any]:
    parts = relative.parts
    category = parts[-2] if len(parts) >= 2 else ""
    course = parts[-3] if len(parts) >= 3 else ""
    semester = parts[-4] if len(parts) >= 4 else ""
    type_word, tag = TYPE_MAP.get(category, ("资料", "T5"))
    return {
        "semester": semester,
        "course": course,
        "category": category,
        "type_word": type_word,
        "tag": tag,
        "time": "",
        "paper": "",
        "with_answer": False,
        "extra": "",
        "note": "",
        "major": "",
    }


def make_manifest(root: Path, output: Path, batch: str) -> dict[str, Any]:
    files: list[dict[str, Any]] = []
    used_assets: set[str] = set()
    for path in iter_material_files(root):
        relative = path.relative_to(root)
        digest, size = sha256_file(path)
        extension = path.suffix.lower() or ".bin"
        # GitHub normalizes non-ASCII release asset names. Keep the original
        # name in the manifest and use a deterministic ASCII asset name.
        asset = f"{digest[:16]}{extension}"
        counter = 2
        while asset in used_assets:
            asset = f"{digest[:16]}-{counter}{extension}"
            counter += 1
        used_assets.add(asset)
        metadata = infer_metadata(relative)
        files.append(
            {
                "relative_path": relative.as_posix(),
                "asset_name": asset,
                "local_path": str(path.resolve()),
                "filename": path.name,
                "size": size,
                "sha256": digest,
                "metadata": metadata,
                "github_asset_url": "",
                "site_resource_id": None,
                "site_upload_id": None,
            }
        )
    manifest = {
        "format": 1,
        "batch": batch,
        "source_root": str(root.resolve()),
        "github_repo": "",
        "github_tag": batch,
        "files": files,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def load_manifest(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WorkflowError(f"无法读取清单：{path}") from exc
    if not isinstance(value, dict) or not isinstance(value.get("files"), list):
        raise WorkflowError(f"清单格式不正确：{path}")
    return value


def update_manifest(path: Path, manifest: dict[str, Any]) -> None:
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run_gh(*args: str, capture: bool = True) -> str:
    command = ["gh", *args]
    try:
        result = subprocess.run(
            command,
            check=True,
            text=True,
            stdout=subprocess.PIPE if capture else None,
            stderr=subprocess.PIPE if capture else None,
        )
    except FileNotFoundError as exc:
        raise WorkflowError("没有找到 gh。请先安装 GitHub CLI。") from exc
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip()
        raise WorkflowError(f"GitHub CLI 失败：{detail[:500]}") from exc
    return result.stdout.strip() if capture else ""


def release_push(manifest_path: Path, repo: str, tag: str, title: str | None) -> None:
    manifest = load_manifest(manifest_path)
    files = manifest["files"]
    if not files:
        raise WorkflowError("清单没有资料文件")
    missing = [item["local_path"] for item in files if not Path(item["local_path"]).is_file()]
    if missing:
        raise WorkflowError(f"清单中有 {len(missing)} 个本地文件不存在")

    manifest["github_repo"] = repo
    manifest["github_tag"] = tag
    manifest_asset_name = f"manifest-{tag}.json"
    with tempfile.TemporaryDirectory(prefix="xmuhub-release-") as temp:
        staging = Path(temp)
        manifest_copy = staging / manifest_asset_name
        release_manifest = dict(manifest)
        release_manifest.pop("source_root", None)
        release_manifest["files"] = [
            {key: value for key, value in item.items() if key != "local_path"}
            for item in files
        ]
        update_manifest(manifest_copy, release_manifest)
        try:
            run_gh(
                "release",
                "create",
                tag,
                "--repo",
                repo,
                "--title",
                title or tag,
                "--notes",
                "XMUHub material batch. Keep this release as an immutable source archive.",
                "--latest=false",
            )
        except WorkflowError as exc:
            if "already_exists" not in str(exc) and "already exists" not in str(exc):
                raise
        upload_args = ["release", "upload", tag, "--repo", repo, "--clobber", str(manifest_copy)]
        for item in files:
            source = Path(item["local_path"])
            staged = staging / item["asset_name"]
            try:
                os.link(source, staged)
            except OSError:
                shutil.copy2(source, staged)
            upload_args.append(str(staged))
        run_gh(*upload_args, capture=False)
    manifest["github_manifest_asset"] = manifest_asset_name
    update_manifest(manifest_path, manifest)
    print(f"GitHub release ready: https://github.com/{repo}/releases/tag/{tag}")
    print(f"Files uploaded: {len(files)}")


def release_pull(output: Path, repo: str, tag: str) -> Path:
    output.mkdir(parents=True, exist_ok=True)
    run_gh("release", "download", tag, "--repo", repo, "--dir", str(output), "--clobber", capture=False)
    manifests = sorted(p for p in output.glob("manifest-*.json") if p.name != "manifest-merged.json")
    if not manifests:
        raise WorkflowError("Release 中没有 manifest JSON")
    manifest_path = max(manifests, key=lambda p: p.stat().st_mtime)
    manifest = load_manifest(manifest_path)
    manifest["github_repo"] = repo
    manifest["github_tag"] = tag
    known_assets = {item.get("asset_name") for item in manifest["files"]}
    known_assets.add(manifest_path.name)
    discovered: list[dict[str, Any]] = []
    for item in manifest["files"]:
        asset = output / item["asset_name"]
        if not asset.is_file():
            raise WorkflowError(f"Release 缺少资产：{item['asset_name']}")
        item["local_path"] = str(asset.resolve())
    for asset in sorted(output.iterdir()):
        if not asset.is_file() or asset.name in known_assets or asset.name == "manifest-merged.json":
            continue
        digest, size = sha256_file(asset)
        discovered.append(
            {
                "relative_path": asset.name,
                "asset_name": asset.name,
                "local_path": str(asset.resolve()),
                "filename": asset.name,
                "size": size,
                "sha256": digest,
                "metadata": {"type_word": "", "tag": "", "course": "", "needs_review": True},
                "github_asset_url": "",
                "site_resource_id": None,
                "site_upload_id": None,
                "review_required": True,
                "review_flags": "Release 中新增的未列入清单资产，需要人工补充课程和类型",
            }
        )
    if discovered:
        manifest["files"].extend(discovered)
        manifest["unmanifested_assets"] = len(discovered)
        merged = output / "manifest-merged.json"
        update_manifest(merged, manifest)
        manifest_path = merged
    update_manifest(manifest_path, manifest)
    verify_manifest(manifest_path)
    print(f"Release pulled and verified: {manifest_path}")
    print(f"Files verified: {len(manifest['files'])}")
    if discovered:
        print(f"Unmanifested release assets discovered: {len(discovered)}")
    return manifest_path


def verify_manifest(path: Path) -> None:
    manifest = load_manifest(path)
    errors: list[str] = []
    for item in manifest["files"]:
        local = Path(item["local_path"])
        if not local.is_file():
            errors.append(f"missing {local}")
            continue
        digest, size = sha256_file(local)
        if digest != item.get("sha256") or size != item.get("size"):
            errors.append(f"mismatch {local}")
    if errors:
        raise WorkflowError("清单校验失败：\n" + "\n".join(errors[:20]))
    print(f"Manifest OK: {len(manifest['files'])} files, {sum(int(i['size']) for i in manifest['files'])} bytes")


def api_call(base: str, token: str, method: str, path: str, body: Any | None = None) -> Any:
    url = base.rstrip("/") + "/api" + path
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "X-XMUHub": "1",
        "User-Agent": "XMUHub-github-materials/1.0",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:500]
        raise WorkflowError(f"网站接口失败 HTTP {exc.code}：{detail}") from exc
    try:
        return json.loads(raw or b"null")
    except json.JSONDecodeError as exc:
        raise WorkflowError(f"网站接口返回的 JSON 无法解析：{path}") from exc


def stream_target(target: dict[str, Any], source: Path, size: int) -> dict[str, Any]:
    parsed = urllib.parse.urlsplit(target["url"])
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise WorkflowError("网站返回了无法直接访问的上传地址")
    connection_class = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    connection = connection_class(parsed.netloc, timeout=600)
    path = urllib.parse.urlunsplit(("", "", parsed.path or "/", parsed.query, ""))
    headers = {str(k): str(v) for k, v in target.get("headers", [])}
    headers.setdefault("Content-Length", str(size))
    try:
        connection.putrequest(str(target.get("method", "PUT")), path)
        for key, value in headers.items():
            connection.putheader(key, value)
        connection.endheaders()
        with source.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                connection.send(chunk)
        response = connection.getresponse()
        raw = response.read()
        if response.status < 200 or response.status >= 300:
            raise WorkflowError(f"资料直传失败 HTTP {response.status}：{raw[:300].decode('utf-8', 'replace')}")
        if not raw:
            return {}
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return value if isinstance(value, dict) else {}
    finally:
        connection.close()


def split_file(source: Path, part_size: int, directory: Path) -> list[tuple[Path, int, str]]:
    parts: list[tuple[Path, int, str]] = []
    with source.open("rb") as stream:
        index = 0
        while True:
            data = stream.read(part_size)
            if not data:
                break
            path = directory / f"part-{index:04d}"
            path.write_bytes(data)
            digest = hashlib.sha256(data).hexdigest()
            parts.append((path, len(data), digest))
            index += 1
    return parts


def resolve_node(base: str, token: str, course: str, explicit: dict[str, Any]) -> int | None:
    if explicit.get("node") is not None:
        return int(explicit["node"])
    if not course:
        return None
    encoded = urllib.parse.urlencode({"q": course})
    candidates = api_call(base, token, "GET", f"/nodes/suggest?{encoded}")
    if not isinstance(candidates, list):
        return None
    exact = [item for item in candidates if item.get("node", {}).get("name") == course]
    if len(exact) == 1:
        return int(exact[0]["node"]["id"])
    return None


def site_upload(
    manifest_path: Path,
    base: str,
    dry_run: bool,
    approve: bool,
    node_map_path: Path | None,
    include_review: bool,
) -> None:
    manifest = load_manifest(manifest_path)
    repo = manifest.get("github_repo")
    tag = manifest.get("github_tag")
    if not repo or not tag:
        raise WorkflowError("网站上传要求清单已经记录 github_repo 和 github_tag")
    token = site_token()
    pending_review = [item["relative_path"] for item in manifest["files"] if item.get("review_required")]
    if pending_review and not include_review:
        raise WorkflowError(
            "清单中有未复核的 GitHub 资产。请先补充 metadata 后再上传，或使用 --include-review 明确继续：\n"
            + "\n".join(pending_review[:50])
        )
    meta = api_call(base, token, "GET", "/meta")
    limits = meta.get("limits", {}) if isinstance(meta, dict) else {}
    part_size = int(limits.get("max_part", DEFAULT_PART_SIZE))
    unresolved: list[str] = []
    node_map_path = node_map_path or manifest_path.with_name("node-map.json")
    node_map: dict[str, Any] = {}
    if node_map_path.exists():
        node_map = json.loads(node_map_path.read_text(encoding="utf-8"))
    for item in manifest["files"]:
        metadata = dict(item.get("metadata") or {})
        if metadata.get("node") is None and metadata.get("course") in node_map:
            metadata["node"] = node_map[metadata["course"]]
        node = resolve_node(base, token, str(metadata.get("course", "")), metadata)
        if node is None:
            unresolved.append(f"{item['relative_path']} -> {metadata.get('course', '')}")
            continue
        metadata["node"] = node
        item["metadata"] = metadata
        if dry_run or item.get("site_resource_id"):
            print(f"{'READY' if not item.get('site_resource_id') else 'DONE'} {item['relative_path']} -> node {node}")
            continue
        source = Path(item["local_path"])
        if not source.is_file():
            raise WorkflowError(f"本地文件不存在：{source}")
        with tempfile.TemporaryDirectory(prefix="xmuhub-upload-") as temp:
            parts = split_file(source, part_size, Path(temp))
            specs = [{"size": size, "sha256": digest} for _, size, digest in parts]
            plan = api_call(
                base,
                token,
                "POST",
                "/uploads",
                {"filename": item["filename"], "mime": mimetypes.guess_type(item["filename"])[0] or "", "parts": specs},
            )
            item["site_upload_id"] = plan["upload_id"]
            if not plan.get("dedup"):
                for part_plan, (part_path, size, _) in zip(plan["parts"], parts):
                    current = part_plan
                    for attempt in range(4):
                        try:
                            receipt = stream_target(current["target"], part_path, size)
                            api_call(
                                base,
                                token,
                                "POST",
                                f"/uploads/{plan['upload_id']}/parts/{current['index']}",
                                {"asset_id": receipt.get("id") or receipt.get("asset_id")},
                            )
                            break
                        except (OSError, WorkflowError) as exc:
                            if attempt == 3:
                                raise
                            current = api_call(
                                base,
                                token,
                                "POST",
                                f"/uploads/{plan['upload_id']}/parts/{current['index']}/renew",
                            )
                            print(f"retry {item['filename']} part {current['index']}: {exc}")
            fields = {
                key: metadata.get(key, "")
                for key in ("node", "course", "time", "type_word", "tag", "paper", "with_answer", "extra", "note", "major")
            }
            fields["subtitle"] = metadata.get("subtitle") or None
            resource = api_call(base, token, "POST", "/resources", {"upload_id": plan["upload_id"], **fields})
            item["site_resource_id"] = resource.get("id")
            print(f"UPLOADED {item['relative_path']} -> resource {item['site_resource_id']}")
        update_manifest(manifest_path, manifest)
        if approve and item.get("site_resource_id"):
            api_call(base, token, "POST", f"/resources/{item['site_resource_id']}/review", {"action": "approve", "note": f"GitHub batch {repo} {tag}"})
    update_manifest(manifest_path, manifest)
    if unresolved:
        raise WorkflowError("以下课程没有唯一网站分类，请在清单旁放置 node-map.json：\n" + "\n".join(unresolved[:50]))
    print(f"Site upload complete: {len(manifest['files'])} files")


def command_manifest(args: argparse.Namespace) -> None:
    manifest = make_manifest(Path(args.root), Path(args.output), args.batch)
    print(f"Manifest written: {args.output}")
    print(f"Files: {len(manifest['files'])}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="GitHub Releases staging and XMUHub direct upload")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("manifest", help="scan a local directory and create a checksum manifest")
    p.add_argument("root")
    p.add_argument("--output", required=True)
    p.add_argument("--batch", default="materials-" + __import__("datetime").date.today().isoformat())
    p.set_defaults(func=command_manifest)

    p = sub.add_parser("release-push", help="create or reuse a release and upload manifest assets")
    p.add_argument("--repo", default=DEFAULT_REPO)
    p.add_argument("--tag", required=True)
    p.add_argument("--title")
    p.add_argument("--manifest", required=True, type=Path)
    p.set_defaults(func=lambda a: release_push(a.manifest, a.repo, a.tag, a.title))

    p = sub.add_parser("release-pull", help="download a release and verify all assets")
    p.add_argument("--repo", default=DEFAULT_REPO)
    p.add_argument("--tag", required=True)
    p.add_argument("--output", required=True, type=Path)
    p.set_defaults(func=lambda a: release_pull(a.output, a.repo, a.tag))

    p = sub.add_parser("verify", help="verify every local file against its manifest")
    p.add_argument("manifest", type=Path)
    p.set_defaults(func=lambda a: verify_manifest(a.manifest))

    p = sub.add_parser("site-upload", help="upload verified local files directly to the site storage")
    p.add_argument("--base", required=True)
    p.add_argument("--manifest", required=True, type=Path)
    p.add_argument("--node-map", type=Path, help="JSON mapping from course name to site node id")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--approve", action="store_true", help="approve each upload after creation")
    p.add_argument("--include-review", action="store_true", help="allow entries marked for manual review")
    p.set_defaults(func=lambda a: site_upload(a.manifest, a.base, a.dry_run, a.approve, a.node_map, a.include_review))

    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        args.func(args)
    except WorkflowError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
