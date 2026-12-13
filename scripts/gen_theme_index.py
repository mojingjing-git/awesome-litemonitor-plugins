#!/usr/bin/env python3
"""纯 GPU 主题市场索引生成器

用法:
    python3 scripts/gen_theme_index.py
    python3 scripts/gen_theme_index.py --check

约定:
  * themes/<id>/theme.json，id 与目录名一致，1–40 位小写字母/数字/连字符
  * themes/<id>/README.md 必须存在
  * themes/<id>/verified 为空标记文件，存在即 verified=true（脚本只读）
  * 仅接收纯 GPU 主题（rendering.version == 1、rendering.backend == "gpu"）
  * rendering.family 属于 6 大着色器家族且与 rendering.material 兼容一致
  * 主题内容严格 UTF-8、单一 JSON 对象、无 http(s) 远程引用、≤256 KiB、无遗留 fallback/backdrop 字段
  * 同一 index.json 顶层 schema 保持 1，插件段原样保留；主题写入 themes 与 themes_total 附加段
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import pathlib
import re
import subprocess
import sys
import traceback

ROOT = pathlib.Path(__file__).resolve().parent.parent
THEMES_DIR = ROOT / "themes"
INDEX_PATH = ROOT / "index.json"
REPO = "mojingjing-git/awesome-litemonitor-plugins"
BRANCH = "main"
RAW_BASE = f"https://raw.githubusercontent.com/{REPO}/{BRANCH}"
PAGE_BASE = f"https://github.com/{REPO}/tree/{BRANCH}"
MAX_BYTES = 256 * 1024
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")

ROUTES = {"gpu"}
MATERIALS = {"liquid_glass", "cyber_punk"}
FAMILY_TO_MATERIAL = {
    "liquid_glass": "liquid_glass",
    "frosted_minimal": "liquid_glass",
    "cyber_hud": "cyber_punk",
    "vapor_synth": "cyber_punk",
    "nixie_brass": "cyber_punk",
    "crt_terminal": "cyber_punk",
}
BACKDROP_MODES = {"none", "procedural", "wallpaper", "live"}
GLASS_STYLES = {"standard", "floatingtoolbar"}


def fail(errors: list[str], message: str) -> None:
    errors.append(message)


def contains_remote(value: object) -> bool:
    if isinstance(value, str):
        lowered = value.lower()
        return "http://" in lowered or "https://" in lowered
    if isinstance(value, dict):
        return any(contains_remote(k) or contains_remote(v) for k, v in value.items())
    if isinstance(value, list):
        return any(contains_remote(v) for v in value)
    return False


def infer_family(rendering: dict, material: str) -> str:
    raw_family = str(rendering.get("family", "") or "").strip().lower()
    if raw_family:
        return raw_family
    params = rendering.get("parameters")
    if isinstance(params, dict):
        preset = str(params.get("visualPreset", "") or "").strip().lower()
        if preset == "nixiebrass":
            return "nixie_brass"
        if preset == "crtphosphor":
            return "crt_terminal"
    return "cyber_hud" if material == "cyber_punk" else "liquid_glass"


def scan() -> tuple[list[dict], list[str]]:
    entries: list[dict] = []
    errors: list[str] = []
    if not THEMES_DIR.is_dir():
        return entries, errors

    seen: set[str] = set()
    for directory in sorted((p for p in THEMES_DIR.iterdir() if p.is_dir()), key=lambda p: p.name):
        theme_id = directory.name
        if not ID_RE.match(theme_id):
            fail(errors, f"[{theme_id}] 目录名不合法（1–40 位小写字母/数字/连字符）")
            continue
        if theme_id in seen:
            fail(errors, f"[{theme_id}] 目录名重复")
            continue
        seen.add(theme_id)

        theme_path = directory / "theme.json"
        readme_path = directory / "README.md"
        if not theme_path.is_file():
            fail(errors, f"[{theme_id}] 缺少 theme.json")
            continue
        if not readme_path.is_file():
            fail(errors, f"[{theme_id}] 缺少 README.md")

        raw = theme_path.read_bytes()
        if len(raw) > MAX_BYTES:
            fail(errors, f"[{theme_id}] theme.json 超过 256 KiB（{len(raw)}）")
            continue
        try:
            text = raw.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            fail(errors, f"[{theme_id}] theme.json 不是严格 UTF-8: {exc}")
            continue
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            fail(errors, f"[{theme_id}] theme.json 不是合法 JSON: {exc}")
            continue
        if not isinstance(data, dict):
            fail(errors, f"[{theme_id}] theme.json 顶层必须是对象")
            continue
        if contains_remote(data):
            fail(errors, f"[{theme_id}] theme.json 含远程 http(s) 引用")
            continue

        market_meta = data.get("market") if isinstance(data.get("market"), dict) else {}
        for field in ("name", "version"):
            if not str(data.get(field, "") or "").strip():
                fail(errors, f"[{theme_id}] {field} 为空")
        if not isinstance(data.get("version"), int):
            fail(errors, f"[{theme_id}] version 必须是整数（主题格式版本）")
        if not str(market_meta.get("author") or data.get("author") or "").strip():
            fail(errors, f"[{theme_id}] author 为空")

        if "backdrop" in data:
            fail(errors, f"[{theme_id}] 不应包含遗留顶层 backdrop 字段")

        rendering = data.get("rendering")
        if not isinstance(rendering, dict):
            fail(errors, f"[{theme_id}] 缺少有效的 GPU rendering 对象（仅接收纯 GPU 主题）")
            continue
        if rendering.get("version") != 1:
            fail(errors, f"[{theme_id}] rendering.version 必须为 1")
        if "fallback" in rendering or "fallbackStyle" in rendering:
            fail(errors, f"[{theme_id}] 不应包含遗留 rendering.fallback / fallbackStyle 字段")

        route = str(rendering.get("backend", "") or "").strip().lower()
        material = str(rendering.get("material", "") or "").strip().lower()
        if route not in ROUTES:
            fail(errors, f"[{theme_id}] rendering.backend 必须为 'gpu'，实际为 {route!r}")
        if material not in MATERIALS:
            fail(errors, f"[{theme_id}] rendering.material 非法: {material!r}")

        family = infer_family(rendering, material)
        if family not in FAMILY_TO_MATERIAL:
            fail(errors, f"[{theme_id}] rendering.family 非法: {family!r}")
        elif material in MATERIALS and FAMILY_TO_MATERIAL[family] != material:
            fail(
                errors,
                f"[{theme_id}] rendering.family ({family}) 与 rendering.material ({material}) 不兼容，"
                f"期望 material={FAMILY_TO_MATERIAL[family]!r}",
            )

        params = rendering.get("parameters")
        if isinstance(params, dict):
            backdrop_mode = str(params.get("backdropMode", "") or "").strip().lower()
            if backdrop_mode:
                if backdrop_mode not in BACKDROP_MODES:
                    fail(errors, f"[{theme_id}] rendering.parameters.backdropMode 非法: {backdrop_mode!r}")
                elif backdrop_mode == "live" and family != "liquid_glass":
                    fail(errors, f"[{theme_id}] 仅 liquid_glass 家族允许 backdropMode='live'")
            glass_style = str(params.get("glassStyle", "") or "").strip().lower()
            if glass_style and glass_style not in GLASS_STYLES:
                fail(errors, f"[{theme_id}] rendering.parameters.glassStyle 非法: {glass_style!r}")

        meta = market_meta
        entries.append(
            {
                "id": theme_id,
                "name": str(meta.get("name") or data.get("name") or theme_id),
                "name_en": str(meta.get("name_en") or data.get("name_en") or data.get("name") or theme_id),
                "description": str(meta.get("description") or data.get("description") or ""),
                "description_en": str(meta.get("description_en") or data.get("description_en") or ""),
                "author": str(meta.get("author") or data.get("author") or ""),
                "version": str(meta.get("version") or "1.0.0"),
                "file": "theme.json",
                "download_url": f"{RAW_BASE}/themes/{theme_id}/theme.json",
                "page_url": f"{PAGE_BASE}/themes/{theme_id}",
                "sha256": hashlib.sha256(raw).hexdigest(),
                "size": len(raw),
                "route": route,
                "material": material,
                "family": family,
                "status": str(meta.get("status") or "ok"),
                "verified": (directory / "verified").is_file(),
            }
        )
    return entries, errors


def deterministic_updated_at() -> str:
    """优先用最近一次主题/脚本提交时间，保证同一提交重复生成结果一致。"""
    import os
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    if epoch and epoch.isdigit():
        return dt.datetime.fromtimestamp(int(epoch), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        raw = subprocess.check_output(
            ["git", "log", "-1", "--format=%cI", "--", "themes", "scripts/gen_theme_index.py"],
            cwd=ROOT, text=True, stderr=subprocess.DEVNULL,
        ).strip()
        if raw:
            parsed = dt.datetime.fromisoformat(raw)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=dt.timezone.utc)
            return parsed.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:  # noqa: BLE001
        pass
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_markdown(themes: list[dict], updated_at: str) -> str:
    lines = [
        "# 主题清单",
        "",
        "> 本文件由 `scripts/gen_theme_index.py` 自动生成，请勿手工编辑。",
        "",
        f"共 **{len(themes)}** 个纯 GPU 主题 · 生成于 {updated_at}",
        "",
        "| 主题 | 家族 | 简介 | 作者 | 版本 | 审核 |",
        "|---|---|---|---|---|---|",
    ]
    for item in themes:
        desc = (item["description"] or "").replace("|", "\\|")
        if len(desc) > 60:
            desc = desc[:60] + "…"
        lines.append(
            f"| [{item['name']}]({item['page_url']}) | `{item['family']}` | {desc} | {item['author']} | "
            f"{item['version']} | {'已验证' if item['verified'] else '未验证'} |"
        )
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--report", default="theme-validation-report.md")
    args = parser.parse_args()

    try:
        themes, errors = scan()
        report = ["# 主题仓库校验报告", ""]
        if errors:
            report.append(f"## 校验失败：{len(errors)} 个错误")
            report.extend(f"- {e}" for e in errors)
            (ROOT / args.report).write_text("\n".join(report) + "\n", encoding="utf-8", newline="\n")
            for error in errors:
                print(f"ERROR  {error}")
            return 1
        if args.check:
            report.append(f"## 校验通过：{len(themes)} 个纯 GPU 主题")
            (ROOT / args.report).write_text("\n".join(report) + "\n", encoding="utf-8", newline="\n")
            print(f"OK  {len(themes)} GPU themes")
            return 0

        index = {}
        if INDEX_PATH.is_file():
            index = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
            if not isinstance(index, dict):
                raise ValueError("index.json 顶层必须是对象")
        updated_at = deterministic_updated_at()
        index["schema"] = int(index.get("schema", 1))
        index["updated_at"] = updated_at
        index["themes"] = themes
        index["themes_total"] = len(themes)
        index.pop("theme_total", None)
        INDEX_PATH.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        (ROOT / "THEMES.md").write_text(build_markdown(themes, updated_at), encoding="utf-8", newline="\n")
        print(f"OK  wrote {len(themes)} GPU themes")
        return 0
    except Exception:  # noqa: BLE001
        (ROOT / args.report).write_text(
            "# 主题仓库校验报告\n\n## 脚本异常\n\n```\n" + traceback.format_exc() + "\n```\n",
            encoding="utf-8",
            newline="\n",
        )
        raise


if __name__ == "__main__":
    sys.exit(main())
